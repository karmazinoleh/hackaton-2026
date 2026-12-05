// Device detail page: logged events (time-driven / device-driven),
// a playground-style day chart (price bands + temperature curve with ALL
// rules of this device), and editable rules. Data: deterministic, 0 tokens.
//   GET /api/devices/{id}/insights — events, rules, upcoming firings
//   GET /api/devices/{id}/day      — one-day simulation (bands + curve)
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, can, DeviceDto, MeDto } from '../api/client'
import { useRooms } from '../api/live'
import { useHomeWs } from '../api/ws'
import { DeviceActions, deviceIsOn } from '../components/DeviceCard'
import { MoveDeviceSelect } from '../components/DeviceCatalog'
import FridgePanel from '../components/FridgePanel'
import { RuleEditorDialog } from '../components/RuleEditorDialog'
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
  rule_origin?: string
  status?: string
  dep?: 'time' | 'telemetry' | null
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
  validity: { date?: string } | null
  dep: 'time' | 'telemetry'
  others: { id: string; name: string; role: string }[]
}
type InsightsDto = {
  now: string
  device: { id: string; name: string; type: string; room: string; state: Record<string, unknown> }
  events: EventItem[]
  fires: FireItem[]
  rules: RuleCard[]
}
type Band = { starts_min: number; ends_min: number; price: number }
type DayDto = {
  date: string
  is_today: boolean
  thermal: boolean
  bands: Band[]
  series: { min: number; temp_c: number }[] | null
  draws: { min: number; liters: number; demo?: boolean }[]
  heating_windows: { start_min: number; end_min: number }[]
  firings: { min: number; rule_id: string; name: string; origin: string;
             actions: any[]; changed?: any[]; telemetry?: boolean }[]
  windows: { start_min: number; end_min: number; saving_pln: number; explanation: string }[]
  initial_temp_c: number | null
  target_c?: number | null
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
const DAYS_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const dayLabel = (d: Date) =>
  `${DAYS_EN[d.getDay()]} ${pad(d.getDate())} ${MONTHS_EN[d.getMonth()]}`
const isoOf = (d: Date) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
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

const MAX_BACK_DAYS = 3
const MAX_FWD_DAYS = 6

export default function DevicePage() {
  const { id: deviceId = '' } = useParams()
  const [showAllEvents, setShowAllEvents] = useState(false)
  const [dayOffset, setDayOffset] = useState(0)
  // редактор правила відкривається діалогом НА ЦІЙ сторінці (без переходу
  // на вкладку Rules): null = нове правило, undefined = діалог закритий
  const [editRuleId, setEditRuleId] = useState<string | null | undefined>(undefined)

  const { data, refetch } = useQuery({
    queryKey: ['device-insights', deviceId],
    queryFn: () => api.get(`/devices/${deviceId}/insights?days=3`) as Promise<InsightsDto>,
  })
  const { data: rooms } = useRooms()
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canEditRules = can(me, 'module:rules', 'create_rule')
  const devices = useMemo(() => deviceEntries(rooms as any), [rooms])
  const devDto = useMemo(() =>
    (rooms?.rooms ?? []).flatMap((r: any) => r.devices)
      .find((d: DeviceDto) => d.id === deviceId) as DeviceDto | undefined, [rooms, deviceId])

  // живі точкові оновлення стану — перечитати події девайса
  useHomeWs((m) => {
    if (m.type === 'device_state' && (m.data as any)?.id === deviceId) refetch()
    // фізичний переїзд (N5): події/правила девайса живуть у новій кімнаті
    if (m.type === 'device_moved' && (m.data as any)?.id === deviceId) refetch()
  })

  // дата для графіка: now від бекенду + зсув
  const nowDate = data ? new Date(data.now) : new Date()
  const chartDate = useMemo(() => {
    const d = new Date(nowDate)
    d.setDate(d.getDate() + dayOffset)
    return d
  }, [nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate(), dayOffset])  // eslint-disable-line
  const chartIso = isoOf(chartDate)
  const dayQ = useQuery({
    queryKey: ['device-day', deviceId, chartIso],
    queryFn: () => api.get(`/devices/${deviceId}/day?date=${chartIso}`) as Promise<DayDto>,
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

  const { device, events, rules } = data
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
        {/* N5 (#44 comment): фізично перенесли девайс → застосунок показує
            його в новій кімнаті (EventLog kind=move, WS device_moved) */}
        <div className="row" style={{ marginTop: 10, borderTop: '1px solid var(--line)',
                                      paddingTop: 8 }}>
          <span className="dim" style={{ fontSize: 12 }}>RELOCATION:</span>
          <MoveDeviceSelect deviceId={deviceId} currentRoomId={devRoomId(rooms, deviceId)}
                            rooms={rooms?.rooms} me={me} />
        </div>
      </div>

      {/* ---------- A8: холодильник — інвентар/терміни/AI-кухар ---------- */}
      {device.type === 'smart_fridge' && (
        <FridgePanel deviceId={deviceId} me={me} roomId={devRoomId(rooms, deviceId)} />
      )}

      {/* ---------- денний графік (playground-стиль) ---------- */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="sec-title" style={{ margin: '0 0 8px' }}>══════ <b>PLANNED WORK</b> ══════</div>
        {/* день: «Today» ліворуч, перемикач дня по центру (не зсувається) */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          <div style={{ flex: 1 }}>
            <button className="btn ghost tiny" disabled={dayOffset === 0}
                    title="Back to today"
                    onClick={() => setDayOffset(0)}>Today</button>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button className="btn ghost tiny" disabled={dayOffset <= -MAX_BACK_DAYS}
                    title="Previous day"
                    onClick={() => setDayOffset(dayOffset - 1)}>←</button>
            <b style={{ fontSize: 14, minWidth: 150, textAlign: 'center' }}>
              {dayOffset === 0 ? 'TODAY · ' : ''}{dayLabel(chartDate)}
            </b>
            <button className="btn ghost tiny" disabled={dayOffset >= MAX_FWD_DAYS}
                    title="Next day"
                    onClick={() => setDayOffset(dayOffset + 1)}>→</button>
          </div>
          <div style={{ flex: 1 }} />
        </div>
        {dayQ.isLoading || !dayQ.data ? (
          <div className="dim">… simulating {chartIso}</div>
        ) : (
          <>
            <DayChart day={dayQ.data} />
            {device.type === 'boiler' && (
              <DemoDrawsPanel
                deviceId={deviceId}
                demo={dayQ.data.draws.filter((d) => d.demo).map((d) => ({ min: d.min, liters: d.liters }))}
                canControl={can(me, `device:${deviceId}`, 'control', devRoomId(rooms, deviceId))}
                onChanged={() => dayQ.refetch()} />
            )}
          </>
        )}
      </div>

      {/* ---------- правила ---------- */}
      <div className="dp-grid">
        <div className="card">
          <div className="sec-title" style={{ margin: '0 0 10px' }}>
            ══════ <b>TIME RULES</b> ══════
            <span className="dim"> click a rule to edit</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {timeRules.length === 0 && <span className="dim">No scheduled rules for this device.</span>}
            {timeRules.map((r) => (
              <RuleItem key={r.id} r={r} self={device.id} devices={devices}
                        editable={canEditRules}
                        onEdit={() => setEditRuleId(r.id)} />
            ))}
          </div>
        </div>
        <div className="card">
          <div className="sec-title" style={{ margin: '0 0 10px' }}>
            ══════ <b>DEVICE-DRIVEN RULES</b> ══════
            <span className="dim"> click a rule to edit</span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {deviceRules.length === 0 && <span className="dim">No dependencies on other devices.</span>}
            {deviceRules.map((r) => (
              <RuleItem key={r.id} r={r} self={device.id} devices={devices}
                        editable={canEditRules}
                        onEdit={() => setEditRuleId(r.id)} />
            ))}
          </div>
        </div>
      </div>

      {/* ── редактор правила: нативний <dialog> поверх цієї сторінки ── */}
      <RuleEditorDialog ruleId={editRuleId} onClose={() => setEditRuleId(undefined)}
        onSaved={refetch} />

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
    case 'boiler': case 'heater': {
      // R8: людський стан — «heating to» замість внутрішнього target
      const tgt = Number(s.target_c ?? 0)
      const mode = s.mode ?? '—'
      if (s.power !== 'on' || mode === 'off') return `${r(s.temp_c ?? 0)}°C · off`
      if (tgt && (s.temp_c ?? 0) < tgt - 0.05)
        return `${r(s.temp_c ?? 0)}°C → heating to ${tgt}°C · ${mode}`
      return `${r(s.temp_c ?? 0)}°C · hot water at ${tgt}°C · ${mode}`
    }
    case 'light': return s.power === 'on' ? 'On' : 'Off'
    case 'smart_plug': return s.power === 'on' ? `On · ${s.load_w ?? '?'} W` : 'Off'
    case 'coffee': return s.brewing ? 'Brewing' : 'Ready'
    case 'washer': return s.running ? 'Washing' : 'Idle'
    case 'battery': return `${Math.round(s.charge_pct ?? 0)}% · ${s.mode ?? 'idle'}`
    case 'smart_fridge': {
      const mode = s.mode ? ` · ${valueLabel(s.mode)}` : ''
      const door = s.door === 'open' ? ' · door OPEN' : ''
      if (s.power !== 'on') return `${r(s.temp_c ?? 0)}°C · off`
      return `${r(s.temp_c ?? 0)}°C → ${r(s.target_c ?? 0)}°C${mode}${door}`
    }
    case 'temp_sensor': return `${r(s.temp_c ?? 0)}°C`
    case 'smart_lock': return s.lock === 'locked' ? 'Locked' : 'UNLOCKED'
    default: {
      const parts = Object.entries(s).filter(([, v]) =>
        ['string', 'number', 'boolean'].includes(typeof v)).slice(0, 2)
      return parts.map(([k, v]) => `${k}=${String(v).slice(0, 12)}`).join(' · ') || '—'
    }
  }
}

/* ---------- денний графік: цінові зони + термо-крива дня ---------- */

const CH_W = 960
const CH_H = 250
const PAD_L = 46
const PAD_R = 10
const PAD_T = 26
const PAD_B = 30
const PLOT_W = CH_W - PAD_L - PAD_R
const PLOT_H = CH_H - PAD_T - PAD_B

function priceColor(p: number, min: number, max: number): string {
  if (max <= min) return 'hsl(120, 45%, 32%)'
  const t = (p - min) / (max - min)
  return `hsl(${Math.round(120 - 120 * t)}, 55%, ${Math.round(38 - 8 * t)}%)`
}

function DayChart({ day }: { day: DayDto }) {
  const bands = day.bands
  const prices = bands.map((b) => b.price)
  const pMin = Math.min(...prices, Infinity)
  const pMax = Math.max(...prices, -Infinity)
  const x = (min: number) => PAD_L + (min / 1440) * PLOT_W
  const hhmm = (min: number) => `${pad(Math.floor(min / 60) % 24)}:${pad(min % 60)}`

  // вісь градусів: динамічний діапазон серії
  const series = day.series ?? []
  const temps = series.map((p) => p.temp_c)
  const tMin = temps.length ? Math.min(...temps) : 0
  const tMax = temps.length ? Math.max(...temps) : 100
  const yLo = Math.floor(Math.min(tMin - 4, 15))
  const yHi = Math.ceil(Math.max(tMax + 4, 25))
  const y = (t: number) => PAD_T + PLOT_H - ((t - yLo) / (yHi - yLo)) * PLOT_H

  const curve = series.length
    ? series.map((p, i) => `${i === 0 ? 'M' : 'L'} ${x(p.min).toFixed(1)} ${y(p.temp_c).toFixed(1)}`).join(' ')
    : ''
  const tempAt = (min: number): number | null => {
    if (!series.length) return null
    let best = series[0]
    for (const p of series) {
      if (p.min <= min) best = p
      else break
    }
    return best.temp_c
  }
  const step = (yHi - yLo) > 60 ? 20 : 10

  return (
    <div>
      <svg viewBox={`0 0 ${CH_W} ${CH_H}`} className="pg-timeline">
        {/* цінові зони плану постачання — фон у стилі пісочниці */}
        {bands.map((b, i) => {
          const c = priceColor(b.price, pMin, pMax)
          return (
            <g key={`b${i}`}>
              <rect x={x(b.starts_min)} y={PAD_T} width={Math.max(x(b.ends_min) - x(b.starts_min), 1)}
                    height={PLOT_H} fill={c} opacity={0.16} />
              <text x={x(b.starts_min) + 4} y={PAD_T - 8} fontSize={10.5} fill={c}>
                {b.price.toFixed(2)} PLN/kWh
              </text>
            </g>
          )
        })}
        {/* сітка градусів (термічні девайси) */}
        {day.thermal && Array.from({ length: Math.round((yHi - yLo) / step) + 1 }, (_, i) => {
          const t = yLo + i * step
          return (
            <g key={`t${i}`}>
              <line x1={PAD_L} x2={CH_W - PAD_R} y1={y(t)} y2={y(t)}
                    stroke="var(--line)" strokeWidth={0.6} strokeDasharray="2 4" />
              <text x={PAD_L - 5} y={y(t) + 3.5} fontSize={10} fill="var(--dim)" textAnchor="end">{t}°</text>
            </g>
          )
        })}
        {/* годинні поділки */}
        {[0, 3, 6, 9, 12, 15, 18, 21, 24].map((h) => (
          <g key={`h${h}`}>
            <line x1={x(h * 60)} x2={x(h * 60)} y1={PAD_T} y2={PAD_T + PLOT_H}
                  stroke="var(--line)" strokeWidth={h % 6 === 0 ? 1.2 : 0.6} />
            <text x={x(h * 60)} y={CH_H - 10} fontSize={10} fill="var(--dim)" textAnchor="middle">
              {pad(h === 24 ? 0 : h)}:00
            </text>
          </g>
        ))}

        {/* вікна оптимізатора (план) — нижня стрічка */}
        {day.windows.map((w, i) => (
          <g key={`ow${i}`}>
            <rect x={x(w.start_min)} y={CH_H - 16} width={Math.max(x(w.end_min) - x(w.start_min), 2)}
                  height={7} fill="var(--blue)" opacity={0.55}>
              <title>{`Optimizer window ${hhmm(w.start_min)}–${hhmm(w.end_min)} · saving ~${w.saving_pln.toFixed(2)} PLN\n` +
                englishError(englishOptimizerText(w.explanation), 'Optimizer window')}</title>
            </rect>
          </g>
        ))}
        {/* вікна нагріву з симуляції — нижча стрічка */}
        {day.heating_windows.map((w, i) => (
          <rect key={`hw${i}`} x={x(w.start_min)} y={CH_H - 8} width={Math.max(x(w.end_min) - x(w.start_min), 2)}
                height={7} fill="var(--green)" opacity={0.6}>
            <title>{`Heating ${hhmm(w.start_min)}–${hhmm(w.end_min)}`}</title>
          </rect>
        ))}

        {/* лінія target, яку задають правила (ступінчаста пунктирна) */}
        {day.thermal && (() => {
          const segs: { from: number; to: number; t: number }[] = []
          let cur = day.target_c ?? null
          let from = 0
          const changes = day.firings
            .flatMap((f) => (f.changed ?? []).filter((c) => c.what === 'target_c')
              .map((c) => ({ min: f.min, t: Number(c.value) })))
            .sort((a, b) => a.min - b.min)
          for (const ch of changes) {
            if (cur != null && ch.min > from) segs.push({ from, to: ch.min, t: cur })
            cur = ch.t
            from = ch.min
          }
          if (cur != null) segs.push({ from, to: 1440, t: cur })
          return segs.filter((s) => s.t >= yLo && s.t <= yHi).map((s, i) => (
            <g key={`tg${i}`}>
              <line x1={x(s.from)} x2={x(s.to)} y1={y(s.t)} y2={y(s.t)}
                    stroke="var(--blue)" strokeWidth={1.4} strokeDasharray="7 5" opacity={0.85}>
                <title>{`Target ${s.t.toFixed(0)}°C from ${hhmm(s.from)} (set by rules) — the temperature chases this line, never jumps: heating clamps at target, drops are only natural cooling`}</title>
              </line>
              <text x={x(s.from) + 4} y={y(s.t) - 4} fontSize={9.5} fill="var(--blue)">
                target {s.t.toFixed(0)}°
              </text>
            </g>
          ))
        })()}

        {/* крива температури дня (дзеркало термофізики + усі правила) */}
        {day.thermal && curve && (
          <path d={curve} fill="none" stroke="var(--amber)" strokeWidth={2.2} />
        )}

        {/* забори гарячої води — помітна SVG-крапля на кривій */}
        {day.draws.map((d, i) => {
          const cy = day.thermal ? y(tempAt(d.min) ?? yLo) : CH_H - 20
          const cx = x(d.min)
          return (
            <g key={`d${i}`} transform={`translate(${cx},${cy - 9})`}>
              <path d="M0,-6.5 C2.6,-3.2 4.6,-1 4.6,1.6 A4.6,4.6 0 1 1 -4.6,1.6 C-4.6,-1 -2.6,-3.2 0,-6.5 Z"
                    fill={d.demo ? 'var(--amber)' : 'var(--blue)'}
                    stroke="var(--text)" strokeWidth={0.9}>
                <title>{(d.demo ? 'Manual demo draw' : 'Scheduled water draw') +
                  ` ${hhmm(d.min)} · ${Math.round(d.liters)} L — temperature drops (cold water mixes in)`}</title>
              </path>
            </g>
          )
        })}

        {/* спрацювання правил цього дня */}
        {day.firings.filter((f) => (f.changed ?? []).length > 0 || !day.thermal).map((f, i) => {
          const cx = x(f.min)
          const cy = day.thermal ? y(tempAt(f.min) ?? yLo) : CH_H - 20
          const color = ORIGIN_COLORS[f.origin] ?? 'var(--dim)'
          const changed = (f.changed ?? []).map((c) => `${c.what}=${c.value}`).join(', ')
          return (
            <g key={`f${i}`}>
              <polygon points={`${cx},${cy - 6} ${cx + 6},${cy} ${cx},${cy + 6} ${cx - 6},${cy}`}
                       fill={color}>
                <title>{`${hhmm(f.min)} · “${englishText(f.name)}” (${ORIGIN_LABELS[f.origin] ?? f.origin})\n` +
                  `${changed || 'no state change'}${f.telemetry ? ' · telemetry trigger' : ''}`}</title>
              </polygon>
              <text x={cx + 9} y={cy - 6} fontSize={10} fill={color}>{hhmm(f.min)}</text>
            </g>
          )
        })}

        {/* лінія «зараз» на сьогодні */}
        {day.is_today && (
          <text x={CH_W - PAD_R - 4} y={PAD_T + 12} fontSize={10} fill="var(--amber)" textAnchor="end">
            simulated day curve
          </text>
        )}
      </svg>

      <div className="row" style={{ marginTop: 6 }}>
        <span className="tag"><span style={{ color: 'var(--amber)' }}>―</span> temperature (simulated with all rules)</span>
        <span className="tag"><span style={{ color: 'var(--blue)' }}>┄</span> target set by rules</span>
        <span className="tag"><span style={{ color: 'var(--green)' }}>▬</span> heating</span>
        <span className="tag"><span style={{ color: 'var(--blue)' }}>▬</span> optimizer window</span>
        <span className="tag"><span style={{ color: 'var(--blue)' }}>💧</span> scheduled draw</span>
        <span className="tag"><span style={{ color: 'var(--amber)' }}>💧</span> manual demo draw</span>
        <span className="tag">◆ rule firing</span>
        <span className="tag"><span style={{ color: 'var(--dim)' }}>▒</span> price band</span>
      </div>
      {!day.thermal && (
        <div className="dim" style={{ marginTop: 4 }}>
          Price bands and scheduled rule firings for this day (temperature curve is available for boiler/heater).
        </div>
      )}
    </div>
  )
}

/* ---------- демо-забори води (що-якщо на графіку бойлера) ----------
   Це ОВЕРЕЙД ГРАФІКА, не реальні лічильники: доданий забір одразу
   змінює симуляовану криву t°C, щоб показати поведінку температури.
   Розкладені забори (scheduled) — демо-розклад попиту DEMAND_SCHEDULE:
   будні душ 07:20 · 40 л + посуд 19:45 · 15 л, вихідні 09:15 — ті самі
   якорі, проти яких оптимізатор планує нагрів. */

function DemoDrawsPanel({ deviceId, demo, canControl, onChanged }: {
  deviceId: string
  demo: { min: number; liters: number }[]
  canControl: boolean
  onChanged: () => void
}) {
  const [time, setTime] = useState('17:30')
  const [liters, setLiters] = useState(40)
  const [err, setErr] = useState<string | null>(null)
  const hhmm = (min: number) => `${pad(Math.floor(min / 60) % 24)}:${pad(min % 60)}`
  const parse = (s: string): number => {
    const [h, m] = s.split(':').map(Number)
    return (h || 0) * 60 + (m || 0)
  }
  const save = async (items: { time: string; liters: number }[]) => {
    setErr(null)
    try { await api.post(`/devices/${deviceId}/demo-draws`, { items }); onChanged() }
    catch (e: any) {
      setErr(englishError(e?.data?.detail ?? e?.message, 'Unable to save demo draws.'))
    }
  }
  if (!canControl) {
    return <div className="dim" style={{ marginTop: 8 }}>
      Demo draws need <code>control</code> permission on this device.
    </div>
  }
  return (
    <div style={{ marginTop: 10, borderTop: '1px solid var(--line)', paddingTop: 8 }}>
      <div className="row">
        <b style={{ fontSize: 13 }}>DEMO WATER DRAWS</b>
        <span className="dim">
          what-if only (chart overlay, meters untouched) · scheduled draws follow the demo demand schedule
          (weekdays shower 07:20 · 40 L, dishes 19:45 · 15 L; weekends 09:15)
        </span>
      </div>
      <div className="row" style={{ marginTop: 6 }}>
        <input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
        <input type="number" min={1} max={500} value={liters} style={{ width: 70 }}
               onChange={(e) => setLiters(Number(e.target.value))} />
        <span className="dim">L</span>
        <button className="btn ghost tiny"
                disabled={!time || !(liters > 0)}
                onClick={() => save([...demo.map((d) => ({ time: hhmm(d.min), liters: d.liters })),
                                     { time, liters }])}>
          + Add draw
        </button>
        {demo.map((d, i) => (
          <span key={i} className="chip on" style={{ cursor: 'pointer' }}
                title="Remove this demo draw"
                onClick={() => save(demo.filter((_, j) => j !== i)
                  .map((x) => ({ time: hhmm(x.min), liters: x.liters })))}>
            💧 {hhmm(d.min)} · {Math.round(d.liters)} L ✕
          </span>
        ))}
        {demo.length > 0 && (
          <button className="btn ghost tiny"
                  onClick={async () => {
                    setErr(null)
                    try { await api.del(`/devices/${deviceId}/demo-draws`); onChanged() }
                    catch (e: any) { setErr(englishError(e?.data?.detail ?? e?.message, 'Unable to clear.')) }
                  }}>
            Clear all
          </button>
        )}
      </div>
      {err && <div className="devcard-err">✗ {err}</div>}
    </div>
  )
}

/* ---------- rule card (клік → діалог редагування на цій сторінці) ---------- */

function RuleItem({ r, self, devices, editable, onEdit }: {
  r: RuleCard; self: string
  devices: ReturnType<typeof deviceEntries>
  editable: boolean
  onEdit: () => void
}) {
  const actLine = (r.actions ?? []).map((a) => actionHuman(devices, a)).join(' → ')
  return (
    <div className="card dp-rule"
         style={{ background: 'var(--bg-2)', cursor: editable ? 'pointer' : 'default' }}
         onClick={() => editable && onEdit()}
         title={editable ? 'Edit this rule' : 'Editing requires create_rule permission'}>
      <div className="row">
        <b>{englishText(r.name)}</b>
        <span className={`tag ${r.type}`}>{r.type}</span>
        <span className="tag origin">{ORIGIN_LABELS[r.origin] ?? r.origin}</span>
        {!r.is_active && <span className="tag">inactive</span>}
        {r.validity?.date && <span className="tag">only {r.validity.date}</span>}
        <span className="grow" />
        {editable && (
          <button className="btn ghost tiny"
                  onClick={(e) => { e.stopPropagation(); onEdit() }}>✎ Edit</button>
        )}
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
