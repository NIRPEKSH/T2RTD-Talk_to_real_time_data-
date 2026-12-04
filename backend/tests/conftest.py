"""Integration test fixtures. Requires the seeded database (`t2rtd setup-db`) and Redis.

Tests use Redis DB 15 so they never touch demo sessions, and the replay planner or a
scripted FakePlanner, so they run without a model key. Live-model evaluation is separate
(scripts/eval_live.py) because it costs money and needs a key.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import pytest_asyncio

os.environ.setdefault("T2RTD_PLANNER", "replay")

from t2rtd.config import REPO_ROOT, Settings, get_settings  # noqa: E402
from t2rtd.context import load_context  # noqa: E402
from t2rtd.executor import Executor  # noqa: E402
from t2rtd.planner import PlannerError, PlannerOutput, ReplayPlanner, parse_plan  # noqa: E402
from t2rtd.planner.models import Plan  # noqa: E402
from t2rtd.service import TurnService  # noqa: E402
from t2rtd.session import SessionStore  # noqa: E402

TEST_REDIS_DB = 15


def make_test_settings(**overrides) -> Settings:
    base = get_settings().model_dump()
    base.update(planner="replay")
    redis_url = base["redis_url"].rsplit("/", 1)[0] + f"/{TEST_REDIS_DB}"
    base.update(redis_url=redis_url)
    base.update(overrides)
    return Settings.model_validate(base)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return make_test_settings()


@pytest.fixture(scope="session")
def ctx(settings):
    return load_context(settings.context_path)


@pytest.fixture(scope="session")
def expected() -> dict:
    return json.loads((REPO_ROOT / "reference" / "expected" / "expected_answers.json").read_text())


@pytest.fixture(scope="session")
def reference_sql() -> dict[str, str]:
    return {p.stem: p.read_text() for p in sorted(Path(REPO_ROOT / "reference" / "sql").glob("*.sql"))}


@pytest_asyncio.fixture(scope="session")
async def executor(settings):
    ex = Executor(settings)
    await ex.open()
    yield ex
    await ex.close()


@pytest_asyncio.fixture
async def store(settings):
    st = SessionStore(settings.redis_url, settings.session_ttl_s, settings.history_turns)
    await st.r.flushdb()
    yield st
    await st.r.flushdb()
    await st.close()


class CountingExecutor:
    """Wraps the real executor and records every SQL it is asked to run."""

    def __init__(self, inner):
        self.inner = inner
        self.calls: list[str] = []

    async def run(self, sql, params, **kw):
        self.calls.append(sql)
        return await self.inner.run(sql, params, **kw)


class FakePlanner:
    """Scripted planner for policy tests. Plans/repairs are given as dicts, raw JSON text
    (to exercise schema validation) or PlannerError instances."""

    mode = "replay"
    model = None
    label = "Scripted test planner"

    def __init__(self, plans: list, repairs: list | None = None):
        self.plans = list(plans)
        self.repairs = list(repairs or [])
        self.repair_calls: list[dict] = []

    @staticmethod
    def _make(item) -> PlannerOutput:
        if isinstance(item, PlannerError):
            raise item
        plan = parse_plan(item) if isinstance(item, str) else Plan.model_validate(item)
        return PlannerOutput(plan, 1.0, None)

    async def plan(self, question, history):
        return self._make(self.plans.pop(0))

    async def repair(self, question, history, failed_sql, params, sqlstate, error):
        self.repair_calls.append({"failed_sql": failed_sql, "sqlstate": sqlstate, "error": error})
        if not self.repairs:
            raise PlannerError("no_fixture", "no scripted repair")
        return self._make(self.repairs.pop(0))


def query_plan(sql: str, params=None, presentation=None, **kw) -> dict:
    plan = {
        "kind": "query",
        "explanation": "test",
        "data_source": "new_query",
        "previous_result_id": None,
        "sql": sql,
        "params": params or [],
        "semantic": {"metric": "m", "filters": [], "grouping": [], "time_range": None},
        "presentation": presentation or {
            "type": "table", "title": "t", "x_field": None, "y_fields": [], "y_label": None,
            "value_format": "text", "top_n": None, "pie_denominator": None, "card_fields": [],
        },
        "clarification_question": None,
        "clarification_options": [],
        "refusal_reason": None,
        "refusal_category": None,
    }
    plan.update(kw)
    return plan


@pytest.fixture
def make_service(settings, ctx, executor, store):
    def _make(planner=None, settings_override: Settings | None = None):
        s = settings_override or settings
        counting = CountingExecutor(executor)
        svc = TurnService(s, ctx, planner or ReplayPlanner(s.replay_fixtures_path), counting, store)
        return svc, counting

    return _make
