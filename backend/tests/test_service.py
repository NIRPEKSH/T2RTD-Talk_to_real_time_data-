"""Turn-level behaviour against the real database and Redis, with replay or scripted planners."""

import asyncio

import pytest

from t2rtd.api import SUGGESTED_QUESTIONS
from t2rtd.executor import Executor
from t2rtd.planner import PlannerError
from t2rtd.schemas import AskRequest
from t2rtd.session import ConversationBusy, ConversationNotFound, SessionStore

from .conftest import FakePlanner, make_test_settings, query_plan


async def new_conv(store):
    return (await store.create("local-demo-user"))["conversation_id"]


async def test_full_demo_flow(make_service, store, expected):
    svc, ex = make_service()
    cid = await new_conv(store)
    r = [await svc.ask(cid, AskRequest(question=q)) for q in SUGGESTED_QUESTIONS]

    assert [x.status for x in r] == ["answered"] * 7 + ["clarification", "refused"]
    # 1: fresh query; 2 and 3 reuse it without touching the database
    assert r[0].result.source == "database"
    assert r[1].result.source == "previous_result" and r[1].presentation.type == "bar"
    assert r[1].result.executed_at == r[0].result.executed_at  # cached result keeps its timestamp
    assert r[1].result.reused_from_turn_id == r[0].turn_id
    assert r[2].presentation.type == "pie" and r[2].result.row_count == 3
    assert r[2].presentation.pie_denominator == "shown_rows"
    assert "3 categories shown" in r[2].presentation_extras.pie_note
    top3 = expected["q1_headcount_by_department"][:3]
    assert [row[1] for row in r[2].result.rows] == [x["employee_count"] for x in top3]
    # 4, 5, 6, 7 are new questions and run against the database again
    assert all(x.result.source == "database" for x in r[3:7])
    assert r[4].presentation.type == "metric"
    assert r[4].answer_summary.startswith(expected["q5_highest_avg_salary_department"][0]["dept_name"])
    assert [row[0] for row in r[5].result.rows] == [x["emp_no"] for x in expected["q6_top5_current_salaries"]]
    assert r[6].presentation.type == "line"
    # 8 clarification and 9 refusal run no SQL
    assert r[7].clarification and len(r[7].clarification.options) >= 2 and r[7].sql is None
    assert r[8].refusal.category == "destructive" and r[8].sql is None
    assert len(ex.calls) == 5  # Q1, Q4, Q5, Q6, Q7 only


async def test_refusal_executes_nothing(make_service, store):
    svc, ex = make_service()
    cid = await new_conv(store)
    resp = await svc.ask(cid, AskRequest(question="Delete all employee records."))
    assert resp.status == "refused" and ex.calls == []


async def test_policy_violation_is_not_repaired_or_run(make_service, store):
    planner = FakePlanner([query_plan("WITH x AS (DELETE FROM employees RETURNING emp_no) SELECT emp_no FROM x")])
    svc, ex = make_service(planner)
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.status == "error" and resp.error.code == "policy_rejected"
    assert ex.calls == [] and planner.repair_calls == []
    assert resp.sql.attempts[0].outcome == "policy_rejected"


@pytest.mark.parametrize("sql", ["SELECT 1; SELECT 2", "SELECT pg_sleep(30)", "SELECT * FROM pg_authid",
                                 "SELECT * INTO t FROM employees", "SELECT * FROM employees FOR UPDATE"])
async def test_prohibited_sql_never_reaches_db(make_service, store, sql):
    svc, ex = make_service(FakePlanner([query_plan(sql)]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.error.code == "policy_rejected" and ex.calls == []


async def test_one_repair_then_success(make_service, store):
    bad = query_plan("SELECT d.dept_name, COUNT(*) AS n FROM current_dept_emp c JOIN departments d ON d.dept_no = c.dept_no GROUP BY c.dept_no ORDER BY n DESC")
    good = query_plan("SELECT d.dept_name, COUNT(*) AS n FROM current_dept_emp c JOIN departments d ON d.dept_no = c.dept_no GROUP BY d.dept_name ORDER BY n DESC")
    planner = FakePlanner([bad], [good])
    svc, ex = make_service(planner)
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.status == "answered" and resp.sql.repaired
    assert [a.outcome for a in resp.sql.attempts] == ["execution_error", "executed"]
    assert resp.sql.attempts[0].sqlstate == "42803"  # grouping_error
    assert planner.repair_calls[0]["sqlstate"] == "42803"
    assert len(ex.calls) == 2


async def test_repaired_sql_is_revalidated(make_service, store):
    bad = query_plan("SELECT e.no_such FROM employees e JOIN current_dept_emp c ON c.emp_no = e.emp_no")
    bad["sql"] = "SELECT c.first_name FROM employees e JOIN current_dept_emp c ON c.emp_no = e.emp_no"
    evil_repair = query_plan("WITH x AS (DELETE FROM employees RETURNING emp_no) SELECT emp_no FROM x")
    planner = FakePlanner([bad], [evil_repair])
    svc, ex = make_service(planner)
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.status == "error" and resp.error.code == "policy_rejected"
    assert [a.outcome for a in resp.sql.attempts] == ["execution_error", "policy_rejected"]
    assert len(ex.calls) == 1  # only the first (valid but failing) query ran


async def test_repair_is_bounded_to_one(make_service, store):
    bad = query_plan("SELECT c.first_name FROM employees e JOIN current_dept_emp c ON c.emp_no = e.emp_no")
    planner = FakePlanner([bad], [bad, bad, bad])
    svc, ex = make_service(planner)
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.status == "error" and "repaired query also failed" in resp.error.message
    assert len(planner.repair_calls) == 1 and len(ex.calls) == 2


async def test_injected_fault_is_labelled_and_repaired(make_service, store):
    svc, ex = make_service()
    cid = await new_conv(store)
    q = SUGGESTED_QUESTIONS[3]
    resp = await svc.ask(cid, AskRequest(question=q, inject_fault="undefined_column"))
    assert resp.status == "answered" and resp.sql.repaired
    assert resp.fault_injection and resp.sql.attempts[0].fault_injected
    assert resp.sql.attempts[0].sqlstate == "42703"


async def test_fault_injection_can_be_disabled(make_service, store, settings):
    svc, _ = make_service(settings_override=settings.model_copy(update={"enable_fault_injection": False}))
    resp = await svc.ask(await new_conv(store), AskRequest(question=SUGGESTED_QUESTIONS[0], inject_fault="undefined_column"))
    assert resp.error.code == "fault_injection_disabled"


async def test_timeout_is_enforced_independently_of_row_limit(store, ctx, settings):
    from t2rtd.service import TurnService

    s = make_test_settings(statement_timeout_ms=150)
    ex = Executor(s)
    await ex.open()
    try:
        # Returns one row, but has to scan ~1.6 billion pairs: a LIMIT would not help.
        heavy = query_plan("SELECT COUNT(*) AS n FROM salaries a CROSS JOIN salaries b WHERE a.salary + b.salary = -1")
        svc = TurnService(s, ctx, FakePlanner([heavy]), ex, store)
        resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
        assert resp.error.code == "query_timeout" and resp.error.retryable
        assert resp.sql.attempts[0].sqlstate == "57014"
    finally:
        await ex.close()


async def test_row_limit_and_truncation_metadata(make_service, store):
    svc, _ = make_service(FakePlanner([query_plan("SELECT emp_no, first_name FROM employees ORDER BY emp_no")]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.result.row_count == 200 and resp.result.truncated
    assert resp.result.truncation_reason == "row_limit_200"
    assert "truncated" in resp.answer_summary


async def test_empty_result_and_bound_params(make_service, store):
    svc, ex = make_service()
    resp = await svc.ask(await new_conv(store), AskRequest(question="List current employees in the Legal department."))
    assert resp.status == "answered" and resp.result.row_count == 0
    assert resp.answer_summary == "The query ran successfully and returned no rows."
    assert "Legal" not in ex.calls[0]  # the value is bound as $1, not interpolated
    assert resp.sql.params[0].value == "Legal"


async def test_malformed_model_output_runs_nothing(make_service, store):
    junk = '{"kind": "query", "sql": "SELECT 1"}'  # missing required fields
    svc, ex = make_service(FakePlanner([junk]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.status == "error" and resp.error.code == "planner_malformed_output"
    assert ex.calls == []


async def test_inconsistent_plan_rejected(make_service, store):
    bad = query_plan("SELECT 1 AS one", kind="refusal", refusal_reason="x")
    svc, ex = make_service(FakePlanner([__import__("json").dumps(bad)]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.error.code == "planner_malformed_output" and ex.calls == []


async def test_provider_error_is_reported(make_service, store):
    svc, _ = make_service(FakePlanner([PlannerError("provider_error", "Could not reach the model provider.")]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.error.code == "planner_provider_error" and resp.error.retryable


async def test_unsupported_chart_falls_back_to_table(make_service, store):
    pres = {"type": "pie", "title": "t", "x_field": "first_name", "y_fields": ["last_name"], "y_label": None,
            "value_format": "integer", "top_n": None, "pie_denominator": None, "card_fields": []}
    svc, _ = make_service(FakePlanner([query_plan("SELECT first_name, last_name FROM employees ORDER BY emp_no LIMIT 3", presentation=pres)]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.presentation.type == "table"
    assert "not numeric" in resp.presentation_warnings[0]


async def test_chart_with_unknown_field_falls_back(make_service, store):
    pres = {"type": "bar", "title": "t", "x_field": "dept_name", "y_fields": ["revenue"], "y_label": None,
            "value_format": "integer", "top_n": None, "pie_denominator": None, "card_fields": []}
    svc, _ = make_service(FakePlanner([query_plan("SELECT dept_name FROM departments ORDER BY dept_name", presentation=pres)]))
    resp = await svc.ask(await new_conv(store), AskRequest(question="q"))
    assert resp.presentation.type == "table" and "revenue" in resp.presentation_warnings[0]


async def test_malicious_text_is_returned_as_plain_data(make_service, store):
    payload = "<img src=x onerror=alert(1)><script>alert(2)</script>"
    sql = "SELECT $1::text AS label, 1 AS n"
    svc, _ = make_service(FakePlanner([query_plan(sql, params=[{"name": "label", "type": "text", "value": payload}])]))
    resp = await svc.ask(await new_conv(store), AskRequest(question=payload))
    assert resp.result.rows[0][0] == payload  # unchanged string; the UI renders it as text
    assert resp.question == payload


async def test_cards_presentation(make_service, store):
    svc, _ = make_service()
    resp = await svc.ask(await new_conv(store), AskRequest(question="Who manages each department right now? Show them as cards."))
    assert resp.presentation.type == "cards" and resp.result.row_count == 9


async def test_session_isolation(make_service, store):
    svc, _ = make_service()
    a, b = await new_conv(store), await new_conv(store)
    ra = await svc.ask(a, AskRequest(question=SUGGESTED_QUESTIONS[0]))
    # Conversation B tries to re-present A's result id: must not be visible.
    reuse = {
        "kind": "query", "explanation": "x", "data_source": "previous_result",
        "previous_result_id": ra.result.result_id, "sql": None, "params": [], "semantic": None,
        "presentation": {"type": "bar", "title": "t", "x_field": "dept_name", "y_fields": ["employee_count"], "y_label": None,
                         "value_format": "integer", "top_n": None, "pie_denominator": None, "card_fields": []},
        "clarification_question": None, "clarification_options": [], "refusal_reason": None, "refusal_category": None,
    }
    svc_b, _ = make_service(FakePlanner([reuse]))
    rb = await svc_b.ask(b, AskRequest(question="Show that as a bar chart."))
    assert rb.status == "error" and rb.error.code == "previous_result_unavailable"
    assert len(await store.turns(a)) == 1 and len(await store.turns(b)) == 1


async def test_history_window_is_six_turns(make_service, store):
    svc, _ = make_service()
    cid = await new_conv(store)
    for _ in range(8):
        await svc.ask(cid, AskRequest(question="Compare department performance."))
    assert len(await store.turns(cid)) == 8
    ctx_turns = await store.recent_context(cid)
    assert len(ctx_turns) == 6 and all("question" in t for t in ctx_turns)


async def test_reset_deletes_state(make_service, store):
    svc, _ = make_service()
    cid = await new_conv(store)
    r = await svc.ask(cid, AskRequest(question=SUGGESTED_QUESTIONS[0]))
    await store.delete(cid)
    assert await store.turns(cid) == []
    assert await store.load_result(cid, r.result.result_id) is None
    with pytest.raises(ConversationNotFound):
        await store.get_meta(cid, "local-demo-user")


async def test_expiry(settings):
    st = SessionStore(settings.redis_url, ttl_s=1, history_turns=6)
    cid = (await st.create("local-demo-user"))["conversation_id"]
    await st.get_meta(cid, "local-demo-user")
    await asyncio.sleep(1.3)
    with pytest.raises(ConversationNotFound):
        await st.get_meta(cid, "local-demo-user")
    await st.close()


async def test_overlapping_turns_are_serialised(make_service, store):
    """Two requests fired together in one conversation: the follow-up must see the first
    turn's result (no stale-context race), because turns hold a per-conversation lock."""
    svc, _ = make_service()
    cid = await new_conv(store)
    first = asyncio.create_task(svc.ask(cid, AskRequest(question=SUGGESTED_QUESTIONS[0])))
    await asyncio.sleep(0)  # let the first acquire the lock
    second = asyncio.create_task(svc.ask(cid, AskRequest(question=SUGGESTED_QUESTIONS[1])))
    r1, r2 = await asyncio.gather(first, second)
    assert r1.status == r2.status == "answered"
    assert r2.result.result_id == r1.result.result_id
    turns = await store.turns(cid)
    assert [t["response"]["turn_id"] for t in turns] == [r1.turn_id, r2.turn_id]


async def test_busy_conversation_times_out(store):
    cid = await new_conv(store)
    async with store.turn_lock(cid, wait_s=1):
        with pytest.raises(ConversationBusy):
            async with store.turn_lock(cid, wait_s=0.3):
                pass
