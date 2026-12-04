import { useEffect, useMemo, useState } from 'react'
import {
  Bar, BarChart, CartesianGrid, Cell as PieCell, LabelList, Line, LineChart, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import type { Cell, PresentationSpec, ResultPayload, ValueFormat } from '../api'
import { formatAxis, formatValue, humanize, isNumericColumn, truncateLabel } from '../format'

// Reads the chart tokens from CSS so light/dark values live in one place (index.css).
function useChartTokens() {
  const read = () => {
    const cs = getComputedStyle(document.documentElement)
    const v = (n: string) => cs.getPropertyValue(n).trim()
    return {
      series: [1, 2, 3, 4, 5, 6, 7, 8].map((i) => v(`--series-${i}`)),
      grid: v('--grid'),
      axis: v('--text-secondary'),
      text: v('--text-primary'),
      surface: v('--surface-1'),
    }
  }
  const [t, setT] = useState(read)
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const on = () => setT(read())
    mq.addEventListener('change', on)
    const obs = new MutationObserver(on)
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => { mq.removeEventListener('change', on); obs.disconnect() }
  }, [])
  return t
}

type Row = Record<string, Cell>

function toObjects(result: ResultPayload): Row[] {
  return result.rows.map((r) => Object.fromEntries(result.columns.map((c, i) => [c.name, r[i]])))
}

export function DataTable({ result, spec }: { result: ResultPayload; spec: PresentationSpec | null }) {
  const numeric = result.columns.map((c, i) => isNumericColumn(c, result.rows, i))
  const fmt = (v: Cell, name: string) =>
    formatValue(v, spec && spec.y_fields.includes(name) ? spec.value_format : 'auto', name)
  if (result.rows.length === 0) {
    return <div className="empty">The query ran successfully and returned no rows.</div>
  }
  return (
    <div className="table-wrap" role="region" aria-label="Result table" tabIndex={0}>
      <table className="data-table">
        <thead>
          <tr>
            <th className="rownum" scope="col">#</th>
            {result.columns.map((c, i) => (
              <th key={c.name} scope="col" className={numeric[i] ? 'num' : ''} title={`${c.name} (${c.type})`}>
                {humanize(c.name)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, ri) => (
            <tr key={ri}>
              <td className="rownum">{ri + 1}</td>
              {row.map((v, ci) => (
                <td key={ci} className={numeric[ci] ? 'num' : ''} title={typeof v === 'string' && v.length > 40 ? v : undefined}>
                  {fmt(v, result.columns[ci].name)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ChartTooltip({ active, payload, label, format, xField, yLabel }: {
  active?: boolean; payload?: { value: number; name: string; payload: Row }[]; label?: string | number
  format: ValueFormat; xField: string; yLabel: string
}) {
  if (!active || !payload?.length) return null
  const p = payload[0]
  return (
    <div className="chart-tip">
      <div className="chart-tip-label">{String(label ?? p.payload[xField])}</div>
      <div className="chart-tip-value">
        <span>{yLabel}</span> <strong>{formatValue(p.value, format, p.name)}</strong>
      </div>
    </div>
  )
}

export function ChartView({ result, spec, pieNote }: { result: ResultPayload; spec: PresentationSpec; pieNote?: string | null }) {
  const t = useChartTokens()
  const data = useMemo(() => toObjects(result), [result])
  const x = spec.x_field as string
  const y = spec.y_fields[0]
  const yLabel = spec.y_label || humanize(y)
  const maxLabel = Math.max(...data.map((d) => String(d[x] ?? '').length))
  const tip = <ChartTooltip format={spec.value_format} xField={x} yLabel={yLabel} />

  if (spec.type === 'bar') {
    const horizontal = data.length > 6 || maxLabel > 10
    const height = horizontal ? Math.max(220, data.length * 34 + 60) : 320
    const labelWidth = Math.min(170, Math.max(70, maxLabel * 7.2))
    return (
      <figure className="chart" aria-label={spec.title}>
        <figcaption>{spec.title}</figcaption>
        <ResponsiveContainer width="100%" height={height}>
          {horizontal ? (
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 64, bottom: 20, left: 8 }} barCategoryGap={6}>
              <CartesianGrid horizontal={false} stroke={t.grid} />
              <XAxis type="number" tickFormatter={(v) => formatAxis(v, spec.value_format)} stroke={t.axis} tick={{ fill: t.axis, fontSize: 12 }} tickLine={false}
                label={{ value: yLabel, position: 'insideBottom', offset: -12, fill: t.axis, fontSize: 12 }} />
              <YAxis type="category" dataKey={x} width={labelWidth} stroke={t.axis} tick={{ fill: t.text, fontSize: 12 }} tickLine={false}
                tickFormatter={(v) => truncateLabel(String(v), 22)} interval={0} />
              <Tooltip content={tip} cursor={{ fill: t.grid, opacity: 0.5 }} />
              <Bar dataKey={y} fill={t.series[0]} radius={[0, 4, 4, 0]} isAnimationActive={false} maxBarSize={26}>
                <LabelList dataKey={y} position="right" formatter={(v) => formatValue(v as number, spec.value_format, y)} style={{ fill: t.text, fontSize: 12 }} />
              </Bar>
            </BarChart>
          ) : (
            <BarChart data={data} margin={{ top: 20, right: 16, bottom: 8, left: 8 }}>
              <CartesianGrid vertical={false} stroke={t.grid} />
              <XAxis dataKey={x} stroke={t.axis} tick={{ fill: t.text, fontSize: 12 }} tickLine={false} interval={0} tickFormatter={(v) => truncateLabel(String(v), 14)} />
              <YAxis tickFormatter={(v) => formatAxis(v, spec.value_format)} stroke={t.axis} tick={{ fill: t.axis, fontSize: 12 }} tickLine={false} axisLine={false}
                label={{ value: yLabel, angle: -90, position: 'insideLeft', fill: t.axis, fontSize: 12, dy: 40 }} width={72} />
              <Tooltip content={tip} cursor={{ fill: t.grid, opacity: 0.5 }} />
              <Bar dataKey={y} fill={t.series[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} maxBarSize={56}>
                <LabelList dataKey={y} position="top" formatter={(v) => formatValue(v as number, spec.value_format, y)} style={{ fill: t.text, fontSize: 12 }} />
              </Bar>
            </BarChart>
          )}
        </ResponsiveContainer>
      </figure>
    )
  }

  if (spec.type === 'line') {
    return (
      <figure className="chart" aria-label={spec.title}>
        <figcaption>{spec.title}</figcaption>
        <ResponsiveContainer width="100%" height={300}>
          <LineChart data={data} margin={{ top: 20, right: 24, bottom: 20, left: 8 }}>
            <CartesianGrid vertical={false} stroke={t.grid} />
            <XAxis dataKey={x} stroke={t.axis} tick={{ fill: t.text, fontSize: 12 }} tickLine={false} padding={{ left: 28, right: 28 }}
              label={{ value: humanize(x), position: 'insideBottom', offset: -12, fill: t.axis, fontSize: 12 }} />
            <YAxis tickFormatter={(v) => formatAxis(v, spec.value_format)} stroke={t.axis} tick={{ fill: t.axis, fontSize: 12 }} tickLine={false} axisLine={false}
              label={{ value: yLabel, angle: -90, position: 'insideLeft', fill: t.axis, fontSize: 12, dy: 30 }} width={72} domain={[0, 'auto']} />
            <Tooltip content={tip} cursor={{ stroke: t.axis, strokeDasharray: '3 3' }} />
            <Line type="linear" dataKey={y} stroke={t.series[0]} strokeWidth={2} isAnimationActive={false}
              dot={{ r: 4, fill: t.series[0], stroke: t.surface, strokeWidth: 2 }} activeDot={{ r: 6, stroke: t.surface, strokeWidth: 2 }}>
              <LabelList dataKey={y} position="top" formatter={(v) => formatValue(v as number, spec.value_format, y)} style={{ fill: t.text, fontSize: 12 }} />
            </Line>
          </LineChart>
        </ResponsiveContainer>
      </figure>
    )
  }

  if (spec.type === 'pie') {
    const total = data.reduce((s, d) => s + (Number(d[y]) || 0), 0)
    return (
      <figure className="chart" aria-label={spec.title}>
        <figcaption>{spec.title}</figcaption>
        <div className="pie-layout">
          <ResponsiveContainer width="100%" height={280}>
            <PieChart>
              <Pie data={data} dataKey={y} nameKey={x} innerRadius="52%" outerRadius="86%" paddingAngle={1}
                stroke={t.surface} strokeWidth={2} isAnimationActive={false}>
                {data.map((_, i) => <PieCell key={i} fill={t.series[i % t.series.length]} />)}
              </Pie>
              <Tooltip content={({ active, payload }) => {
                if (!active || !payload?.length) return null
                const p = payload[0] as unknown as { value: number; payload: Row }
                return (
                  <div className="chart-tip">
                    <div className="chart-tip-label">{String(p.payload[x])}</div>
                    <div className="chart-tip-value"><strong>{formatValue(p.value, spec.value_format, y)}</strong> · {((p.value / total) * 100).toFixed(1)}%</div>
                  </div>
                )
              }} />
            </PieChart>
          </ResponsiveContainer>
          <ul className="legend" aria-label="Legend">
            {data.map((d, i) => (
              <li key={i}>
                <span className="swatch" style={{ background: t.series[i % t.series.length] }} aria-hidden="true" />
                <span className="legend-name" title={String(d[x])}>{truncateLabel(String(d[x]), 26)}</span>
                <span className="legend-val">{formatValue(d[y], spec.value_format, y)}</span>
                <span className="legend-pct">{((Number(d[y]) / total) * 100).toFixed(1)}%</span>
              </li>
            ))}
          </ul>
        </div>
        {pieNote && <p className="chart-note">{pieNote}</p>}
      </figure>
    )
  }
  return null
}

export function MetricView({ result, spec }: { result: ResultPayload; spec: PresentationSpec }) {
  const row = toObjects(result)[0]
  const y = spec.y_fields[0]
  return (
    <div className="metric">
      <div className="metric-title">{spec.title}</div>
      {spec.x_field && <div className="metric-label">{formatValue(row[spec.x_field], 'text', spec.x_field)}</div>}
      <div className="metric-value">{formatValue(row[y], spec.value_format, y)}</div>
      <div className="metric-sub">{spec.y_label || humanize(y)}</div>
    </div>
  )
}

export function CardsView({ result, spec }: { result: ResultPayload; spec: PresentationSpec }) {
  const rows = toObjects(result)
  return (
    <div className="cards" aria-label={spec.title}>
      {rows.map((r, i) => (
        <article className="card" key={i}>
          <h4>{formatValue(r[spec.x_field as string], 'text', spec.x_field as string)}</h4>
          <dl>
            {[...spec.card_fields, ...spec.y_fields].map((f) => (
              <div key={f}><dt>{humanize(f)}</dt><dd>{formatValue(r[f], spec.y_fields.includes(f) ? spec.value_format : 'auto', f)}</dd></div>
            ))}
          </dl>
        </article>
      ))}
    </div>
  )
}

export function ResultView({ result, spec, pieNote }: { result: ResultPayload; spec: PresentationSpec; pieNote?: string | null }) {
  const visual = spec.type !== 'table'
  const [tab, setTab] = useState<'visual' | 'table'>(visual ? 'visual' : 'table')
  const visualLabel = { bar: 'Bar chart', line: 'Line chart', pie: 'Pie chart', metric: 'Card', cards: 'Cards', table: 'Table' }[spec.type]
  return (
    <div className="result">
      {visual && (
        <div className="tabs" role="tablist" aria-label="Result view">
          <button role="tab" aria-selected={tab === 'visual'} className={tab === 'visual' ? 'active' : ''} onClick={() => setTab('visual')}>{visualLabel}</button>
          <button role="tab" aria-selected={tab === 'table'} className={tab === 'table' ? 'active' : ''} onClick={() => setTab('table')}>Table</button>
        </div>
      )}
      {tab === 'table' || !visual ? (
        <DataTable result={result} spec={spec} />
      ) : spec.type === 'metric' ? (
        <MetricView result={result} spec={spec} />
      ) : spec.type === 'cards' ? (
        <CardsView result={result} spec={spec} />
      ) : (
        <ChartView result={result} spec={spec} pieNote={pieNote} />
      )}
    </div>
  )
}
