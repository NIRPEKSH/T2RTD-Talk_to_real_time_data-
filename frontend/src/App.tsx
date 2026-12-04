import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, type Health, type Meta, type TurnResponse } from './api'
import { AssistantTurn } from './components/Turn'
import { humanize } from './format'

const CONV_KEY = 't2rtd.conversation'
const PENDING_KEY = 't2rtd.pending'

const store = {
  get: (k: string) => { try { return localStorage.getItem(k) } catch { return null } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* storage unavailable */ } },
  del: (k: string) => { try { localStorage.removeItem(k) } catch { /* storage unavailable */ } },
}

interface Pending { question: string; startedAt: number }
interface TransientError { question: string; message: string }

export default function App() {
  const [health, setHealth] = useState<Health | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)
  const [meta, setMeta] = useState<Meta | null>(null)
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [turns, setTurns] = useState<TurnResponse[]>([])
  const [pending, setPending] = useState<Pending | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [transient, setTransient] = useState<TransientError | null>(null)
  const [notice, setNotice] = useState<{ text: string; resend?: string } | null>(null)
  const [input, setInput] = useState('')
  const [injectFault, setInjectFault] = useState(false)
  const [loading, setLoading] = useState(true)
  const bottomRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  const refreshHealth = useCallback(async () => {
    try {
      setHealth(await api.health())
      setHealthError(null)
    } catch (e) {
      setHealthError(e instanceof ApiError ? e.message : 'API unavailable')
    }
  }, [])

  // Initial load + refresh recovery
  useEffect(() => {
    (async () => {
      await refreshHealth()
      api.meta().then(setMeta).catch(() => undefined)
      const saved = store.get(CONV_KEY)
      const interrupted = store.get(PENDING_KEY)
      store.del(PENDING_KEY)
      if (saved) {
        try {
          const state = await api.getConversation(saved)
          setConversationId(saved)
          setTurns(state.turns)
          const lastQ = state.turns.at(-1)?.question
          if (interrupted && interrupted !== lastQ) {
            setNotice({ text: 'A question was interrupted by a page reload before it finished.', resend: interrupted })
          }
        } catch (e) {
          store.del(CONV_KEY)
          if (e instanceof ApiError && e.status === 404) {
            setNotice({ text: 'Your previous conversation expired (conversations last 2 hours). A new one starts with your next question.' })
          }
        }
      }
      setLoading(false)
    })()
  }, [refreshHealth])

  useEffect(() => {
    if (!pending) return
    const id = window.setInterval(() => setElapsed(Date.now() - pending.startedAt), 200)
    return () => window.clearInterval(id)
  }, [pending])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [turns.length, pending, transient])

  const ensureConversation = async (): Promise<string> => {
    if (conversationId) return conversationId
    const c = await api.createConversation()
    setConversationId(c.conversation_id)
    store.set(CONV_KEY, c.conversation_id)
    return c.conversation_id
  }

  const ask = async (question: string) => {
    const q = question.trim()
    if (!q || pending) return
    setTransient(null)
    setNotice(null)
    setInput('')
    setPending({ question: q, startedAt: Date.now() })
    setElapsed(0)
    store.set(PENDING_KEY, q)
    const fault = injectFault
    setInjectFault(false)
    try {
      let cid = await ensureConversation()
      let resp: TurnResponse
      try {
        resp = await api.ask(cid, q, fault)
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          // Conversation expired between turns: start a fresh one and say so.
          store.del(CONV_KEY)
          const c = await api.createConversation()
          cid = c.conversation_id
          setConversationId(cid)
          store.set(CONV_KEY, cid)
          setTurns([])
          setNotice({ text: 'The previous conversation had expired, so this question started a new one. Earlier context was not used.' })
          resp = await api.ask(cid, q, fault)
        } else {
          throw e
        }
      }
      setTurns((t) => [...t, resp])
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : 'Something went wrong sending your question.'
      setTransient({ question: q, message: msg })
      refreshHealth()
    } finally {
      store.del(PENDING_KEY)
      setPending(null)
      inputRef.current?.focus()
    }
  }

  const newConversation = async () => {
    if (pending) return
    if (conversationId) {
      try { await api.deleteConversation(conversationId) } catch { /* already gone */ }
    }
    store.del(CONV_KEY)
    setConversationId(null)
    setTurns([])
    setTransient(null)
    setNotice(null)
    inputRef.current?.focus()
  }

  const busy = pending !== null
  const replay = health?.planner.mode === 'replay'
  const plannerMissing = health && !health.planner.configured

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">T2</span>
          <div>
            <h1>T2RTD</h1>
            <p className="tagline">Talk to Real-Time Data · synthetic HR demo database</p>
          </div>
        </div>
        <div className="topbar-right">
          {health && (
            <span className={`pill ${replay ? 'pill-replay' : plannerMissing ? 'pill-error' : 'pill-ok'}`} title={health.planner.label}>
              {replay ? 'Replay fixtures (not a live model)' : plannerMissing ? 'Model not configured' : `Live model · ${health.planner.model}`}
            </span>
          )}
          <span className={`pill ${health?.status === 'ok' ? 'pill-ok' : 'pill-error'}`}>
            {healthError ? 'API offline' : health ? (health.status === 'ok' ? 'Database connected' : 'Degraded') : 'Connecting…'}
          </span>
          <button className="btn-secondary" onClick={newConversation} disabled={busy}>New conversation</button>
        </div>
      </header>

      <div className="layout">
        <aside className="sidebar" aria-label="Demo questions and data">
          <section>
            <h2>Demo questions</h2>
            <ol className="suggestions">
              {(meta?.suggested_questions ?? []).map((q) => (
                <li key={q}><button disabled={busy} onClick={() => ask(q)} title={q}><span className="q-text">{q}</span></button></li>
              ))}
            </ol>
          </section>
          {health?.fault_injection_enabled && (
            <section className="fault">
              <label>
                <input type="checkbox" checked={injectFault} onChange={(e) => setInjectFault(e.target.checked)} disabled={busy} />
                <span>Inject a fault into the next query (demo of the one-shot repair path)</span>
              </label>
            </section>
          )}
          {meta && (
            <section>
              <details>
                <summary><h2 className="inline">Business definitions</h2></summary>
                <dl className="defs">
                  {Object.entries(meta.definitions).map(([k, v]) => (
                    <div key={k}><dt>{humanize(k)}</dt><dd>{v}</dd></div>
                  ))}
                </dl>
              </details>
              <details>
                <summary><h2 className="inline">Tables and views</h2></summary>
                <dl className="defs">
                  {Object.entries(meta.relations).map(([k, v]) => (
                    <div key={k}><dt><code>{k}</code></dt><dd>{v.description}</dd></div>
                  ))}
                </dl>
              </details>
              <p className="muted small">
                Read-only · max {meta.limits.max_rows} rows · {meta.limits.statement_timeout_ms / 1000}s query limit ·
                last {meta.limits.history_turns} turns as context · sessions expire after {meta.limits.session_ttl_s / 3600}h
              </p>
            </section>
          )}
        </aside>

        <main className="chat" aria-live="polite">
          {replay && (
            <div className="banner banner-replay" role="note">
              <strong>Replay mode.</strong> Answers come from hand-authored planner fixtures for the demo questions, not from a live model.
              SQL validation, execution and results are real. Other questions will fail until a model key is configured.
            </div>
          )}
          {plannerMissing && (
            <div className="banner banner-error" role="alert">
              The live model is not configured on the server (set <code>ANTHROPIC_API_KEY</code>), so questions cannot be planned.
            </div>
          )}
          {healthError && (
            <div className="banner banner-error" role="alert">
              {healthError} <button className="btn-link" onClick={refreshHealth}>Check again</button>
            </div>
          )}
          {notice && (
            <div className="banner" role="status">
              {notice.text}
              {notice.resend && <button className="btn-link" onClick={() => ask(notice.resend!)} disabled={busy}>Ask it again</button>}
            </div>
          )}

          {!loading && turns.length === 0 && !pending && (
            <div className="empty-state">
              <h2>Ask a question about the HR data</h2>
              <p>Each answer shows the SQL that ran, when it ran, and the actual rows. Start with a demo question on the left, or type your own.</p>
            </div>
          )}

          {turns.map((t) => (
            <div key={t.turn_id} className="exchange">
              <div className="user-msg"><p>{t.question}</p></div>
              <AssistantTurn turn={t} busy={busy} onAsk={ask} onRetry={ask} />
            </div>
          ))}

          {pending && (
            <div className="exchange">
              <div className="user-msg"><p>{pending.question}</p></div>
              <div className="turn turn-pending" role="status" aria-live="polite">
                <span className="spinner" aria-hidden="true" />
                <div>
                  <p className="headline">Working on it… {(elapsed / 1000).toFixed(1)} s</p>
                  <p className="muted small">Planning the query{replay ? ' (replay fixture)' : ' with the model'}, then validating it against the SQL policy and running it read-only.</p>
                </div>
              </div>
            </div>
          )}

          {transient && (
            <div className="exchange">
              <div className="user-msg"><p>{transient.question}</p></div>
              <div className="turn turn-error" role="alert">
                <p className="headline">That question did not go through.</p>
                <p>{transient.message}</p>
                <button className="btn-secondary" onClick={() => ask(transient.question)} disabled={busy}>Try again</button>
              </div>
            </div>
          )}
          <div ref={bottomRef} />
        </main>
      </div>

      <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(input) }}>
        <label htmlFor="q" className="sr-only">Your question</label>
        <textarea
          id="q" ref={inputRef} value={input} rows={2} maxLength={2000}
          placeholder={busy ? 'Waiting for the current answer…' : 'Ask about headcount, salaries, hires, titles, managers…'}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(input) } }}
          disabled={busy}
        />
        <button type="submit" className="btn-primary" disabled={busy || !input.trim()}>{busy ? 'Running…' : 'Ask'}</button>
      </form>
    </div>
  )
}
