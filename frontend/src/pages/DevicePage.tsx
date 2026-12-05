// Device detail page: logged events (time-driven / device-driven),
// the planned-work chart for the next few days, and the rules touching
// this device. Data: GET /api/devices/{id}/insights (deterministic, 0 tokens).
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, DeviceDto } from '../api/client'
import { useRooms } from '../api/live'
import { useHomeWs } from '../api/ws'
import { DeviceActions, deviceIsOn } from '../components/DeviceCard'
import { actionHuman, deviceEntries, deviceName, valueLabel } from '../api/labels'
import { Pix, pixForType } from '../pix'
import { englishError, englishOptimizerText, englishText } from '../i18n'

type EventItem = {
  ts: string
  kind: 'log' | 'rule'
  log_kind: string
  source: string
  payload: Record<string, any>
  rule_id?: string
  rule_name?: string
  rule_type?: string
  rule_origin?: string
  status?: string
  label: string
  dep?: 'time' | 'telemetry' | null
}
type WindowItem = { start: string; end: string; saving_pln: number; explanation: string }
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
  device: { id: string; name: string; type: string; room: string; state: Record<string, unknown> }
  events: EventItem[]
  windows: WindowItem[]
  fires: FireItem[]
  rules: RuleCard[]
}

const ORIGIN_COLORS: Record<string, string> = {
  optimizer: 'var(--blue)', user: 'var(--green)', habit: 'var(--amber)',
  calendar: '#b07cff', mode: '#4fc3ff',
}
const ORIGIN_LABELS: Record<string, string> = {
  optimizer: 'Optimizer', user: 'User rule', habit: 'Habit',
  calendar: 'Calendar', mode: 'Mood/Mode',
}
const SOURCE_LABELS: Record<string, string> = {
  user: 'User', rule: 'Rule', sim: 'Scenario',
  optimizer: 'Optimizer', ai: 'AI', system: 'System',
}
const STATUS_LABELS: Record<string, string> = {
  executed: 'Executed', skipped: 'Skipped', arbitrated: 'Arbitrated',
  delayed: 'Delayed', precheck: 'Pre-check (T−5)',
}
const ROLE_LABELS: Record<string, string> = {
  'тригер': 'trigger', 'умова': 'condition', 'guard': 'guard', 'дія': 'action',
}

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
const DAYS_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const dayLabel = (s: string) => {
  const d = new Date(s)
  return `${DAYS_EN[d.getDay()]} ${pad(d.getDate())}.${pad(d.getMonth() + 1)}`
}
/** Simple humanization of the demo crons: "0 10 * * 1-5" -> "weekdays 10:00" */
function cronHuman(cron?: string): string {
  if (!cron) return ''
  const f = cron.trim().split(/\s+/)
  if (f.length < 5) return cron
  const [m, h, , , dow] = f
  const dowTxt =
    dow === '*' ? 'daily' : dow === '1-5' ? 'weekdays' : /^(0|6),(6|0)$/.test(dow) ? 'weekends' : dow
  return `${dowTxt} ${pad(+h)}:${pad(+m)}`
}

export default function DevicePage() {
  const { id: deviceId = '' } = useParams()
  const [showAllEvents, setShowAllEvents] = useState(false)
  const { data, refetch } = useQuery({
    queryKey: ['device-insights', deviceId],
    queryFn: () => api.get(`/devices/${deviceId}/insights?days=3`) as Promise<InsightsDto>,
  })
  const { data: rooms } = useRooms()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const devices = useMemo(() => deviceEntries(rooms as any), [rooms])
  const devDto = useMemo(() =>
    (rooms?.rooms ?? []).flatMap((r: any) => r.devices)
      .find((d: DeviceDto) => d.id === deviceId) as DeviceDto | undefined, [rooms, deviceId])

  useHomeWs((m) => {
    if (m.type === 'device_state' && (m.data as any)?.id === deviceId) refetch()
  })

  if (!data || !devDto) {
    return (
      <div>
        <div className="crumb">
          <Link to="/devices" className="back-link">← DEVICES</Link>
        </div>
        <div className="card dim">… Loading device {deviceId}</div>
      </div>
    )
  }

  const { device, events, windows, fires, rules } = data
  const timeRules = rules.filter((r) => r.dep === 'time')
  const deviceRules = rules.filter((r) => r.dep === 'telemetry')
  const shownEvents = showAllEvents ? events : events.slice(0, 20)
  const on = deviceIsOn(devDto)

  // людський рядок події — з сирого payload (лейбли дій — зі спільного словника)
  const eventText = (e: EventItem): string => {
    if (e.kind === 'rule') {
      const st = STATUS_LABELS[e.status ?? ''] ?? e.status
      const extra = e.status === 'skipped' && e.payload?.reason === 'conditions'
        ? ' (conditions did not match)' : ''
      return `Rule “${englishText(e.rule_name ?? e.rule_id ?? '')}” — ${st}${extra}`
    }
    switch (e.log_kind) {
      case 'action':
        return `Action: ${actionHuman(devices, {
          device: device.id, action: e.payload?.action,
          params: e.payload?.params as Record<string, unknown>,
        })}`
      case 'water_draw':
        return `Hot water draw: ${Math.round(Number(e.payload?.liters ?? 0))} L`
      case 'presence':
        return `Presence: ${valueLabel(e.payload?.presence)}`
      case 'motion':
        return 'Motion detected'
      case 'state':
        return 'State changed'
      default:
        return e.log_kind
    }
  }

  return (
    <div>
      <div className="crumb">
        <Link to="/devices" className="back-link">
          <Pix name="back" state="text" size={14} /> DEVICES
        </Link>
        <Pix name={pixForType(device.type)} state={on ? 'on' : 'off'} size={18} />
        <b>{englishText(device.name).toUpperCase()}</b>
        <span className="dim">· {englishText(device.room)} · {device.id}</span>
      </div>

      {/* ---------- живий стан + дії з маніфесту (RBAC) ---------- */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="devcard-head">
          <Pix name={pixForType(device.type)} state={on ? 'on' : 'off'} size={18} />
          <b>{englishText(device.name)}</b>
          <span className="grow" />
          <span className={on ? 'on' : 'off'} style={{ fontSize: 13 }}>
            {deviceStateShort(devDto)}
          </span>
        </div>
        <div style={{ marginTop: 8 }}>
          <DeviceActions dev={devDto} roomId={devRoomId(rooms, deviceId)} me={me} />
        </div>
      </div>

      <ScheduleChart windows={windows} fires={fires} now={data.now} />

      {/* ---------- правила ---------- */}
      <div className="dp-grid">
        <div className="card">
          <div className="sec-title" style={{ margin: '0 0 10px' }}>══════ <b>TIME RULES</b> ══════</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {timeRules.length === 0 && <span className="dim">No scheduled rules for this device.</span>}
            {timeRules.map((r) => <RuleItem key={r.id} r={r} self={device.id} devices={devices} />)}
          </div>
        </div>
        <div className="card">
          <div className="sec-title" style={{ margin: '0 0 10px' }}>══════ <b>DEVICE-DRIVEN RULES</b> ══════</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {deviceRules.length === 0 && <span className="dim">No dependencies on other devices.</span>}
            {deviceRules.map((r) => <RuleItem key={r.id} r={r} self={device.id} devices={devices} />)}
          </div>
        </div>
      </div>

      {/* ---------- відмічені події ---------- */}
      <div className="card" style={{ marginTop: 12 }}>
        <div className="sec-title" style={{ margin: '0 0 10px' }}>
          ══════ <b>EVENTS</b> ══════
          <span className="dim"> actions and rule runs, newest first</span>
        </div>
        {events.length === 0 && (
          <span className="dim">No events yet — skip time or use the device to generate some.</span>
        )}
        {shownEvents.map((e, i) => (
          <div key={i} className="logline">
            <span className="dim" style={{ minWidth: 104, display: 'inline-block' }}>{fmtTs(e.ts)}</span>{' '}
            {e.kind === 'rule' && (
              <span className={`st-${e.status}`}>[{STATUS_LABELS[e.status ?? ''] ?? e.status}]</span>
            )}{' '}
            <span>{englishError(eventText(e), 'Event recorded')}</span>{' '}
            {e.dep === 'time' && <span className="tag origin">⏰ time-driven</span>}
            {e.dep === 'telemetry' && <span className="tag origin">📶 device-driven</span>}
            {e.kind === 'log' && <span className="tag">{SOURCE_LABELS[e.source] ?? e.source}</span>}
            {e.kind === 'rule' && e.rule_origin && (
              <span className="tag origin">{ORIGIN_LABELS[e.rule_origin] ?? e.rule_origin}</span>
            )}
          </div>
        ))}
        {events.length > 20 && (
          <button className="btn ghost" style={{ marginTop: 8 }}
                  onClick={() => setShowAllEvents(!showAllEvents)}>
            {showAllEvents ? 'Collapse' : `Show all (${events.length})`}
          </button>
        )}
      </div>
    </div>
  )
}

function devRoomId(rooms: any, deviceId: string): number | undefined {
  for (const r of rooms?.rooms ?? []) {
    if ((r.devices ?? []).some((d: DeviceDto) => d.id === deviceId)) return r.id
  }
  return undefined
}

function deviceStateShort(d: DeviceDto): string {
  const s: any = d.state ?? {}
  const r = (v: number) => Math.round(v * 10) / 10
  switch (d.type) {
    case 'boiler': case 'heater':
      return `${r(s.temp_c ?? 0)}°C → ${s.target_c ?? '—'}°C · ${s.mode ?? '—'}`
    case 'light': return s.power === 'on' ? 'On' : 'Off'
    case 'smart_plug': return s.power === 'on' ? `On · ${s.load_w ?? '?'} W` : 'Off'
    case 'coffee': return s.brewing ? 'Brewing' : 'Ready'
    case 'washer': return s.running ? 'Washing' : 'Idle'
    case 'battery': return `${Math.round(s.charge_pct ?? 0)}% · ${s.mode ?? 'idle'}`
    case 'temp_sensor': return `${r(s.temp_c ?? 0)}°C`
    case 'smart_lock': return s.lock === 'locked' ? 'Locked' : 'UNLOCKED'
    default: return on_off_unknown(s)
  }
}
const on_off_unknown = (s: any) =>
  s.power ? (s.power === 'on' ? 'On' : 'Off') : (JSON.stringify(s).slice(0, 24))

/* ---------- planned work chart for the next few days ---------- */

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
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="sec-title" style={{ margin: '0 0 8px' }}>
        ══════ <b>PLANNED WORK</b> ══════
        <span className="dim"> optimizer windows (bars) and rule firings (diamonds); hover for details</span>
      </div>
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
                    fill="var(--bg-2)" rx={0} />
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
                          height={ROW_H - 20} fill={color} opacity={0.55}>
                      <title>
                        {`${fmtTs(w.start)}–${fmtTime(w.end)} · optimizer window · saving ~${w.saving_pln.toFixed(2)} PLN\n` +
                         englishError(englishOptimizerText(w.explanation), 'Optimizer window')}
                      </title>
                    </rect>
                    {x(to) - x(from) > 64 && (
                      <text x={x(from) + 4} y={y + ROW_H / 2 - 3} fontSize={10} fill="var(--text)">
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
                return (
                  <g key={`f${j}`}>
                    <polygon points={`${cx},${cy - 6} ${cx + 6},${cy} ${cx},${cy + 6} ${cx - 6},${cy}`}
                             fill={color}>
                      <title>
                        {`${fmtTs(f.at)} · “${englishText(f.name)}” (${ORIGIN_LABELS[f.origin] ?? f.origin}${f.one_off ? ', one-off' : ''})\n` +
                         englishError(englishOptimizerText(f.explanation), 'Scheduled rule firing')}
                      </title>
                    </polygon>
                    <text x={cx + 9} y={cy + 4} fontSize={10} fill={color}>{fmtTime(f.at)}</text>
                  </g>
                )
              })}
              {/* лінія «зараз» на сьогодні */}
              {day === nowDay && (
                <g>
                  <line x1={x(nowMin)} x2={x(nowMin)} y1={y + 2} y2={y + ROW_H - 2}
                        stroke="var(--amber)" strokeWidth={2} strokeDasharray="4 3" />
                  <text x={x(nowMin) + 4} y={y + ROW_H - 8} fontSize={10} fill="var(--amber)">now</text>
                </g>
              )}
            </g>
          )
        })}
      </svg>
      <div className="row" style={{ marginTop: 4 }}>
        <span className="tag"><span style={{ color: 'var(--blue)' }}>▬</span> optimizer window</span>
        <span className="tag"><span style={{ color: 'var(--green)' }}>◆</span> user rule</span>
        <span className="tag"><span style={{ color: 'var(--amber)' }}>◆</span> habit</span>
        <span className="tag"><span style={{ color: 'var(--amber)' }}>┊</span> now</span>
      </div>
      {windows.length === 0 && fires.length === 0 && (
        <div className="dim" style={{ marginTop: 6 }}>
          No plans yet: the optimizer schedules at 03:00 whenever the boiler / battery / washer can save money.
        </div>
      )}
    </div>
  )
}

/* ---------- rule card ---------- */

function RuleItem({ r, self, devices }: {
  r: RuleCard; self: string
  devices: ReturnType<typeof deviceEntries>
}) {
  const actLine = (r.actions ?? []).map((a) => actionHuman(devices, a)).join(' → ')
  return (
    <div className="card" style={{ background: 'var(--bg-2)' }}>
      <div className="row">
        <b>{englishText(r.name)}</b>
        <span className={`tag ${r.type}`}>{r.type}</span>
        <span className="tag origin">{ORIGIN_LABELS[r.origin] ?? r.origin}</span>
        {!r.is_active && <span className="tag">inactive</span>}
        {r.validity?.date && <span className="tag">only {r.validity.date}</span>}
      </div>
      {r.explanation && (
        <div className="dim" style={{ marginTop: 3 }}>
          {englishError(englishOptimizerText(r.explanation), '')}
        </div>
      )}
      <div className="row" style={{ marginTop: 6 }}>
        <span className="tag">
          {r.trigger.kind === 'time' ? `⏰ ${cronHuman(r.trigger.cron)} (cron)` :
            `📡 ${deviceName(devices, r.trigger.device ?? '')}${r.trigger.device === self ? ' (this device)' : ''} · ${r.trigger.field} ${r.trigger.op} ${String(r.trigger.value)}`}
        </span>
        {r.others.map((o) => (
          <span key={o.id} className="tag origin" title={ROLE_LABELS[o.role] ?? o.role}>
            {deviceName(devices, o.id)}{o.id === self ? ' (this device)' : ''} · {ROLE_LABELS[o.role] ?? o.role}
          </span>
        ))}
      </div>
      <div className="dim" style={{ marginTop: 5 }}>Actions: {actLine || '—'}</div>
    </div>
  )
}
