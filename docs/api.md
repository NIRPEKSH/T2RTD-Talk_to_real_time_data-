# API contract

Base path `/api`. JSON only. No authentication (fixed local demo actor `local-demo-user`).
Source of truth: `backend/src/t2rtd/schemas.py`; the TypeScript mirror is
`frontend/src/api.ts`. FastAPI also serves an OpenAPI document at `/openapi.json` and
interactive docs at `/docs`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | DB/Redis status, planner mode/model/configured, context version and drift |
| GET | `/api/meta` | approved relations, business definitions, suggested demo questions, limits |
| POST | `/api/conversations` | create a conversation; returns `{conversation_id, created_at, expires_in_s}` (201) |
| GET | `/api/conversations/{id}` | all stored turns (used for refresh recovery) |
| DELETE | `/api/conversations/{id}` | reset: deletes turns, results and lock (204) |
| POST | `/api/conversations/{id}/turns` | ask a question; returns a `TurnResponse` |

Errors outside a turn use `{"error": {"code", "message", "retryable"}}`:
`404 conversation_not_found` (unknown or expired, start a new one), `409 conversation_busy`
(another turn in this conversation is still running after 45 s), `422` (validation).

### Ask request

```json
{ "question": "How many people currently work in each department?", "inject_fault": null }
```

`question`: 1 to 2,000 characters. `inject_fault`: `null` or `"undefined_column"`; demo only,
rejected with `fault_injection_disabled` unless `T2RTD_ENABLE_FAULT_INJECTION=true`, and the
response is labelled.

## TurnResponse

Every turn (including failures inside a turn) returns HTTP 200 with this shape:

| Field | Meaning |
|---|---|
| `status` | `answered` \| `clarification` \| `refused` \| `error` |
| `request_id`, `turn_id`, `conversation_id` | server-generated ids |
| `question`, `created_at` | echo of the question; when the turn started (UTC) |
| `message` | the planner's plain-language explanation of what was computed (never contains result numbers by contract) |
| `answer_summary` | headline built by code from result values, e.g. `Sales: $100,992.27` |
| `semantic` | `{metric, filters[], grouping[], time_range}` |
| `result` | `{result_id, columns[{name,type}], rows[][], row_count, truncated, truncation_reason, source: "database"\|"previous_result", executed_at, reused_from_turn_id, rows_before_top_n}` |
| `presentation` | validated `{type: table\|bar\|line\|pie\|metric\|cards, title, x_field, y_fields[], y_label, value_format, top_n, pie_denominator, card_fields[]}` |
| `presentation_extras` | `{pie_total, pie_note}` for pies (explicit denominator text) |
| `presentation_warnings` | e.g. why a requested chart fell back to a table |
| `sql` | `{text, pretty, params[{position,name,type,value,redacted}], relations[], from_previous_turn, repaired, attempts[{attempt, sql, outcome, detail, sqlstate, fault_injected}]}` |
| `clarification` | `{question, options[]}` |
| `refusal` | `{reason, category}` |
| `error` | `{code, message, retryable}` |
| `timing` | `{total_ms, planner_ms, validation_ms, execution_ms, repair_planner_ms}` |
| `planner` | `{mode: anthropic\|replay, label, model, context_version, usage}` |
| `fault_injection` | description of the injected fault, or null |

`result.executed_at` is the time the database query that produced the rows ran. When a turn
re-presents an earlier result, it keeps the earlier timestamp and `source` is
`previous_result`.

Result values: integers stay integers, `numeric` values become JSON numbers, dates ISO strings,
text is returned verbatim (HTML is data, not markup) and cut at 500 characters. At most 200
rows; `truncated` + `truncation_reason` (`row_limit_200` or `response_size_limit`) say when
more existed. Parameter values longer than 80 characters are shortened for display, and
parameters with sensitive names are shown as `•••`.

### Error codes inside a turn

| code | Meaning | retryable |
|---|---|---|
| `planner_not_configured` | no model key on the server | no |
| `planner_provider_error` | provider unreachable, rate limited, timed out, rejected key | yes |
| `planner_malformed_output` | model output failed the strict schema | yes |
| `planner_model_refused` | the provider declined the request | no |
| `planner_no_fixture` | replay mode has no fixture for this question | no |
| `policy_rejected` | SQL blocked by the policy (or an invalid parameter); never repaired, never run | yes (rephrase) |
| `query_timeout` | exceeded the statement timeout (8 s) | yes |
| `query_failed` | database error after the single repair attempt (or not repairable) | yes |
| `permission_denied` | reader role lacked privilege / read-only violation | no |
| `database_unavailable` | connection problem | yes |
| `repair_*` | the repair call itself failed or returned a non-query | yes |
| `previous_result_unavailable` | referenced result expired or belongs to another conversation | yes |
| `fault_injection_disabled` | demo fault requested but disabled | no |
