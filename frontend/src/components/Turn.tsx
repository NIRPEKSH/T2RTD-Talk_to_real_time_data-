import type { TurnResponse } from '../api'
import { formatTime, ms } from '../format'
import { ResultView } from './ResultView'

const STATUS_LABEL: Record<TurnResponse['status'], string> = {
  answered: 'Answer',
  clarification: 'Needs clarification',
  refused: 'Refused',
  error: 'Could not answer',
}

function SqlDetails({ turn }: { turn: TurnResponse }) {
  const sql = turn.sql!
  return (
    <details className="sql-details">
      <summary>
        SQL and request details
        {sql.repaired && <span className="pill pill-warn">repaired once</span>}
        {sql.from_previous_turn && <span className="pill">from earlier turn</span>}
      </summary>
      <div className="sql-body">
        <pre className="sql" aria-label="Executed SQL"><code>{sql.pretty}</code></pre>
        {sql.params.length > 0 && (
          <table className="kv">
            <caption>Bound parameters</caption>
            <thead><tr><th>#</th><th>Name</th><th>Type</th><th>Value</th></tr></thead>
            <tbody>
              {sql.params.map((p) => (
                <tr key={p.position}><td>${p.position}</td><td>{p.name}</td><td>{p.type}</td><td>{p.value}{p.redacted && ' (redacted)'}</td></tr>
              ))}
            </tbody>
          </table>
        )}
        {sql.attempts.length > 0 && (
          <ol className="attempts" aria-label="Attempts">
            {sql.attempts.map((a) => (
              <li key={a.attempt} className={`attempt attempt-${a.outcome}`}>
                <strong>Attempt {a.attempt}:</strong> {a.outcome.replace('_', ' ')}
                {a.sqlstate && <> · SQLSTATE {a.sqlstate}</>}
                {a.fault_injected && <span className="pill pill-warn">injected fault (demo)</span>}
                {a.detail && <div className="attempt-detail">{a.detail}</div>}
                {a.outcome !== 'executed' && a.outcome !== 'not_run' && (
                  <details><summary>SQL of this attempt</summary><pre className="sql"><code>{a.sql}</code></pre></details>
                )}
              </li>
            ))}
          </ol>
        )}
        <dl className="meta-grid">
          {turn.semantic && <><dt>Metric</dt><dd>{turn.semantic.metric}</dd></>}
          {turn.semantic && turn.semantic.grouping.length > 0 && <><dt>Grouping</dt><dd>{turn.semantic.grouping.join(', ')}</dd></>}
          {turn.semantic && turn.semantic.filters.length > 0 && <><dt>Filters</dt><dd>{turn.semantic.filters.map((f) => `${f.field} ${f.op} ${f.value}`).join('; ')}</dd></>}
          <dt>Relations</dt><dd>{sql.relations.join(', ') || '—'}</dd>
          <dt>Timing</dt>
          <dd>
            total {ms(turn.timing.total_ms)} · planner {ms(turn.timing.planner_ms)} · validation {ms(turn.timing.validation_ms)} · database {ms(turn.timing.execution_ms)}
            {turn.timing.repair_planner_ms > 0 && <> · repair planner {ms(turn.timing.repair_planner_ms)}</>}
          </dd>
          <dt>Planner</dt><dd>{turn.planner.label}{turn.planner.model ? ` · ${turn.planner.model}` : ''}</dd>
          <dt>Request ID</dt><dd><code>{turn.request_id}</code></dd>
          <dt>Context</dt><dd><code>{turn.planner.context_version}</code></dd>
        </dl>
      </div>
    </details>
  )
}

export function AssistantTurn({ turn, onAsk, onRetry, busy }: {
  turn: TurnResponse; onAsk: (q: string) => void; onRetry: (q: string) => void; busy: boolean
}) {
  const r = turn.result
  return (
    <article className={`turn turn-${turn.status}`} aria-label={STATUS_LABEL[turn.status]}>
      <header className="turn-head">
        <span className={`status-dot status-${turn.status}`} aria-hidden="true" />
        <span className="turn-status">{STATUS_LABEL[turn.status]}</span>
        {turn.planner.mode === 'replay' && <span className="pill pill-replay" title="Hand-authored fixture, not a live model response">Replay fixture</span>}
        {turn.fault_injection && <span className="pill pill-warn" title={turn.fault_injection}>Injected fault (demo)</span>}
      </header>

      {turn.status === 'answered' && (
        <>
          {turn.answer_summary && <p className="headline">{turn.answer_summary}</p>}
          <p className="explanation">{turn.message}</p>
        </>
      )}
      {turn.status === 'clarification' && turn.clarification && (
        <>
          <p className="headline">{turn.clarification.question}</p>
          <div className="options">
            {turn.clarification.options.map((o) => (
              <button key={o} className="option" disabled={busy} onClick={() => onAsk(o)}>{o}</button>
            ))}
          </div>
          <p className="muted small">No query was run.</p>
        </>
      )}
      {turn.status === 'refused' && turn.refusal && (
        <>
          <p className="headline">{turn.refusal.reason}</p>
          <p className="muted small">No SQL was generated or executed.</p>
        </>
      )}
      {turn.status === 'error' && turn.error && (
        <div className="error-box" role="alert">
          <p>{turn.error.message}</p>
          {turn.error.retryable && (
            <button className="btn-secondary" disabled={busy} onClick={() => onRetry(turn.question)}>Try again</button>
          )}
        </div>
      )}

      {turn.presentation_warnings.map((w) => <p key={w} className="warning" role="note">{w}</p>)}

      {r && turn.presentation && (
        <>
          <ResultView key={turn.turn_id} result={r} spec={turn.presentation} pieNote={turn.presentation_extras?.pie_note} />
          <p className="result-meta">
            {r.source === 'previous_result' ? (
              <>Re-used result of an earlier turn · originally queried {formatTime(r.executed_at)} · no new query was run</>
            ) : (
              <>Queried {formatTime(r.executed_at)}</>
            )}
            {' · '}{r.row_count} row{r.row_count === 1 ? '' : 's'}
            {r.rows_before_top_n != null && <> (first {r.row_count} of {r.rows_before_top_n})</>}
            {r.truncated && <span className="pill pill-warn">truncated at {r.row_count} rows</span>}
            {' · '}{ms(turn.timing.total_ms)}
          </p>
        </>
      )}

      {turn.sql && <SqlDetails turn={turn} />}
      {!turn.sql && (
        <p className="request-id">Request <code>{turn.request_id}</code> · {ms(turn.timing.total_ms)}</p>
      )}
    </article>
  )
}
