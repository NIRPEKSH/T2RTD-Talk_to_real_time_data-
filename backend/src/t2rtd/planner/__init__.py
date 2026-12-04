"""Planner adapters. Exactly one provider (Anthropic) plus a labelled replay mode."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import yaml
from pydantic import ValidationError

from t2rtd.planner.models import Plan, strict_json_schema
from t2rtd.planner.prompt import build_repair_message, build_system_prompt, build_user_message


class PlannerError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # malformed_output | provider_error | no_fixture | model_refused | not_configured
        self.message = message


@dataclass
class PlannerOutput:
    plan: Plan
    latency_ms: float
    model: str | None
    usage: dict = field(default_factory=dict)


class Planner(Protocol):
    mode: str
    model: str | None
    label: str

    async def plan(self, question: str, history: list[dict]) -> PlannerOutput: ...

    async def repair(self, question: str, history: list[dict], failed_sql: str, params: list,
                     sqlstate: str | None, error: str) -> PlannerOutput: ...


def parse_plan(text: str) -> Plan:
    try:
        return Plan.model_validate_json(text)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first.get("loc", ()))
        raise PlannerError(
            "malformed_output",
            f"The model's plan failed schema validation ({loc or 'root'}: {first['msg']}).",
        ) from exc


class AnthropicPlanner:
    mode = "anthropic"
    label = "Live model"

    def __init__(self, settings, ctx):
        import anthropic

        if not settings.anthropic_key_present():
            raise PlannerError("not_configured", "ANTHROPIC_API_KEY is not set on the server.")
        self.s = settings
        self.model = settings.model
        self.client = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=settings.planner_timeout_s,
            max_retries=2,
        )
        self.system = build_system_prompt(ctx)
        self.schema = strict_json_schema(Plan)

    async def _call(self, user_text: str) -> PlannerOutput:
        import anthropic

        kwargs = dict(
            model=self.model,
            max_tokens=16000,
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user_text}],
            thinking={"type": "adaptive"},
            output_config={
                "effort": self.s.effort,
                "format": {"type": "json_schema", "schema": self.schema},
            },
        )
        if self.s.use_server_fallbacks:
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        started = time.perf_counter()
        try:
            resp = await self.client.beta.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise PlannerError("provider_error", "The model provider rejected the API key.") from exc
        except anthropic.RateLimitError as exc:
            raise PlannerError("provider_error", "The model provider is rate limiting requests. Try again shortly.") from exc
        except anthropic.APITimeoutError as exc:
            raise PlannerError("provider_error", "The model provider timed out.") from exc
        except anthropic.APIStatusError as exc:
            raise PlannerError("provider_error", f"Model provider error (HTTP {exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise PlannerError("provider_error", "Could not reach the model provider.") from exc
        latency = round((time.perf_counter() - started) * 1000, 1)
        if resp.stop_reason == "refusal":
            raise PlannerError("model_refused", "The model declined to plan this request.")
        if resp.stop_reason == "max_tokens":
            raise PlannerError("malformed_output", "The model's plan was cut off (max_tokens).")
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if not text:
            raise PlannerError("malformed_output", "The model returned no plan.")
        usage = {
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
            "cache_read_input_tokens": getattr(resp.usage, "cache_read_input_tokens", None),
        }
        return PlannerOutput(parse_plan(text), latency, resp.model, usage)

    async def plan(self, question, history):
        return await self._call(build_user_message(question, history))

    async def repair(self, question, history, failed_sql, params, sqlstate, error):
        return await self._call(
            build_repair_message(question, history, failed_sql, params, sqlstate, error)
        )


def normalise_question(q: str) -> str:
    return " ".join(q.lower().replace("’", "'").split()).rstrip(" ?.!")


class ReplayPlanner:
    """Hand-authored plans keyed by normalised question text.

    These are NOT model outputs. Every response produced through this planner is labelled
    "Replay fixture" in the API and UI, and an unknown question fails loudly instead of
    falling back to a canned answer.
    """

    mode = "replay"
    model = None
    label = "Replay fixture (not a live model)"

    def __init__(self, path: Path):
        data = yaml.safe_load(path.read_text())
        self.plans = {normalise_question(e["question"]): e for e in data["plans"]}

    def _lookup(self, question: str) -> dict:
        entry = self.plans.get(normalise_question(question))
        if entry is None:
            raise PlannerError(
                "no_fixture",
                "Replay mode has no recorded plan for this exact question. Configure "
                "ANTHROPIC_API_KEY and T2RTD_PLANNER=anthropic for free-form questions.",
            )
        return entry

    @staticmethod
    def _resolve_previous(plan: dict, history: list[dict]) -> dict:
        if plan.get("previous_result_id") == "$LAST_RESULT":
            last = next((t for t in reversed(history) if t.get("result_id")), None)
            if last is None:
                raise PlannerError("no_fixture", "Replay plan needs a previous result, but there is none.")
            plan = {**plan, "previous_result_id": last["result_id"]}
        return plan

    async def plan(self, question, history):
        started = time.perf_counter()
        entry = self._lookup(question)
        plan = self._resolve_previous(entry["plan"], history)
        return PlannerOutput(
            Plan.model_validate(plan), round((time.perf_counter() - started) * 1000, 1), None
        )

    async def repair(self, question, history, failed_sql, params, sqlstate, error):
        started = time.perf_counter()
        entry = self._lookup(question)
        # The recorded repair is the fixture's correct plan unless a specific one is given.
        plan = self._resolve_previous(entry.get("repair_plan", entry["plan"]), history)
        return PlannerOutput(
            Plan.model_validate(plan), round((time.perf_counter() - started) * 1000, 1), None
        )


def build_planner(settings, ctx) -> Planner:
    if settings.planner == "replay":
        return ReplayPlanner(settings.replay_fixtures_path)
    return AnthropicPlanner(settings, ctx)
