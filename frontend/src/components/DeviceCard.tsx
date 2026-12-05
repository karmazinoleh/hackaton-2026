// DeviceCard (A3): картка девайса, повністю згенерована з маніфесту типу.
// Новий тип = файл у backend/app/devices/ + рядок у seed -> з'являється тут
// БЕЗ правок фронтенду: кнопки з actions, значення зі state-схеми.
import { useState } from 'react'
import { api, DeviceDto } from '../api/client'
import PixelIcon from './PixelIcon'

export interface FieldSchema {
  type?: string
  values?: (string | number)[]
  min?: number
  max?: number
  default?: number | string
  readonly?: boolean
  label?: string
}

export interface ActionSchema {
  params?: Record<string, FieldSchema>
  requires?: string
}

export interface Manifest {
  type: string
  display?: string
  sensitive?: boolean
  state: Record<string, FieldSchema>
  actions: Record<string, ActionSchema>
  telemetry?: string[]
}

// Люди́дські підписи дій (fallback — сире ім'я)
const ACTION_LABELS: Record<string, string> = {
  turn_on: 'Увімк', turn_off: 'Вимк', brew: 'Кава',
  lock: 'Замкнути', unlock: 'Відімкнути',
  set_mode: 'Режим', set_target: 'Ціль',
  set_brightness: 'Яскравість', set_channel: 'Канал', set_volume: 'Гучність',
  start_wash: 'Запустити', start_cleaning: 'Прибрати', dock: 'На базу',
  open: 'Відкрити', close: 'Закрити',
  open_door: 'Відкрити', close_door: 'Закрити',
  mark_home: 'Я вдома', mark_away: 'Мене нема',
  trigger: 'Рух!', reset: 'Скинути',
  set_position: 'Позиція', refill: 'Долити воду',
}

// Люди́дські значення enum-ів
const VALUE_LABELS: Record<string, string> = {
  on: 'увімк', off: 'вимк',
  locked: 'замкнено', unlocked: 'відкрито',
  closed: 'закрито', open: 'відкрито',
  motion: 'рух', clear: 'тихо',
  home: 'вдома', away: 'нема вдома',
  docked: 'на базі', cleaning: 'прибирає', returning: 'повертається',
  news: 'новини', sport: 'спорт', movie: 'кіно', music: 'музика',
  cool: 'охолодження', fan: 'вентиляція', idle: 'очікує',
  charge: 'заряд', discharge: 'розряд',
}

export function formatValue(key: string, schema: FieldSchema | undefined, v: unknown):
  { text: string; cls?: string } {
  if (v === null || v === undefined || v === '') return { text: '—', cls: 'off' }
  if (typeof v === 'boolean')
    return { text: v ? 'так' : 'ні', cls: v ? 'on' : 'off' }
  const k = key.toLowerCase()
  if (schema?.values || (typeof v === 'string' && schema?.type === 'enum')) {
    const s = String(v)
    if (k === 'power') return { text: VALUE_LABELS[s] ?? s, cls: s === 'on' ? 'on' : 'off' }
    if (k === 'lock' || k === 'door')
      return { text: VALUE_LABELS[s] ?? s, cls: s === 'locked' || s === 'closed' ? 'on' : 'off' }
    if (k === 'state' || k === 'presence')
      return { text: VALUE_LABELS[s] ?? s, cls: s === 'motion' || s === 'home' || s === 'cleaning' ? 'on' : 'off' }
    return { text: VALUE_LABELS[s] ?? s }
  }
  if (typeof v === 'number') {
    if (k.endsWith('_c') || k.includes('temp')) return { text: `${Math.round(v)} °C` }
    if (k.endsWith('_w')) return { text: `${Math.round(v)} Вт` }
    if (k.endsWith('_kwh')) return { text: `${v.toFixed(2)} кВт·год` }
    if (k.endsWith('_pct') || k.includes('humidity') || k === 'volume' || k === 'brightness')
      return { text: `${Math.round(v)} %` }
    if (k.endsWith('_ppm')) return { text: `${Math.round(v)} ppm` }
    if (k.endsWith('_liters')) return { text: `${Math.round(v)} л` }
    if (k === 'minutes_left') return { text: v > 0 ? `≈ ${Math.ceil(v)} хв` : '—' }
    return { text: String(Math.round(v * 100) / 100) }
  }
  const s = String(v)
  if (/^\d{4}-\d{2}-\d{2}T/.test(s)) return { text: s.slice(11, 16) }  // час події
  return { text: s.length > 24 ? s.slice(0, 24) + '…' : s }
}

// Клієнтська перевірка параметрів за схемою (сервер перевірить ще раз)
function validateParams(schema: Record<string, FieldSchema>, values: Record<string, unknown>): string | null {
  for (const [k, sch] of Object.entries(schema)) {
    const v = values[k]
    if (typeof v === 'number') {
      if (sch.min !== undefined && v < sch.min) return `${k}: мінімум ${sch.min}`
      if (sch.max !== undefined && v > sch.max) return `${k}: максимум ${sch.max}`
    }
    if (sch.values && !sch.values.includes(v as never))
      return `${k}: дозволено [${sch.values.join(', ')}]`
  }
  return null
}

// Кнопка дії: без параметрів — звичайна; enum — segmented; число — інпут+OK.
// (експорт: використовується також у dev-панелі керування девайсами)
export function ActionCtl({ name, spec, state, act }: {
  name: string
  spec: ActionSchema
  state: Record<string, unknown>
  act: (action: string, params?: Record<string, unknown>) => Promise<void>
}) {
  const params = spec.params ?? {}
  const keys = Object.keys(params)
  const label = ACTION_LABELS[name] ?? name
  const lock = spec.requires && spec.requires !== 'control' ? '🔐 ' : ''

  const [values, setValues] = useState<Record<string, number | string>>(() => {
    const init: Record<string, number | string> = {}
    for (const [k, sch] of Object.entries(params)) {
      const cur = state[k]
      init[k] = (typeof cur === 'number' || typeof cur === 'string') && cur !== '' ? cur
        : (sch.default as number | string) ?? sch.min ?? 0
    }
    return init
  })
  const [err, setErr] = useState<string | null>(null)

  if (keys.length === 0)
    return <button onClick={() => act(name)}>{lock}{label}</button>

  const [only] = keys
  const sch = params[only]

  // одна дія-параметр enum: segmented (активне значення підсвічено станом)
  if (keys.length === 1 && sch.values) {
    const cur = state[only]
    return (
      <span className="seg">
        {sch.values.map((v) => (
          <button key={String(v)}
            className={cur === v ? 'active' : ''}
            onClick={() => act(name, { [only]: v })}>
            {VALUE_LABELS[String(v)] ?? String(v)}
          </button>
        ))}
      </span>
    )
  }

  // число або кілька параметрів: міні-форма
  const run = () => {
    const clean: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(values)) clean[k] = typeof v === 'number' ? v : Number(v)
    const e = validateParams(params, clean)
    if (e) { setErr(e); return }
    setErr(null)
    act(name, clean)
  }

  return (
    <span className="act-form">
      {keys.map((k) => (
        <input key={k} type="number"
          value={values[k] as number}
          min={params[k].min} max={params[k].max}
          onChange={(e) => setValues((s) => ({ ...s, [k]: Number(e.target.value) }))} />
      ))}
      <button onClick={run}>{lock}{label}</button>
      {err && <span className="dev-err">{err}</span>}
    </span>
  )
}

export default function DeviceCard({ device, manifest }: { device: DeviceDto; manifest?: Manifest }) {
  const [err, setErr] = useState<string | null>(null)
  const act = (action: string, params: Record<string, unknown> = {}) =>
    api.post(`/devices/${device.id}/action`, { action, params })
      .then(() => setErr(null))
      .catch((e) => setErr(String(e.data?.detail ?? e.message)))

  if (!manifest) {
    return (
      <div className="dev">
        <div className="name">{device.name}</div>
        <div className="val">{JSON.stringify(device.state).slice(0, 40)}</div>
      </div>
    )
  }

  const stateFields = Object.entries(manifest.state ?? {}).slice(0, 6)

  return (
    <div className="dev">
      <div className="name">
        <PixelIcon type={device.type} />
        <span>{device.name}</span>
        <span className="badge">{manifest.display}</span>
      </div>
      <div className="dev-state">
        {stateFields.map(([key, sch]) => {
          const { text, cls } = formatValue(key, sch, device.state?.[key])
          return (
            <div key={key} className="vline">
              {sch.label && <span className="vlabel">{sch.label}</span>}
              <span className={cls ?? ''}>{text}</span>
            </div>
          )
        })}
      </div>
      <div className="dev-actions">
        {Object.entries(manifest.actions ?? {}).map(([name, spec]) => (
          <ActionCtl key={name} name={name} spec={spec} state={device.state ?? {}} act={act} />
        ))}
      </div>
      {err && <div className="dev-err">{err}</div>}
    </div>
  )
}
