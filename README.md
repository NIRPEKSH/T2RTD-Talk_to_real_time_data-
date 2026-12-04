# T2RTD: Talk to Real-Time Data

A business user asks a question about a database in plain English. T2RTD plans a query with a
language model, **deterministically validates and executes it read-only against PostgreSQL**,
and answers with the actual rows, a chart or card bound to those same rows, and the exact SQL,
parameters, query time and request details.

This is a fresh, code-based reconstruction of earlier n8n/Flowise proofs of concept, built
from the documented v2 behaviour. It is an interview-ready POC, **not a production system**.

```
Chat UI (React) ──► Python API (FastAPI) ──► Planner: one structured model call
                                               │  returns query plan | clarification | refusal
                                               ▼
                              SQL policy (PostgreSQL parser AST allowlist)
                                               ▼
                 Restricted execution (reader role, READ ONLY txn, 8 s timeout, 200 rows)
                                               ▼
              Structured result ──► presentation check ──► trusted UI components
                       ▲
          Redis: 6-turn structured context, result references, 2 h expiry, turn lock
```

## Status at a glance (honest)

| Area | State |
|---|---|
| Backend (schema, seed, reader role, context, validator, executor, repair, sessions, API) | Done, 111 automated tests passing against real Postgres + Redis (incl. an offline contract test of the Anthropic adapter) |
| Frontend (chat, tables, bar/line/pie, metric and card layouts, SQL details, recovery) | Done, 21 browser checks passing (Playwright, real API, replay planner) |
| Nine-question demo + labelled repair fixture | Works end to end in **replay mode** |
| **Live model validation** | **Not run yet.** No `ANTHROPIC_API_KEY` was available in the build environment. The adapter is implemented and type-checked but has not made a real call. Run `make eval` with a key to produce the first live report. |
| Original Notion design pages | **Not read.** They live in a personal Notion workspace the build environment could not access. See [docs/design-coverage.md](docs/design-coverage.md). |
| Original dataset | Not recovered. A deterministic synthetic equivalent with the same six-table shape and `9999-01-01` convention is used; all expected values are freshly computed. |

Details and evidence: [docs/verification.md](docs/verification.md).

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/), Node 20+, and Docker (or a local PostgreSQL 16
and Redis 7).

```bash
cp .env.example .env            # add ANTHROPIC_API_KEY, or set T2RTD_PLANNER=replay
make install                    # uv sync + npm ci
make infra-up                   # Postgres on 127.0.0.1:55432, Redis on 127.0.0.1:56379
make db-setup                   # schema, deterministic seed, reader role, semantic context
make test                       # 111 backend tests (no model key needed)
make api                        # terminal 1: http://127.0.0.1:8000
make web                        # terminal 2: http://127.0.0.1:5173
```

Then open http://127.0.0.1:5173 and click the demo questions in order.

Without Docker, point `T2RTD_ADMIN_DATABASE_URL`, `T2RTD_DATABASE_PORT` and `T2RTD_REDIS_URL`
at your local services (the admin user needs rights to create roles), then run the same
`make db-setup`.

Useful commands: `make db-reset` (rebuild data), `make context` (refresh semantic context after
a schema or definition change), `make eval` (deterministic end-to-end evaluation against the
running API), `make e2e` (browser walkthrough + screenshots), `make demo-check` (prints the
reader role's enforced settings).

### Replay mode

With `T2RTD_PLANNER=replay` the planner returns **hand-authored fixtures** for the demo
questions instead of calling a model. Everything after planning (validation, execution,
results, charts) is real. The API labels every such response and the UI shows a purple
"Replay fixture" badge and banner. Questions without a fixture fail loudly; nothing is
silently substituted.

## Repository layout

```
backend/            FastAPI app, planner, SQL policy, executor, sessions, CLI, tests
  src/t2rtd/        application code (see docs/architecture.md for the module map)
  fixtures/         replay plans (labelled, not model output)
  tests/            pytest suite (real Postgres + Redis)
frontend/           React + TypeScript (Vite, Recharts); e2e/ browser walkthrough
db/schema.sql       demo schema, constraints and reviewed views
context/            reviewed business context (YAML) + generated versioned context (JSON)
reference/          independent reference SQL and pure-Python expected answers
docs/               architecture, API, definitions, demo, verification, backlog, interview notes
```

## Documentation

- [Architecture](docs/architecture.md) and [API contract](docs/api.md)
- [Business definitions, dataset and reference SQL](docs/business-definitions.md)
- [Demo walkthrough (5 to 8 minutes)](docs/demo-walkthrough.md)
- [Verification results](docs/verification.md) and [evaluation reports](docs/evaluation/)
- [Troubleshooting](docs/troubleshooting.md)
- [Authentication and production-hardening backlog](docs/backlog.md)
- [Interview notes: probabilistic planning vs deterministic execution](docs/interview-notes.md)
- [Design coverage and limitations](docs/design-coverage.md)

## Scope boundaries

One PostgreSQL database, one model provider (Anthropic), one SQL dialect. No n8n, Flowise, MCP,
vector retrieval, fine-tuning or autonomous agents. No authentication: a fixed local demo actor
with server-generated conversation ids. Run locally only; do not deploy this unauthenticated
app publicly.
