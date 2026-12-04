// Typed client for the T2RTD API. Types mirror backend/src/t2rtd/schemas.py (see docs/api.md).

export type Status = 'answered' | 'clarification' | 'refused' | 'error'
export type ChartType = 'table' | 'bar' | 'line' | 'pie' | 'metric' | 'cards'
export type ValueFormat = 'integer' | 'decimal' | 'currency_usd' | 'percent' | 'text' | 'date'
export type Cell = string | number | boolean | null

export interface Column { name: string; type: string }

export interface PresentationSpec {
  type: ChartType
  title: string
  x_field: string | null
  y_fields: string[]
  y_label: string | null
  value_format: ValueFormat
  top_n: number | null
  pie_denominator: 'shown_rows' | 'all_rows' | null
  card_fields: string[]
}

export interface ResultPayload {
  result_id: string
  columns: Column[]
  rows: Cell[][]
  row_count: number
  truncated: boolean
  truncation_reason: string | null
  source: 'database' | 'previous_result'
  executed_at: string
  reused_from_turn_id: string | null
  rows_before_top_n: number | null
}

export interface SqlAttempt {
  attempt: number
  sql: string
  outcome: 'executed' | 'policy_rejected' | 'execution_error' | 'not_run'
  detail: string | null
  sqlstate: string | null
  fault_injected: boolean
}

export interface SqlInfo {
  text: string
  pretty: string
  params: { position: number; name: string; type: string; value: string; redacted: boolean }[]
  relations: string[]
  from_previous_turn: boolean
  repaired: boolean
  attempts: SqlAttempt[]
}

export interface TurnResponse {
  status: Status
  request_id: string
  conversation_id: string
  turn_id: string
  question: string
  created_at: string
  message: string
  answer_summary: string | null
  semantic: { metric: string; filters: { field: string; op: string; value: string }[]; grouping: string[]; time_range: string | null } | null
  result: ResultPayload | null
  presentation: PresentationSpec | null
  presentation_extras: { pie_total: number | null; pie_note: string | null } | null
  presentation_warnings: string[]
  sql: SqlInfo | null
  clarification: { question: string; options: string[] } | null
  refusal: { reason: string; category: string | null } | null
  error: { code: string; message: string; retryable: boolean } | null
  timing: { total_ms: number; planner_ms: number; validation_ms: number; execution_ms: number; repair_planner_ms: number }
  planner: { mode: 'anthropic' | 'replay'; label: string; model: string | null; context_version: string; usage: Record<string, number | null> }
  fault_injection: string | null
}

export interface Health {
  status: 'ok' | 'degraded'
  database: boolean
  redis: boolean
  planner: { mode: 'anthropic' | 'replay'; label: string; model: string | null; configured: boolean }
  context_version: string
  context_drift: { checked: boolean; stale?: boolean }
  actor: string
  fault_injection_enabled: boolean
}

export interface Meta {
  context_version: string
  relations: Record<string, { description: string; columns: string[] }>
  definitions: Record<string, string>
  suggested_questions: string[]
  limits: { max_rows: number; statement_timeout_ms: number; history_turns: number; session_ttl_s: number }
}

export class ApiError extends Error {
  status: number
  code: string
  retryable: boolean
  constructor(status: number, code: string, message: string, retryable: boolean) {
    super(message)
    this.status = status
    this.code = code
    this.retryable = retryable
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, { ...init, headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) } })
  } catch {
    throw new ApiError(0, 'network', 'Cannot reach the T2RTD API. Is the backend running?', true)
  }
  if (res.status === 204) return undefined as T
  let body: unknown = null
  try {
    body = await res.json()
  } catch {
    /* non-JSON error page */
  }
  if (!res.ok) {
    const err = (body as { error?: { code: string; message: string; retryable: boolean } } | null)?.error
    if (err) throw new ApiError(res.status, err.code, err.message, err.retryable)
    if (res.status === 422) throw new ApiError(422, 'invalid_request', 'The question was empty or too long (2,000 characters max).', false)
    if ([502, 503, 504].includes(res.status)) {
      throw new ApiError(res.status, 'api_unreachable', `The T2RTD API is not reachable (HTTP ${res.status}). Check that the backend is running, then try again.`, true)
    }
    throw new ApiError(res.status, 'http_error', `The API returned HTTP ${res.status}.`, res.status >= 500)
  }
  return body as T
}

export const api = {
  health: () => request<Health>('/api/health'),
  meta: () => request<Meta>('/api/meta'),
  createConversation: () => request<{ conversation_id: string; created_at: string; expires_in_s: number }>('/api/conversations', { method: 'POST' }),
  getConversation: (id: string) => request<{ conversation_id: string; created_at: string; turns: TurnResponse[] }>(`/api/conversations/${encodeURIComponent(id)}`),
  deleteConversation: (id: string) => request<void>(`/api/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  ask: (id: string, question: string, injectFault: boolean, signal?: AbortSignal) =>
    request<TurnResponse>(`/api/conversations/${encodeURIComponent(id)}/turns`, {
      method: 'POST',
      body: JSON.stringify(injectFault ? { question, inject_fault: 'undefined_column' } : { question }),
      signal,
    }),
}
