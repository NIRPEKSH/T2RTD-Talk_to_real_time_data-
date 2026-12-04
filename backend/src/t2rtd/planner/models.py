"""The planner's structured output contract.

One model call returns exactly one Plan, which is one of:
  * kind="query"          -> SQL + bound params + semantic summary + presentation spec,
                             or a request to re-present a previous result (no new SQL);
  * kind="clarification"  -> a question back to the user;
  * kind="refusal"        -> why the request cannot be served (no SQL is run).

The JSON schema sent to the API is generated from these models, and every response is
validated again with Pydantic (strict, extra fields forbidden) before anything acts on it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ChartType = Literal["table", "bar", "line", "pie", "metric", "cards"]
ValueFormat = Literal["integer", "decimal", "currency_usd", "percent", "text", "date"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParamSpec(Strict):
    name: str = Field(description="Short name for display, e.g. 'department'")
    type: Literal["text", "integer", "numeric", "date"]
    value: str = Field(description="Value as a string; converted to `type` by the server")


class FilterSpec(Strict):
    field: str
    op: str
    value: str


class SemanticSummary(Strict):
    metric: str = Field(description="What is measured, e.g. 'current headcount'")
    filters: list[FilterSpec]
    grouping: list[str]
    time_range: str | None


class PresentationSpec(Strict):
    type: ChartType
    title: str
    x_field: str | None = Field(
        description="Category/label column (bar, line, pie, metric label, card title)"
    )
    y_fields: list[str] = Field(description="Numeric value column(s); pie and metric use the first")
    y_label: str | None
    value_format: ValueFormat
    top_n: int | None = Field(
        description="Only for re-presenting a previous ordered result: keep its first N rows"
    )
    pie_denominator: Literal["shown_rows", "all_rows"] | None = Field(
        description="For pie charts: shares are of the rows shown, or of all rows in the result"
    )
    card_fields: list[str] = Field(description="Extra columns shown on each card (cards type)")


class Plan(Strict):
    kind: Literal["query", "clarification", "refusal"]
    explanation: str = Field(
        description="One or two sentences for the user describing what will be computed. "
        "Never state numeric results: they do not exist yet."
    )
    data_source: Literal["new_query", "previous_result"] | None
    previous_result_id: str | None
    sql: str | None
    params: list[ParamSpec]
    semantic: SemanticSummary | None
    presentation: PresentationSpec | None
    clarification_question: str | None
    clarification_options: list[str]
    refusal_reason: str | None
    refusal_category: Literal["destructive", "out_of_scope", "sensitive", "unsupported"] | None

    @model_validator(mode="after")
    def _consistent(self) -> Plan:
        if self.kind == "query":
            if self.data_source is None or self.presentation is None:
                raise ValueError("query plans need data_source and presentation")
            if self.data_source == "new_query":
                if not self.sql:
                    raise ValueError("new_query plans need sql")
                if self.semantic is None:
                    raise ValueError("new_query plans need a semantic summary")
            if self.data_source == "previous_result" and not self.previous_result_id:
                raise ValueError("previous_result plans need previous_result_id")
        elif self.kind == "clarification":
            if not self.clarification_question:
                raise ValueError("clarification plans need clarification_question")
            if self.sql:
                raise ValueError("clarification plans must not carry SQL")
        elif self.kind == "refusal":
            if not self.refusal_reason:
                raise ValueError("refusal plans need refusal_reason")
            if self.sql:
                raise ValueError("refusal plans must not carry SQL")
        return self


def strict_json_schema(model: type[BaseModel] = Plan) -> dict:
    """Inline $refs and make every object closed with all properties required, as
    structured outputs expect."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            out = {k: resolve(v) for k, v in node.items() if k not in ("title", "default")}
            if out.get("type") == "object" and "properties" in out:
                out["additionalProperties"] = False
                out["required"] = list(out["properties"].keys())
            return out
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(schema)
