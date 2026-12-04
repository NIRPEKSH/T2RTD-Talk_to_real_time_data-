# Verification results

Fresh evidence for this implementation, recorded on 2026-12-04 in the build environment
(Linux container, PostgreSQL 16.15, Redis 7.0, Python 3.12, Node 22, Chromium via
Playwright). The Notion walkthrough's historical "9 scenarios / 24 tests" refer to the
earlier n8n/Flowise POCs and are **not** results for this code.

## Summary

| Check | Result | How to reproduce |
|---|---|---|
| Backend automated tests | **111 passed** (57 policy, 11 reference, 29 service, 6 HTTP, 8 adapter contract) | `make test` |
| Browser walkthrough (real API + web, replay planner) | **21 checks passed**, 0 console errors | `make e2e` |
| Deterministic end-to-end evaluation, replay mode | **10/27** (rehearsed 9/9; repair fixture 1/1; the 17 unseen variants fail by design with `planner_no_fixture`) | `make eval` with `T2RTD_PLANNER=replay` |
| **Live model evaluation** | **Not run.** No `ANTHROPIC_API_KEY` in the build environment | `make eval` with a key |
| Live provider call | **Not verified.** The adapter is built on the current SDK (`anthropic` 2.17); an offline contract test checks the request it builds (model, strict JSON schema, adaptive thinking, effort, fallbacks, prompt caching) and its error handling through a mocked transport, but it has never reached the real API | first live `make eval` |
| Docker Compose infra | **Not run** (no Docker daemon in the build environment); the same Postgres 16 / Redis 7 versions were run natively | `make infra-up` |

## What the backend tests prove (`backend/tests/`)

All run against the real seeded PostgreSQL and Redis, with replay or scripted planners.

- **Reference correctness:** each reference SQL equals the expected answer computed in pure
  Python from the generator (two independent paths). Each replay fixture's SQL (written
  against the views) equals the reference result: row count, order, column count, values
  within 0.005, no duplicate rows.
- **Data invariants:** one current department per current employee; current employees and
  current salaries are the same set; nothing dated after the as-of date except the marker;
  the top-five salary tie exists; every demo year has hires.
- **Policy (57 cases):** allowed analytical shapes (CTEs, window functions, UNION, CASE,
  EXISTS, casts, params) pass; DML/DDL, MERGE, modifying CTEs, `SELECT INTO`,
  `FOR UPDATE/SHARE`, multiple statements, `WITH RECURSIVE`, `pg_sleep`, `pg_read_file`,
  `set_config`, `current_setting`, `dblink`, schema-qualified functions, `generate_series` in
  FROM, `TABLESAMPLE`, catalog/information_schema/public relations, system columns, unknown
  columns, `regclass` casts, `CURRENT_USER`, `COPY`, `SET`, `DO`, `CALL`, `EXPLAIN`, bare
  `VALUES`, parse errors and parameter mismatches are rejected, including when nested in
  subqueries and CTEs.
- **Turn behaviour:** full nine-question flow (5 database queries, 2 re-uses, 1
  clarification, 1 refusal; the re-used result keeps its original timestamp); refusal and
  clarification execute nothing; policy violations are neither repaired nor executed; one
  repair after a grouping error succeeds; a repaired query that turns malicious is rejected
  by revalidation; repair is bounded to one; the injected fault is labelled and repaired;
  fault injection can be disabled; a 1-row query over a 1.6-billion-pair cross join is
  cancelled by the statement timeout (SQLSTATE 57014) even though a row limit would not
  have helped; 200-row truncation is reported; an empty result renders as such; filter
  values are bound, not interpolated; malformed and internally inconsistent model outputs run
  nothing; provider errors are reported as retryable; non-numeric or unknown chart fields
  fall back to a table with a warning; HTML payloads come back as plain data; cards layout.
- **Sessions:** another conversation's result id is not reachable; reset deletes turns and
  results; a 1-second TTL expires the conversation; the planner sees only the last 6 turns;
  two overlapping requests in one conversation are serialised and the follow-up sees the
  first result; a held lock produces "busy".
- **HTTP:** health, lifecycle (create, ask, re-read, delete, 404 after delete), unknown ids,
  request validation, loud failure for unknown questions in replay mode, and no credentials in
  any response body.

## Browser walkthrough (`frontend/e2e/demo-flow.cjs`)

Chromium against the real API and Vite dev server. Checks: progress state and locked input
while a turn runs; Q1 table with 9 rows and a query timestamp; Q2 nine bars and "no new query
was run"; Q3 three pie slices with the denominator note; Q4 chart labels identical to table
values; Q5 metric card; Q6 five rows with SQL visible in details; Q7 line with 6 points; Q8
clarification options; Q9 refusal with no SQL section; injected fault labelled and repaired
once; reload restores the conversation; an HTML question renders as text (no element
injected, no script run); New conversation clears the thread; no console errors. Screenshots:
[`docs/screenshots/`](screenshots/).

Also checked manually in the same session with Playwright scripts: phone width (390 px) in
dark mode with no horizontal overflow; API down shows "That question did not go through" with
Try again, which succeeds once the API is back; an expired conversation starts a new one with
a visible notice; an empty result shows "returned no rows".

## Latency (measured, replay mode only)

From `docs/evaluation/eval-replay-*.md`: end-to-end API time per answered turn was 1 to 11
ms (database queries 3 to 11 ms on 40k salary rows; re-used results about 1 ms). This
excludes any model call, so it says nothing about live latency. Live planner latency
will dominate and is recorded per turn in `timing.planner_ms` and in the live evaluation
report once a key is configured.

## Not verified / open

- Any live Anthropic request, model accuracy on unseen questions, live latency.
- Prompt-cache hit behaviour (`usage.cache_read_input_tokens`) on the real API.
- Docker Compose startup (verified with native services of the same major versions).
- The original Notion design and dataset (see [design-coverage.md](design-coverage.md)).
