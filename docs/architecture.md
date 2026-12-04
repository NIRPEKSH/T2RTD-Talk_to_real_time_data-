# Architecture

T2RTD is a direct application, not an agent framework. One model call plans; everything after
it is ordinary deterministic code.

```mermaid
flowchart LR
  UI[React chat UI] -->|POST /api/conversations/:id/turns| API[FastAPI]
  API --> LOCK[Redis turn lock<br/>per conversation]
  LOCK --> CTX[Recent 6 turns<br/>structured context]
  CTX --> PLAN[Planner<br/>one structured model call]
  PLAN -->|clarification / refusal| RESP[Typed TurnResponse]
  PLAN -->|re-present previous result| RES[(Redis result store)]
  PLAN -->|new query| VAL[SQL policy<br/>pglast AST allowlist]
  VAL -->|violation: never repaired| RESP
  VAL --> EXE[Executor<br/>reader role, READ ONLY,<br/>SET LOCAL timeout, 200 rows]
  EXE -->|repairable error, once| PLAN2[Repair call] --> VAL
  EXE --> RES
  RES --> PRES[Presentation check<br/>fields, types, pie rules]
  PRES --> RESP --> UI
  subgraph offline[Off the request path]
    DISC[t2rtd refresh-context<br/>live metadata + reviewed YAML] --> SEM[(semantic_context.json<br/>versioned)]
  end
  SEM -. loaded at startup .-> PLAN
  SEM -. allowlists .-> VAL
```

## Request path, step by step

1. **Turn lock.** `SessionStore.turn_lock` takes a Redis `SET NX` lock per conversation
   (released with a compare-and-delete script). Overlapping requests in one conversation run
   one after another, so a follow-up always sees the state the previous turn left. A request
   that cannot get the lock within 45 s gets HTTP 409.
2. **Structured context.** The last six turns are read as structured records (question,
   outcome, metric, filters, grouping, SQL, params, result id, column names, row count,
   presentation type, query timestamp, five preview rows), not concatenated chat text.
3. **Plan.** `AnthropicPlanner` sends one Messages API request with a static, cacheable
   system prompt (rules + versioned schema context) and the turn data as delimited JSON.
   Structured outputs constrain the response to the `Plan` JSON schema; Pydantic then
   re-validates it (extra fields forbidden, cross-field rules such as "a refusal carries no
   SQL"). A plan is exactly one of: `query` (new SQL, or re-present a previous result id),
   `clarification`, `refusal`.
4. **Validate.** `SqlPolicy` parses with pglast, which embeds PostgreSQL's own parser, and
   walks the entire tree with allowlists for node types, relations, columns, functions and
   casts. Details below.
5. **Execute.** `Executor.run` uses a pool of connections as the `t2rtd_reader` role:
   `SET TRANSACTION READ ONLY`, `SET LOCAL statement_timeout`, `SET LOCAL search_path = hr`,
   a server-side cursor that fetches at most 201 rows, then rollback. Values are bound as
   `$n` parameters. Errors become a SQLSTATE plus a sanitised one-line message.
6. **Repair (at most once).** Only errors that mean "the SQL is wrong" are eligible
   (undefined column/table/function, grouping error, type mismatch, bad literal, division by
   zero). The repair call gets the failed SQL and sanitised error; the repaired SQL goes
   through validation and the restricted executor again. Policy violations, timeouts and
   permission errors are never repaired.
7. **Result and presentation.** The result is stored in Redis under a server-generated id.
   `validate_presentation` checks the model's layout choice against the actual columns and
   values (fields exist, values numeric, pie values non-negative and at most 8 slices,
   metric has one row, etc.) and falls back to a table with a visible warning if not. The
   headline (`answer_summary`) is generated from result values by code, never by the model.
8. **Store and respond.** The turn record (structured context + full response) is appended
   to the conversation list, all keys get their 2 hour expiry refreshed.

### Re-using a previous result

"Show that as a bar chart" returns `data_source = previous_result` with a result id. The
server loads that result **from the same conversation only**, optionally keeps the first N
rows (`top_n`) of the already ordered result, and responds with `source = previous_result`,
the **original** `executed_at`, and `reused_from_turn_id`. No SQL runs. A new data question
always runs a new query.

## Defence in depth for SQL

| Layer | Enforced by | Stops |
|---|---|---|
| Prompt rules | planner system prompt | most mistakes early (not trusted) |
| Strict output schema | structured outputs + Pydantic | malformed or contradictory plans |
| AST allowlist | `sqlpolicy.py` (PostgreSQL parser) | DML/DDL, modifying CTEs, SELECT INTO, FOR UPDATE, multiple statements, WITH RECURSIVE, functions in FROM, unapproved relations/columns/functions/casts, system columns, param mismatches |
| Role privileges | `t2rtd_reader`: SELECT on 8 approved relations, NOINHERIT, no CREATE, no public schema | anything the validator missed that needs privileges |
| Role defaults | `default_transaction_read_only=on`, `statement_timeout=8s`, `search_path=hr`, `lock_timeout`, `idle_in_transaction_session_timeout` | writes, runaway queries, search-path tricks even outside the app |
| Transaction | `SET TRANSACTION READ ONLY` + `SET LOCAL` + forced rollback | writes, timeout overrides leaking between requests |
| Result bounds | server-side cursor, 200 rows, 500 chars per cell, 512 KB per response | memory and payload blow-ups (with truncation metadata) |
| Error hygiene | `sanitise_db_message` | credentials/hosts in error text |

The admin credentials (`T2RTD_ADMIN_DATABASE_URL`) are used only by `t2rtd setup-db`. The API
process never opens a privileged connection. Model and database credentials stay server side;
the browser talks only to `/api`.

## Discovery and the semantic context (off the request path)

`t2rtd refresh-context` connects **as the reader role**, reads `information_schema` and
`pg_constraint` for the approved relations, merges `context/business_context.yaml` (reviewed
descriptions, definitions, join rules, tie-break rules, synonyms, unsupported terms,
examples) and writes `context/semantic_context.json` with a version
`s<schema fingerprint>-b<business version>-<yaml hash>`. The API loads it once at startup,
compares the live schema fingerprint and reports drift on `/api/health`; it never rebuilds
the context silently. For a six-table schema the whole context fits in the prompt, so there is
no embedding-based table selection.

## Module map (`backend/src/t2rtd/`)

| Module | Responsibility |
|---|---|
| `config.py` | settings from env / `.env` (all secrets backend-only) |
| `cli.py` | `setup-db`, `reset-db`, `refresh-context`, `write-expected`, `check` |
| `seed.py` | deterministic generator + pure-Python expected answers |
| `context.py` | discovery, versioned semantic context, prompt rendering |
| `planner/models.py` | `Plan` contract and its strict JSON schema |
| `planner/prompt.py` | system prompt and turn/repair messages |
| `planner/__init__.py` | Anthropic adapter, replay planner, error types |
| `sqlpolicy.py` | AST allowlist validator |
| `executor.py` | restricted execution, bounds, error sanitising, repair eligibility |
| `presentation.py` | presentation validation and fallbacks, data-derived headline |
| `session.py` | Redis conversation state, result store, turn lock |
| `service.py` | turn orchestration |
| `faults.py` | demo-only injected fault for the repair path |
| `api.py` | HTTP endpoints |
| `evaluate.py` | deterministic end-to-end evaluation |

## Frontend

React 19 + TypeScript on Vite, Recharts for charts. `src/api.ts` mirrors the response
contract. Every chart, card and table renders from `result.rows` of the same response; the UI
never computes or asks for chart data elsewhere. All text is rendered as React text nodes
(no `dangerouslySetInnerHTML`, no Markdown HTML), so data and questions containing HTML are
shown literally. Custom HTML fragments from the model are **not supported**: layouts come
from a fixed set of components (table, bar, line, pie, metric, cards).
