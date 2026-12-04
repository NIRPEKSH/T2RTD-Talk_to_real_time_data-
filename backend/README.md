# T2RTD backend

FastAPI service, planner, SQL policy, restricted executor and session store.
See the [root README](../README.md) for setup and [docs/architecture.md](../docs/architecture.md)
for the design. Common commands (from this directory):

```bash
uv run t2rtd setup-db          # privileged: schema, seed, reader role, expected answers
uv run t2rtd refresh-context   # versioned semantic context from live metadata + reviewed YAML
uv run uvicorn t2rtd.api:app --port 8000
uv run pytest -q
uv run python -m t2rtd.evaluate
```
