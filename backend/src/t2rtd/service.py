"""Turn orchestration: plan -> (validate -> execute [-> one repair -> revalidate -> execute])
-> structured result -> presentation check -> stored turn.

Probabilistic step: the planner (one structured model call).
Deterministic steps: everything after it. Nothing the model returns is executed or rendered
until code in this module and its helpers has validated it.
"""

from __future__ import annotations

import datetime as dt
import decimal
import logging
import time
import uuid

from t2rtd.config import Settings
from t2rtd.context import SemanticContext
from t2rtd.executor import ExecutionError, Executor
from t2rtd.faults import inject_undefined_column
from t2rtd.planner import Planner, PlannerError, PlannerOutput
from t2rtd.planner.models import ParamSpec, Plan
from t2rtd.presentation import answer_summary, table_spec, validate_presentation
from t2rtd.schemas import (
    AskRequest,
    BoundParam,
    Clarification,
    Column,
    ErrorInfo,
    PlannerInfo,
    PresentationExtras,
    Refusal,
    ResultPayload,
    SqlAttempt,
    SqlInfo,
    Timing,
    TurnResponse,
)
from t2rtd.session import SessionStore
from t2rtd.sqlpolicy import SqlPolicy, pretty

log = logging.getLogger("t2rtd.turn")

SENSITIVE_PARAM_NAMES = {"birth_date", "password", "token", "secret"}
PREVIEW_ROWS = 5


class ParamError(ValueError):
    pass


def convert_params(specs: list[ParamSpec]) -> list:
    out = []
    for p in specs:
        try:
            if p.type == "integer":
                out.append(int(p.value))
            elif p.type == "numeric":
                out.append(decimal.Decimal(p.value))
            elif p.type == "date":
                out.append(dt.date.fromisoformat(p.value))
            else:
                out.append(p.value)
        except (ValueError, decimal.InvalidOperation) as exc:
            raise ParamError(f"Parameter {p.name!r} is not a valid {p.type}: {p.value[:40]!r}") from exc
    return out


def display_params(specs: list[ParamSpec]) -> list[BoundParam]:
    out = []
    for i, p in enumerate(specs, start=1):
        redacted = p.name.lower() in SENSITIVE_PARAM_NAMES
        value = "•••" if redacted else (p.value if len(p.value) <= 80 else p.value[:79] + "…")
        out.append(BoundParam(position=i, name=p.name, type=p.type, value=value, redacted=redacted))
    return out


class TurnService:
    def __init__(self, settings: Settings, ctx: SemanticContext, planner: Planner,
                 executor: Executor, store: SessionStore):
        self.s = settings
        self.ctx = ctx
        self.planner = planner
        self.executor = executor
        self.store = store
        self.policy = SqlPolicy.from_context(ctx)
        self.relation_columns = {n: ctx.columns_of(n) for n in ctx.relations}

    def _planner_info(self, out: PlannerOutput | None) -> PlannerInfo:
        return PlannerInfo(
            mode=self.planner.mode,
            label=self.planner.label,
            model=(out.model if out and out.model else self.planner.model),
            context_version=self.ctx.version,
            usage=out.usage if out else {},
        )

    async def ask(self, cid: str, req: AskRequest) -> TurnResponse:
        async with self.store.turn_lock(cid, self.s.turn_lock_wait_s):
            history = await self.store.recent_context(cid)
            resp, context = await self._run_turn(cid, req, history)
            await self.store.append_turn(cid, {"context": context, "response": resp.model_dump()})
        log.info(
            "turn request_id=%s conv=%s status=%s planner=%s total_ms=%.0f",
            resp.request_id, cid, resp.status, resp.planner.mode, resp.timing.total_ms,
        )
        return resp

    async def _run_turn(self, cid: str, req: AskRequest, history: list[dict]):
        t0 = time.perf_counter()
        timing = Timing(total_ms=0)
        base = dict(
            request_id="req_" + uuid.uuid4().hex[:12],
            conversation_id=cid,
            turn_id="t_" + uuid.uuid4().hex[:10],
            question=req.question,
            created_at=dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds"),
        )
        context = {"turn_id": base["turn_id"], "question": req.question}

        def finish(**kw) -> tuple[TurnResponse, dict]:
            timing.total_ms = round((time.perf_counter() - t0) * 1000, 1)
            kw.setdefault("planner", self._planner_info(None))
            resp = TurnResponse(**base, timing=timing, **kw)
            context["status"] = resp.status
            return resp, context

        def error(code: str, message: str, retryable: bool, **kw):
            context["error"] = code
            return finish(status="error", message=message,
                          error=ErrorInfo(code=code, message=message, retryable=retryable), **kw)

        if req.inject_fault and not self.s.enable_fault_injection:
            return error("fault_injection_disabled", "Fault injection is disabled on this server.", False)

        # 1. Plan (the only probabilistic step)
        try:
            out = await self.planner.plan(req.question, history)
        except PlannerError as exc:
            retry = exc.kind in ("provider_error", "malformed_output")
            return error(f"planner_{exc.kind}", exc.message, retry)
        timing.planner_ms = out.latency_ms
        plan = out.plan
        pinfo = self._planner_info(out)
        context.update(kind=plan.kind, explanation=plan.explanation)

        if plan.kind == "clarification":
            context["clarification_question"] = plan.clarification_question
            return finish(
                status="clarification", message=plan.clarification_question, planner=pinfo,
                clarification=Clarification(question=plan.clarification_question,
                                            options=plan.clarification_options[:4]),
            )
        if plan.kind == "refusal":
            return finish(
                status="refused", message=plan.refusal_reason, planner=pinfo,
                refusal=Refusal(reason=plan.refusal_reason, category=plan.refusal_category),
            )

        # 2a. Re-present a previous result (no new query; original timestamp kept)
        if plan.data_source == "previous_result":
            return await self._from_previous(cid, plan, pinfo, finish, error, context)

        # 2b. New query: validate -> execute, with at most one repair
        attempts: list[SqlAttempt] = []
        fault_note = None
        sql = plan.sql
        if req.inject_fault == "undefined_column":
            sql, fault_note = inject_undefined_column(sql, self.relation_columns)
        repaired = False
        result = None
        for attempt in (1, 2):
            try:
                params = convert_params(plan.params)
            except ParamError as exc:
                attempts.append(SqlAttempt(attempt=attempt, sql=sql, outcome="policy_rejected", detail=str(exc)))
                return error("policy_rejected", f"The query was not run: {exc}", True, planner=pinfo,
                             sql=self._sql_info(sql, plan, attempts, repaired), fault_injection=fault_note)
            v0 = time.perf_counter()
            verdict = self.policy.validate(sql, n_params=len(params))
            timing.validation_ms += round((time.perf_counter() - v0) * 1000, 2)
            if not verdict.ok:
                attempts.append(SqlAttempt(attempt=attempt, sql=sql, outcome="policy_rejected",
                                           detail=verdict.summary()))
                # Policy violations are never sent back for repair.
                return error(
                    "policy_rejected",
                    "The generated query was blocked by the SQL safety policy and was not run: "
                    + verdict.violations[0].message,
                    True, planner=pinfo, sql=self._sql_info(sql, plan, attempts, repaired),
                    fault_injection=fault_note,
                )
            try:
                result = await self.executor.run(sql, params)
                timing.execution_ms += result.duration_ms
                attempts.append(SqlAttempt(attempt=attempt, sql=sql, outcome="executed",
                                           fault_injected=bool(fault_note) and attempt == 1))
                break
            except ExecutionError as exc:
                attempts.append(SqlAttempt(attempt=attempt, sql=sql, outcome="execution_error",
                                           detail=exc.message, sqlstate=exc.sqlstate,
                                           fault_injected=bool(fault_note) and attempt == 1))
                if attempt == 2 or not exc.repairable:
                    code = {"timeout": "query_timeout", "unavailable": "database_unavailable",
                            "permission": "permission_denied"}.get(exc.kind, "query_failed")
                    msg = exc.message if attempt == 1 else f"The repaired query also failed: {exc.message}"
                    return error(code, msg, exc.kind in ("timeout", "unavailable", "query_error"),
                                 planner=pinfo, sql=self._sql_info(sql, plan, attempts, repaired),
                                 fault_injection=fault_note)
                # One bounded repair attempt; the result goes through every control again.
                try:
                    rep = await self.planner.repair(req.question, history, sql,
                                                    [p.value for p in plan.params],
                                                    exc.sqlstate, exc.message)
                except PlannerError as perr:
                    return error(f"repair_{perr.kind}", f"Query failed ({exc.message}) and repair was not possible: {perr.message}",
                                 True, planner=pinfo, sql=self._sql_info(sql, plan, attempts, repaired),
                                 fault_injection=fault_note)
                timing.repair_planner_ms = rep.latency_ms
                if rep.plan.kind != "query" or rep.plan.data_source != "new_query":
                    return error("repair_invalid", "The repair attempt did not return a runnable query.",
                                 True, planner=pinfo, sql=self._sql_info(sql, plan, attempts, repaired),
                                 fault_injection=fault_note)
                plan, sql, repaired = rep.plan, rep.plan.sql, True

        rows, columns = result.rows, [c for c in result.columns]
        stored = {
            "columns": columns, "rows": rows, "row_count": result.row_count,
            "truncated": result.truncated, "truncation_reason": result.truncation_reason,
            "executed_at": result.executed_at, "sql": sql,
            "params": [p.model_dump() for p in plan.params], "turn_id": base["turn_id"],
            "relations": sorted(self.policy.validate(sql, len(plan.params)).relations),
        }
        rid = await self.store.save_result(cid, stored)
        spec, warnings, shown, extras = validate_presentation(plan.presentation, columns, rows, allow_top_n=False)
        context.update(
            semantic=plan.semantic.model_dump() if plan.semantic else None,
            sql=sql, params=[p.model_dump() for p in plan.params], result_id=rid,
            columns=[c["name"] for c in columns], row_count=result.row_count,
            truncated=result.truncated, presentation=spec.type, executed_at=result.executed_at,
            preview_rows=rows[:PREVIEW_ROWS],
        )
        return finish(
            status="answered", message=plan.explanation, planner=pinfo, semantic=plan.semantic,
            answer_summary=answer_summary(spec, columns, shown, result.truncated),
            result=ResultPayload(
                result_id=rid, columns=[Column(**c) for c in columns], rows=shown,
                row_count=len(shown), truncated=result.truncated,
                truncation_reason=result.truncation_reason, source="database",
                executed_at=result.executed_at,
            ),
            presentation=spec, presentation_warnings=warnings,
            presentation_extras=PresentationExtras(**{k: extras[k] for k in ("pie_total", "pie_note") if k in extras}),
            sql=self._sql_info(sql, plan, attempts, repaired), fault_injection=fault_note,
        )

    async def _from_previous(self, cid, plan: Plan, pinfo, finish, error, context):
        stored = await self.store.load_result(cid, plan.previous_result_id)
        if stored is None:
            return error(
                "previous_result_unavailable",
                "That earlier result is no longer available in this conversation. Ask the data question again.",
                True, planner=pinfo,
            )
        columns, rows = stored["columns"], stored["rows"]
        spec, warnings, shown, extras = validate_presentation(
            plan.presentation or table_spec("Result"), columns, rows, allow_top_n=True
        )
        context.update(
            reused_result_id=plan.previous_result_id, result_id=plan.previous_result_id,
            sql=stored["sql"], columns=[c["name"] for c in columns], row_count=len(shown),
            presentation=spec.type, top_n=spec.top_n, executed_at=stored["executed_at"],
            preview_rows=shown[:PREVIEW_ROWS],
        )
        params = [ParamSpec(**p) for p in stored["params"]]
        return finish(
            status="answered", message=plan.explanation, planner=pinfo,
            answer_summary=answer_summary(spec, columns, shown, stored["truncated"]),
            result=ResultPayload(
                result_id=plan.previous_result_id, columns=[Column(**c) for c in columns],
                rows=shown, row_count=len(shown), truncated=stored["truncated"],
                truncation_reason=stored["truncation_reason"], source="previous_result",
                executed_at=stored["executed_at"], reused_from_turn_id=stored["turn_id"],
                rows_before_top_n=extras.get("rows_before_top_n"),
            ),
            presentation=spec, presentation_warnings=warnings,
            presentation_extras=PresentationExtras(**{k: extras[k] for k in ("pie_total", "pie_note") if k in extras}),
            sql=SqlInfo(
                text=stored["sql"], pretty=pretty(stored["sql"]), params=display_params(params),
                relations=stored.get("relations", []), from_previous_turn=True,
                attempts=[SqlAttempt(attempt=1, sql=stored["sql"], outcome="not_run",
                                     detail="Re-used the result of an earlier turn; no new query was run.")],
            ),
        )

    def _sql_info(self, sql: str, plan: Plan, attempts: list[SqlAttempt], repaired: bool) -> SqlInfo:
        verdict = self.policy.validate(sql, len(plan.params))
        return SqlInfo(
            text=sql, pretty=pretty(sql), params=display_params(plan.params),
            relations=sorted(verdict.relations), repaired=repaired, attempts=attempts,
        )
