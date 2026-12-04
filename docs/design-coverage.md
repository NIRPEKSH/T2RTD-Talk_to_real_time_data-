# Design coverage, assumptions and limitations

## Sources

| Source | Status |
|---|---|
| Original design (Notion `20147a9286f3809298a3cd235b3a6acc`) | **Not read.** The available Notion connector is bound to a different workspace (page not found), and the browser on the linked computer was not signed in to the personal workspace. |
| v2 demo walkthrough (Notion `40147a9286f381f3ac25c5164de5d120`) | **Not read**, same reason. |
| Evaluation design (Notion `20e47a9286f3808c9602ff620d095404`) | **Not read**, same reason. |
| n8n / Flowise POC source | Not available; not assumed recoverable. |
| Written project brief (the build request) | Used as the full specification. |

Everything that depends on those pages came from the brief instead: v2 behaviour (six turns,
two-hour expiry, reset, follow-ups), the nine demo questions, the `9999-01-01` convention and
the six-table employees-style domain. **Anything in the Notion pages that the brief did not
restate is not covered**, for example exact prompt wording, the original UI layout, specific
evaluation scenarios beyond the nine questions, or historical counts. Reconciliation is a
follow-up once the pages can be read.

## Assumptions made

- Dataset: a deterministic synthetic equivalent of the employees schema shape (see
  [business-definitions.md](business-definitions.md)); the original data and counts are not
  reproduced.
- The demo date range 1985 to 1990 is unchanged.
- "Current employee" = a current department assignment (`dept_emp.to_date = 9999-01-01`);
  in this data the set equals employees with a current salary (tested).
- Model provider: Anthropic, model `claude-opus-5-5`, adaptive thinking at effort `medium`,
  server-side refusal fallback enabled. One provider only.
- Pie charts are limited to 8 slices to match the validated 8-colour palette; more categories
  fall back to a table with a warning.
- Custom model-generated HTML fragments are not supported at all; "structured HTML cards" are
  the fixed `metric` and `cards` components.

## Completed functionality

Natural-language queries, follow-ups with structured session context, clarification,
refusal, AST validation and restricted execution, one bounded repair with revalidation,
actual database results, tables, bar/line/pie charts, metric and card layouts, executed SQL
with bound parameters, query time and request details, loading/failure/recovery states,
reset, expiry, overlapping-turn serialisation, labelled replay fixtures, labelled
injected-fault repair demo, deterministic evaluation harness, automated tests, browser
walkthrough, documentation.

## Limitations and unverified integrations

- **Live model: not validated.** No API key was available. Replay fixtures exist only for the
  demo questions. Report live validation as incomplete until `make eval` has run with a key.
- Docker Compose file not exercised (no Docker daemon in the build environment).
- No authentication, no RLS, no durable audit log (see [backlog.md](backlog.md)).
- Redis state is ephemeral by design (no persistence configured).
- Result rows are capped at 200 per answer; very wide or long text is cut for display.
- Not production-ready, not universally accurate, and not validated against the original
  dataset.
