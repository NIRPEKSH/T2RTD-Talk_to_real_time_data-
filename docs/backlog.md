# Authentication and production-hardening backlog

Authentication is deliberately deferred. Deferring sign-in did **not** relax SQL execution
controls, credential handling or safe rendering. Everything below is TODO.

## Identity and access (TODO)

- [ ] External identity: OIDC/SAML sign-in via the organisation's IdP; no local passwords.
- [ ] Replace the fixed `local-demo-user` actor with the authenticated subject on every request.
- [ ] Conversation ownership: store owner subject on create; enforce it on every read, turn,
      reset and result reference (today the actor check exists but the actor is fixed).
- [ ] Role-based access: which roles may use T2RTD at all, and which approved relations or
      columns each role may see (e.g. salary columns only for HR roles).
- [ ] Row-level permissions: PostgreSQL RLS policies or per-role views keyed on the end user
      (e.g. managers see their own department), with the end-user identity passed to the
      database via a per-transaction setting checked by RLS, never by prompt text.
- [ ] Per-role semantic context, so the planner never sees relations the user cannot query.
- [ ] Session security: signed, expiring session cookies or tokens; CSRF protection; strict
      CORS for the real origin.

## Audit and compliance (TODO)

- [ ] Durable, append-only audit log per turn: user, question, plan kind, validated SQL,
      params, policy verdict, rows returned, timing, model id and request ids. Today this is a
      single log line plus Redis state that expires after 2 h.
- [ ] PII handling policy for questions and results sent to the model provider (data
      processing agreement, retention, redaction of preview rows sent as context).
- [ ] Retention and deletion controls for conversations and results.

## Production hardening (TODO)

- [ ] Do not deploy publicly until identity and ownership exist. Today: bind to localhost.
- [ ] Secrets from a secret manager instead of `.env`; rotate the reader password.
- [ ] Separate read replica for analytical queries; connection limits per user.
- [ ] Rate limiting and cost limits per user for model calls.
- [ ] Query cost guard: `EXPLAIN` cost/row estimates before execution in addition to the
      timeout.
- [ ] Redis persistence/HA, or a database-backed conversation store.
- [ ] Observability: structured logs, traces across planner/validator/executor, metrics for
      policy rejections, repairs, timeouts, latency percentiles.
- [ ] Live evaluation in CI on a schedule, with regression thresholds on the deterministic
      reference comparisons; capture live plans as reviewed regression fixtures.
- [ ] Production build of the frontend behind the same origin as the API (today Vite dev/preview
      proxies `/api`).
- [ ] Context refresh workflow with human review and versioned rollout of business definitions.
- [ ] Multi-provider or failover only if a concrete need appears (one provider today).
