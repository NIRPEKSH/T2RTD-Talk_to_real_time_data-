import type { Cell, Column, ValueFormat } from './api'

const int = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const dec = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 2 })
const usd0 = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const usdCompact = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

export function isNumber(v: Cell): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

/** Format a value for display. Never changes the underlying number. */
export function formatValue(v: Cell, format: ValueFormat | 'auto' = 'auto', colName = ''): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (isNumber(v)) {
    const looksId = /(^|_)(id|no|year)$/.test(colName) || /emp_no|employee_id|hire_year/.test(colName)
    if (looksId && Number.isInteger(v)) return String(v)
    if (format === 'currency_usd' || /salary|pay|wage/.test(colName)) return Number.isInteger(v) ? usd0.format(v) : usd.format(v)
    if (format === 'percent') return `${dec.format(v)}%`
    if (Number.isInteger(v)) return int.format(v)
    return dec.format(v)
  }
  return String(v)
}

export function formatAxis(v: number, format: ValueFormat): string {
  if (format === 'currency_usd') return Math.abs(v) >= 10000 ? usdCompact.format(v) : usd0.format(v)
  if (Math.abs(v) >= 10000) return compact.format(v)
  return int.format(v)
}

export function isNumericColumn(col: Column, rows: Cell[][], idx: number): boolean {
  if (col.type === 'integer' || col.type === 'number') return true
  const vals = rows.map((r) => r[idx]).filter((v) => v !== null)
  return vals.length > 0 && vals.every(isNumber)
}

export function humanize(name: string): string {
  const s = name.replace(/_/g, ' ').trim()
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium' })
}

export function ms(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)} s`
  return `${Math.round(n)} ms`
}

export function truncateLabel(s: string, max = 18): string {
  return s.length > max ? s.slice(0, max - 1) + '…' : s
}
