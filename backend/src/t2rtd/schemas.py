"""Public API contract (also exported to frontend/src/api/types.ts by hand; see docs/api.md)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from t2rtd.planner.models import PresentationSpec, SemanticSummary

Status = Literal["answered", "clarification", "refused", "error"]


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    inject_fault: Literal["undefined_column"] | None = Field(
        default=None,
        description="Demo only: deliberately break the first SQL attempt to show the repair "
        "path. Labelled in the response. Disabled unless T2RTD_ENABLE_FAULT_INJECTION=true.",
    )


class Column(BaseModel):
    name: str
    type: str


class ResultPayload(BaseModel):
    result_id: str
    columns: list[Column]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    truncation_reason: str | None
    source: Literal["database", "previous_result"]
    executed_at: str = Field(description="When the database query that produced these rows ran (UTC)")
    reused_from_turn_id: str | None = None
    rows_before_top_n: int | None = None


class BoundParam(BaseModel):
    position: int
    name: str
    type: str
    value: str
    redacted: bool = False


class SqlAttempt(BaseModel):
    attempt: int
    sql: str
    outcome: Literal["executed", "policy_rejected", "execution_error", "not_run"]
    detail: str | None = None
    sqlstate: str | None = None
    fault_injected: bool = False


class SqlInfo(BaseModel):
    text: str
    pretty: str
    params: list[BoundParam]
    relations: list[str]
    from_previous_turn: bool = False
    repaired: bool = False
    attempts: list[SqlAttempt]


class Clarification(BaseModel):
    question: str
    options: list[str]


class Refusal(BaseModel):
    reason: str
    category: str | None


class ErrorInfo(BaseModel):
    code: str
    message: str
    retryable: bool


class Timing(BaseModel):
    total_ms: float
    planner_ms: float = 0
    validation_ms: float = 0
    execution_ms: float = 0
    repair_planner_ms: float = 0


class PlannerInfo(BaseModel):
    mode: Literal["anthropic", "replay"]
    label: str
    model: str | None
    context_version: str
    usage: dict = Field(default_factory=dict)


class PresentationExtras(BaseModel):
    pie_total: float | None = None
    pie_note: str | None = None


class TurnResponse(BaseModel):
    status: Status
    request_id: str
    conversation_id: str
    turn_id: str
    question: str
    created_at: str
    message: str = Field(description="User-facing explanation of what was computed")
    answer_summary: str | None = Field(None, description="Headline derived only from result values")
    semantic: SemanticSummary | None = None
    result: ResultPayload | None = None
    presentation: PresentationSpec | None = None
    presentation_extras: PresentationExtras | None = None
    presentation_warnings: list[str] = Field(default_factory=list)
    sql: SqlInfo | None = None
    clarification: Clarification | None = None
    refusal: Refusal | None = None
    error: ErrorInfo | None = None
    timing: Timing
    planner: PlannerInfo
    fault_injection: str | None = None


class ConversationCreated(BaseModel):
    conversation_id: str
    created_at: str
    expires_in_s: int


class ConversationState(BaseModel):
    conversation_id: str
    created_at: str
    turns: list[TurnResponse]
