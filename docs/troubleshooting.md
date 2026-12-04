# Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| UI banner "API offline" / "The T2RTD API is not reachable (HTTP 502)" | backend not running on :8000 | `make api`; check `T2RTD_API_URL` if you changed the port |
| Badge "Model not configured", turns fail with `planner_not_configured` | `T2RTD_PLANNER=anthropic` but no `ANTHROPIC_API_KEY` in `.env` | add the key and restart the API, or set `T2RTD_PLANNER=replay` |
| `planner_no_fixture` | replay mode only knows the demo questions (exact wording; case, extra spaces and trailing punctuation are ignored) | use the sidebar questions or configure a key |
| `planner_provider_error` ("rejected the API key", "rate limiting", "timed out") | provider side | check the key, wait, retry; timeout is `T2RTD_PLANNER_TIMEOUT_S` (90 s) |
| `planner_malformed_output` | model output failed the strict schema | retry; if persistent, check the model id and the `anthropic` SDK version |
| `FileNotFoundError: Semantic context ... not found` at API start | context never generated | `make context` (needs the DB set up) |
| `/api/health` shows `context_drift.stale: true` | schema changed since the context was built | review `context/business_context.yaml`, then `make context`, restart the API |
| `make db-setup` fails with permission errors | admin user cannot create roles | use a superuser/CREATEROLE account in `T2RTD_ADMIN_DATABASE_URL` (the compose file's `t2rtd_admin` is a superuser) |
| `password authentication failed for user "t2rtd_reader"` | reader password in `.env` changed after setup | rerun `make db-setup` (it resets the role password) |
| Port 55432 / 56379 already in use | another local service | change the published ports in `docker-compose.yml` and the matching `.env` values |
| Tests fail with connection errors | DB not seeded or Redis down | `make infra-up db-setup`; tests use Redis DB 15 and never touch demo sessions |
| `409 conversation_busy` | a previous turn in the same conversation is still running | wait for it; turns in one conversation are serialised on purpose |
| "Your previous conversation expired" | Redis TTL (2 h of inactivity) or Redis restarted (no persistence) | expected; a new conversation starts automatically |
| `query_timeout` | query ran over 8 s | rephrase more narrowly; the limit is `T2RTD_STATEMENT_TIMEOUT_MS` and is also set on the role at setup |
| A chart shows as a table with a warning | the requested chart did not fit the data (non-numeric values, >8 pie slices, negative values, unknown field) | expected fallback; the warning says why |
| `make e2e` cannot find Playwright | not installed | `cd frontend && npm i -D playwright && npx playwright install chromium` |
