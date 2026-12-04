"""Offline contract test for the Anthropic adapter.

The HTTP layer is replaced by httpx2.MockTransport (the SDK 2.x transport), so this checks the request we build with
the real SDK (model, structured output schema, adaptive thinking, effort, fallbacks, prompt
caching, untrusted-data framing) and how responses are handled. It does NOT prove the live
API accepts the request; that is what the live `t2rtd.evaluate` run is for.
"""

import json

import httpx2 as httpx
import pytest
from pydantic import SecretStr

from t2rtd.planner import AnthropicPlanner, PlannerError

from .conftest import make_test_settings, query_plan


def _planner(ctx, handler):
    import anthropic

    s = make_test_settings(planner="anthropic", anthropic_api_key=SecretStr("sk-test-not-real"))
    p = AnthropicPlanner(s, ctx)
    p.client = anthropic.AsyncAnthropic(
        api_key="sk-test-not-real", base_url="https://api.test.invalid", max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return p


def _message(text: str, stop_reason: str = "end_turn") -> dict:
    return {
        "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": text}], "stop_reason": stop_reason,
        "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5},
    }


async def test_request_shape_and_parse(ctx):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["headers"] = request.headers
        plan = query_plan("SELECT COUNT(*) AS n FROM current_dept_emp")
        return httpx.Response(200, json=_message(json.dumps(plan)))

    p = _planner(ctx, handler)
    out = await p.plan("How many current employees?", [{"turn_id": "t1", "question": "earlier"}])
    body = seen["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    schema = body["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and "kind" in schema["required"]
    assert "$defs" not in json.dumps(schema) and "$ref" not in json.dumps(schema)
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "<turn_data>" in body["messages"][0]["content"]
    assert "sk-test" not in json.dumps(body)
    assert out.plan.kind == "query" and out.model == "claude-opus-5-5"


@pytest.mark.parametrize("stop_reason,kind", [("refusal", "model_refused"), ("max_tokens", "malformed_output")])
async def test_stop_reasons(ctx, stop_reason, kind):
    p = _planner(ctx, lambda r: httpx.Response(200, json=_message("{}", stop_reason)))
    with pytest.raises(PlannerError) as e:
        await p.plan("q", [])
    assert e.value.kind == kind


async def test_invalid_json_is_malformed(ctx):
    p = _planner(ctx, lambda r: httpx.Response(200, json=_message('{"kind": "query"')))
    with pytest.raises(PlannerError) as e:
        await p.plan("q", [])
    assert e.value.kind == "malformed_output"


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_http_errors_become_provider_errors(ctx, status):
    p = _planner(ctx, lambda r: httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": "m"}}))
    with pytest.raises(PlannerError) as e:
        await p.plan("q", [])
    assert e.value.kind == "provider_error"


def test_missing_key_is_not_configured(ctx):
    s = make_test_settings(planner="anthropic", anthropic_api_key=None)
    with pytest.raises(PlannerError) as e:
        AnthropicPlanner(s, ctx)
    assert e.value.kind == "not_configured"
