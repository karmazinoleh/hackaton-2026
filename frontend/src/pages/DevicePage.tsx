// Сторінка девайса: відмічені події (за часом / від інших девайсів),
// графік планованої роботи на найближчі дні, правила, що торкаються девайса.
// Дані: GET /api/devices/{id}/insights (детерміністично, 0 токенів).
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { api, DeviceDto } from '../api/client'
import { useHomeWs } from '../api/ws'
import { renderState } from './Dashboard'

type EventItem = {
  ts: string
  kind: 'log' | 'rule'
  log_kind: string
  source: string
  payload: Record<string, unknown>
  rule_id?: string
  rule_name?: string
  rule_type?: string
  rule_origin?: string
  status?: string
  label: string
  dep?: 'time' | 'telemetry' | null
}
type WindowItem = {
  start: string
  end: string
  saving_pln: number
  explanation: string
  title: string
}
type FireItem = {
  at: string
  rule_id: string
  name: string
  type: string
  origin: string
  explanation: string
  actions: { device: string; action: string; params?: Record<string, unknown> }[]
  one_off: boolean
}
type RuleCard = {
  id: string
  name: string
  type: string
  origin: string
  is_active: boolean
  explanation: string
  trigger: { kind: string; cron?: string; device?: string; field?: string; op?: string; value?: unknown }
  conditions: { device: string; field: string; op: string; value: unknown }[]
  actions: { device: string; action: string; params?: Record<string, unknown> }[]
  guard: { expect?: { device: string; field: string; op: string; value: unknown }[] } | null
  validity: { date?: string } | null
  dep: 'time' | 'telemetry'
  others: { id: string; name: string; role: string }[]
}
type InsightsDto = {
  now: string
  device: {
    id: string; name: string; type: string; room: string
    state: Record<string, unknown>
    capability: { actions?: Record<string, { params?: Record<string, { type: string; values?: string[] }> }> }
  }
  events: EventItem[]
  windows: WindowItem[]
  fires: FireItem[]
  rules: RuleCard[]
}

const ORIGIN_COLORS: Record<string, string> = {
  optimizer: 'var(--accent)', user: 'var(--ok)', habit: 'var(--warn)',
  calendar: '#b07cff', mode: '#4fc3ff',
}
const ORIGIN_LABELS: Record<string, string> = {
  optimizer: '💰 оптимізатор', user: '👤 користувач', habit: '📈 звичка',
  calendar: '📅 календар', mode: '🎛 режим',
}
const SOURCE_LABELS: Record<string, string> = {
  user: '👤 користувач', rule: '⚙️ правило', sim: '🏠 сценарій',
  optimizer: '💰 оптимізатор', ai: '🤖 AI', system: '🔧 система',
}
const STATUS_LABELS: Record<string, string> = {
  executed: 'виконано', skipped: 'пропущено', arbitrated: 'арбітраж',
  delayed: 'відкладено', precheck: 'пре-чек (T−5)',
}
const DAYS_UA = ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']

const pad = (n: number) => String(n).padStart(2, '0')
const fmtTs = (s: string) => {
  const d = new Date(s)
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const fmtTime = (s: string) => {
  const d = new Date(s)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const dayKey = (s: string) => new Date(s).toISOString().slice(0, 10)
const dayLabel = (s: string) => {
  const d = new Date(s)
  return `${DAYS_UA[d.getDay()]} ${pad(d.getDate())}.${pad(d.getMonth() + 1)}`
}
/** Проста гуманізація демо-cron: «0 10 * * 1-5» -> «будні 10:00» */
function cronHuman(cron?: string): string {
  if (!cron) return ''
  const f = cron.trim().split(/\s+/)
  if (f.length < 5) return cron
  const [m, h, , , dow] = f
  const dowTxt =
    dow === '*' ? 'щодня' : dow === '1-5' ? 'будні' : /^(0|6),(6|0)$/.test(dow) ? 'вихідні' : dow
  return `${dowTxt} ${pad(+h)}:${pad(+m)}`
}

export default function DevicePage({ deviceId, onBack }: { deviceId: string; onBack: () => void }) {
  const [showAllEvents, setShowAllEvents] = useState(false)
  const { data, refetch } = useQuery({
    queryKey: ['device-insights', deviceId],
    queryFn: () => api.get(`/devices/${deviceId}/insights?days=3`) as Promise<InsightsDto>,
  })

  useHomeWs((m) => {
    if (m.type === 'tick' || m.type === 'snapshot') refetch()
    if (m.type === 'device_state' && m.data?.id === deviceId) refetch()
  })

  if (!data) {
    return (
      <div className="card dim">
        Завантаження… {deviceId}
        <div><button className="btn ghost" style={{ marginTop: 8 }} onClick={onBack}>← Назад</button></div>
      </div>
    )
  }

  const { device, events, windows, fires, rules } = data
  const timeRules = rules.filter((r) => r.dep === 'time')
  const deviceRules = rules.filter((r) => r.dep === 'telemetry')
  const shownEvents = showAllEvents ? events : events.slice(0, 20)

  const act = (action: string, params: Record<string, unknown> = {}) =>
    api.post(`/devices/${deviceId}/action`, { action, params }).catch((e) =>
      alert(e.data?.detail ?? e.message))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* ---------- шапка ---------- */}
      <div className="card">
        <div className="row">
          <button className="btn ghost" onClick={onBack}>← до дому</button>
          <b style={{ fontSize: 17 }}>{device.name}</b>
          <span className="badge">{device.type}</span>
          <span className="dim">{device.room}</span>
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <span>{renderState(device as unknown as DeviceDto)}</span>
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          {Object.entries(device.capability?.actions ?? {}).map(([name, spec]) => {
            const params = spec.params ?? {}
            const enums = Object.entries(params).filter(
              ([, p]) => (p as { type: string }).type === 'enum')
            if (Object.keys(params).length === 0)
              return <button key={name} className="btn ghost" onClick={() => act(name)}>{name}</button>
            if (enums.length === 1 && enums.length === Object.keys(params).length) {
              const [pName, pSpec] = enums[0]
              const values = (pSpec as { values?: string[] }).values ?? []
              return (
                <span key={name} className="row">
                  <select defaultValue="" onChange={(e) => e.target.value && act(name, { [pName]: e.target.value })}>
                    <option value="" disabled>{name}</option>
                    {values.map((v) => <option key={v} value={v}>{v}</option>)}
                  </select>
                </span>
              )
            }
            return null
          })}
        </div>
      </div>

      <ScheduleChart windows={windows} fires={fires} now={data.now} />

      {/* ---------- правила ---------- */}
      <div className="grid2">
        <div className="card">
          <b>⏰ Правила за часом</b>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 8 }}>
            {timeRules.length === 0 && <span className="dim">Немає правил за розкладом</span>}
            {timeRules.map((r) => <RuleItem key={r.id} r={r} self={device.id} />)}
          </div>
        </div>
        <div className="card">
          <b>📶 Правила від інших девайсів</b>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 8 }}>
            {deviceRules.length === 0 && <span className="dim">Немає залежностей від девайсів</span>}
            {deviceRules.map((r) => <RuleItem key={r.id} r={r} self={device.id} />)}
          </div>
        </div>
      </div>

      {/* ---------- відмічені події ---------- */}
      <div className="card">
        <b>📋 Події</b> <span className="dim">лог дій і спрацювань правил (свіжіші зверху)</span>
        <div style={{ marginTop: 8 }}>
          {events.length === 0 && <span className="dim">Подій ще немає — промотайте час або попрацюйте з девайсом.</span>}
          {shownEvents.map((e, i) => (
            <div key={i} className="logline">
              <span className="dim" style={{ minWidth: 100, display: 'inline-block' }}>{fmtTs(e.ts)}</span>{' '}
              {e.kind === 'rule' ? (
                <>
                  <span className={`badge st-${e.status}`}>{STATUS_LABELS[e.status ?? ''] ?? e.status}</span>{' '}
                  <span>{e.rule_name}</span>
                </>
              ) : (
                <span>{e.label}</span>
              )}{' '}
              {e.dep === 'time' && <span className="chip">⏰ за часом</span>}
              {e.dep === 'telemetry' && <span className="chip">📶 від девайса</span>}
              {e.kind === 'log' && <span className="badge">{SOURCE_LABELS[e.source] ?? e.source}</span>}
              {e.kind === 'rule' && e.rule_origin && (
                <span className="badge">{ORIGIN_LABELS[e.rule_origin] ?? e.rule_origin}</span>
              )}
            </div>
          ))}
          {events.length > 20 && (
            <button className="btn ghost" style={{ marginTop: 8 }} onClick={() => setShowAllEvents(!showAllEvents)}>
              {showAllEvents ? 'Згорнути' : `Показати всі (${events.length})`}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

/* ---------- графік планованої роботи на найближчі дні ---------- */

const CHART_W = 960
const LABEL_W = 86
const ROW_H = 40

function ScheduleChart({ windows, fires, now }: { windows: WindowItem[]; fires: FireItem[]; now: string }) {
  const days = useMemo(() => {
    const keys = new Set<string>([
      ...windows.flatMap((w) => [dayKey(w.start), dayKey(w.end)]),
      ...fires.map((f) => dayKey(f.at)),
    ])
    if (keys.size === 0) keys.add(dayKey(now))
    return [...keys].sort()
  }, [windows, fires, now])

  const nowDay = dayKey(now)
  const nowMin = new Date(now).getHours() * 60 + new Date(now).getMinutes()
  const x = (min: number) => LABEL_W + (min / 1440) * (CHART_W - LABEL_W - 8)
  const H = 24 + days.length * ROW_H

  const originColor = (o: string) => ORIGIN_COLORS[o] ?? 'var(--dim)'

  return (
    <div className="card">
      <b>📅 План роботи на найближчі дні</b>
      <span className="dim">
        {' '}— вікна оптимізатора (блоки) і спрацювання правил (ромби); наведіть для деталей
      </span>
      <svg viewBox={`0 0 ${CHART_W} ${H}`} className="pg-timeline">
        {/* годинна сітка */}
        {[0, 3, 6, 9, 12, 15, 18, 21, 24].map((h) => (
          <g key={h}>
            <line x1={x(h * 60)} x2={x(h * 60)} y1={20} y2={H - 4}
                  stroke="var(--line)" strokeWidth={1} />
            <text x={x(h * 60) + 3} y={16} fontSize={10} fill="var(--dim)">
              {pad(h === 24 ? 0 : h)}:00
            </text>
          </g>
        ))}
        {days.map((day, i) => {
          const y = 24 + i * ROW_H
          return (
            <g key={day}>
              <rect x={LABEL_W} y={y + 4} width={CHART_W - LABEL_W - 8} height={ROW_H - 10}
                    fill="#12161e" rx={4} />
              <text x={6} y={y + ROW_H / 2} fontSize={12} fill="var(--dim)">{dayLabel(day)}</text>
              {/* вікна оптимізатора на цей день */}
              {windows.filter((w) => dayKey(w.start) === day).map((w, j) => {
                const s = new Date(w.start)
                const e = new Date(w.end)
                const from = s.getHours() * 60 + s.getMinutes()
                const to = Math.max(e.getHours() * 60 + e.getMinutes(), from + 6)
                const color = originColor('optimizer')
                return (
                  <g key={`w${j}`}>
                    <rect x={x(from)} y={y + 8} width={Math.max(x(to) - x(from), 3)}
                          height={ROW_H - 20} fill={color} opacity={0.55} rx={3}>
                      <title>{`${fmtTs(w.start)}–${fmtTime(w.end)} · вікно оптимізатора · економія ~${w.saving_pln.toFixed(2)} PLN\n${w.explanation}`}</title>
                    </rect>
                    {x(to) - x(from) > 64 && (
                      <text x={x(from) + 4} y={y + ROW_H / 2 - 3} fontSize={10} fill="#fff">
                        {fmtTime(w.start)} → {fmtTime(w.end)} · ~{w.saving_pln.toFixed(2)} PLN
                      </text>
                    )}
                  </g>
                )
              })}
              {/* спрацювання правил на цей день */}
              {fires.filter((f) => dayKey(f.at) === day).map((f, j) => {
                const d = new Date(f.at)
                const cx = x(d.getHours() * 60 + d.getMinutes())
                const cy = y + ROW_H / 2 - 2
                const color = originColor(f.origin)
                const acts = f.actions.map((a) => `${a.device}: ${a.action}`).join('; ')
                return (
                  <g key={`f${j}`}>
                    <polygon points={`${cx},${cy - 6} ${cx + 6},${cy} ${cx},${cy + 6} ${cx - 6},${cy}`}
                             fill={color}>
                      <title>{`${fmtTs(f.at)} · «${f.name}» (${ORIGIN_LABELS[f.origin] ?? f.origin}${f.one_off ? ', одноразове' : ''})\n${acts}\n${f.explanation}`}</title>
                    </polygon>
                    <text x={cx + 9} y={cy + 4} fontSize={10} fill={color}>{fmtTime(f.at)}</text>
                  </g>
                )
              })}
              {/* лінія «зараз» на сьогодні */}
              {day === nowDay && (
                <g>
                  <line x1={x(nowMin)} x2={x(nowMin)} y1={y + 2} y2={y + ROW_H - 2}
                        stroke="var(--warn)" strokeWidth={2} strokeDasharray="4 3" />
                  <text x={x(nowMin) + 4} y={y + ROW_H - 8} fontSize={10} fill="var(--warn)">зараз</text>
                </g>
              )}
            </g>
          )
        })}
      </svg>
      <div className="row" style={{ marginTop: 4 }}>
        <span className="chip"><span style={{ color: 'var(--accent)' }}>▬</span> вікно оптимізатора</span>
        <span className="chip"><span style={{ color: 'var(--ok)' }}>◆</span> правило користувача</span>
        <span className="chip"><span style={{ color: 'var(--warn)' }}>◆</span> звичка</span>
        <span className="chip"><span style={{ color: 'var(--warn)' }}>┊</span> зараз</span>
      </div>
      {windows.length === 0 && fires.length === 0 && (
        <div className="dim" style={{ marginTop: 6 }}>
          Планів ще немає: оптимізатор планує о 03:00, коли бойлер/батарея/пральна дадуть економію.
        </div>
      )}
    </div>
  )
}

/* ---------- картка правила ---------- */

function RuleItem({ r, self }: { r: RuleCard; self: string }) {
  const devNames = (r.actions ?? []).map((a) =>
    `${a.device === self ? 'цей девайс' : a.device}: ${a.action} ${
      Object.entries(a.params ?? {}).map(([k, v]) => `${k}=${v}`).join(' ')}`)
  return (
    <div className="card" style={{ background: '#12161e' }}>
      <div className="row">
        <b>{r.name}</b>
        <span className="badge">{r.type === 'mandatory' ? 'обовʼязкове' : 'динамічне'}</span>
        {!r.is_active && <span className="badge">вимкнено</span>}
        {r.validity?.date && <span className="badge">лише {r.validity.date}</span>}
      </div>
      {r.explanation && <div className="dim" style={{ marginTop: 3 }}>{r.explanation}</div>}
      <div className="row" style={{ marginTop: 6 }}>
        <span className="chip">
          {r.trigger.kind === 'time' ? `⏰ ${cronHuman(r.trigger.cron)} (cron)` :
            `📶 тригер: ${r.trigger.device}${r.trigger.device === self ? ' (цей девайс)' : ''} · ${r.trigger.field} ${r.trigger.op} ${String(r.trigger.value)}`}
        </span>
        {r.others.map((o) => (
          <span key={o.id} className="chip" title={o.role}>
            {o.id === self ? 'цей девайс' : o.name} · {o.role}
          </span>
        ))}
      </div>
      <div className="dim" style={{ marginTop: 5 }}>Дії: {devNames.join(' · ') || '—'}</div>
    </div>
  )
}
