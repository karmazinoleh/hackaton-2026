import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, can, DeviceDto, MeDto } from '../api/client'
import { actionLabel, valueLabel, ACTION_HINTS } from '../api/labels'
import { Pix, pixForType } from '../pix'
import { englishError, englishText } from '../i18n'

// ── стан девайса: кольори та короткий підпис ──────────────────────
// Правила «увімкненості» — за типом (фізика сенсорів/девайсів стабільна,
// маніфести її не описують). Новий тип без правила → консервативний off.

export function deviceIsOn(d: DeviceDto): boolean {
  const s: any = d.state ?? {}
  if (typeof s.power === 'string') return s.power === 'on'
  if (s.brewing || s.running) return true
  switch (d.type) {
    case 'boiler': case 'heater': return !!s.mode && s.mode !== 'off'
    case 'battery': return !!s.mode && s.mode !== 'idle'
    case 'presence_sensor': return s.presence === 'home'
    case 'motion_sensor': return s.state === 'motion'
    case 'window_sensor': return !!s.open
    case 'smart_lock': return s.lock !== 'unlocked'   // замкнено = норма
    default: return false
  }
}

export function deviceStateText(d: DeviceDto): string {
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
    case 'light':
      return s.power === 'on'
        ? `On${s.color ? ' · ' + valueLabel(s.color) : ''}${s.brightness != null ? ' · ' + s.brightness + '%' : ''}`
        : 'Off'
    case 'smart_plug':
      return s.power === 'on' ? `On · ${s.load_w ?? '?'} W` : 'Off'
    case 'coffee':
      return s.brewing ? `Brewing: ${englishText(s.current ?? s.drink ?? '—')}` : `Ready · ${englishText(s.last_drink ?? '—')}`
    case 'washer':
      return s.running ? `Washing · ${s.minutes_left ?? '?'} min left` : 'Idle'
    case 'speaker':
      return s.power === 'on' ? `${englishText(s.track ?? 'Playing')} · ${s.volume ?? '?'}%` : 'Off'
    case 'tv':
      return s.power === 'on' ? `${englishText(s.movie ?? 'Media')}` : 'Off'
    case 'motion_sensor':
      return s.state === 'motion' ? 'Motion detected' : 'Clear'
    case 'presence_sensor':
      return s.presence === 'home' ? 'Home' : 'Away'
    case 'window_sensor':
      return s.open ? 'OPEN' : 'Closed'
    case 'smart_fridge': {
      const mode = s.mode ? ` · ${valueLabel(s.mode)}` : ''
      const door = s.door === 'open' ? ' · door OPEN' : ''
      if (s.power !== 'on') return `${r(s.temp_c ?? 0)}°C · off`
      return `${r(s.temp_c ?? 0)}°C → ${r(s.target_c ?? 0)}°C${mode}${door}`
    }
    case 'temp_sensor':
      return `${r(s.temp_c ?? 0)}°C`
    case 'smart_lock':
      return s.lock === 'locked' ? 'Locked' : 'UNLOCKED'
    case 'energy_meter':
      return `${r(s.total_kwh ?? 0)} kWh · ${s.current_w ?? 0} W`
    case 'water_meter':
      return `${Math.round(s.total_liters ?? 0)} L · ${s.current_lpm ?? 0} L/min`
    case 'battery':
      return `${Math.round((s.charge_pct ?? 0))}% · ${valueLabel(s.mode ?? 'idle')}`
    default: {
      // fallback для майбутніх типів: перші 2 примітивні поля
      const parts = Object.entries(s).filter(([, v]) =>
        ['string', 'number', 'boolean'].includes(typeof v)).slice(0, 2)
      return parts.map(([k, v]) => `${k}=${String(v).slice(0, 12)}`).join(' · ') || '—'
    }
  }
}

// ── рендер дій З МАНІФЕСТА (A3: новий тип = 0 правок фронтенду) ──
// лейбли дій/значень — зі спільного словника api/labels.ts

export function DeviceActions({ dev, roomId, me, compact = false }:
  { dev: DeviceDto; roomId?: number; me?: MeDto; compact?: boolean }) {
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  // локальні значення параметрів дій (для багатопараметрових: brew = drink + minutes)
  const [vals, setVals] = useState<Record<string, Record<string, unknown>>>({})
  const actions = dev.actions ?? {}
  const s: any = dev.state ?? {}

  const run = async (action: string, params: Record<string, unknown>) => {
    setErr(null)
    setBusy(action)
    try {
      // стан прийде точково по WS (device_state) — кеш ['rooms'] патчиться
      await api.post(`/devices/${dev.id}/action`, { action, params })
    } catch (e: any) {
      setErr(englishError(e?.data?.detail ?? e?.message, 'Unable to control this device.'))
    } finally {
      setBusy(null)
    }
  }

  // параметри до відправки: локальні значення → дефолти маніфеста → стан
  const filledParams = (action: string, patch: Record<string, unknown>) => {
    const spec = ((actions[action] as any)?.params ?? {}) as Record<string, any>
    const base: Record<string, unknown> = {}
    for (const k of Object.keys(spec)) {
      const p = spec[k]
      base[k] = vals[action]?.[k] ?? p.default ?? s[k] ??
        (p.type === 'number' ? (p.min ?? 0) : p.values?.[0])
    }
    return { ...base, ...patch }
  }

  const rows: React.ReactNode[] = []
  for (const [name, spec] of Object.entries(actions)) {
    const need = (spec as any)?.requires ?? 'control'
    const allowed = can(me, `device:${dev.id}`, need, roomId)
    const params = ((spec as any)?.params ?? {}) as Record<string, any>
    const keys = Object.keys(params)
    const disabled = !allowed || busy === name

    if (keys.length === 0) {
      // turn_on/turn_off підсвічуються активним станом
      const active = name === 'turn_on' ? s.power === 'on'
        : name === 'turn_off' ? s.power === 'off' : false
      rows.push(
        <button key={name} disabled={disabled}
          className={`act-btn${active ? ' is-active' : ''}${need !== 'control' ? ' sensitive' : ''}${!allowed ? ' no-perm' : ''}`}
          title={ACTION_HINTS[name] ?? (allowed ? '' : `Permission required: ${need}`)}
          onClick={() => run(name, {})}>
          {actionLabel(name)}
        </button>)
      continue
    }

    // параметрична дія: ОКРЕМИЙ контрол на кожен параметр (brew → напій + хвилини)
    const controls: React.ReactNode[] = keys.flatMap((k) => {
      const p = params[k]
      if (p?.type === 'enum') {
        const values: string[] = p.values ?? []
        const cur = String(vals[name]?.[k] ?? s[k] ?? p.default ?? values[0] ?? '')
        if (values.length <= 6) {
          return values.map((v) => (
            <button key={name + k + v} disabled={disabled}
              className={`act-btn${v === cur ? ' is-active' : ''}${need !== 'control' ? ' sensitive' : ''}${!allowed ? ' no-perm' : ''}`}
              onClick={() => {
                setVals((o) => ({ ...o, [name]: { ...o[name], [k]: v } }))
                run(name, filledParams(name, { [k]: v }))
              }}>
              {valueLabel(v)}
            </button>))
        }
        return [(
          <select key={name + k} disabled={disabled} value={cur}
            onChange={(e) => {
              setVals((o) => ({ ...o, [name]: { ...o[name], [k]: e.target.value } }))
              run(name, filledParams(name, { [k]: e.target.value }))
            }}>
            {values.map((v) => <option key={v} value={v}>{valueLabel(v)}</option>)}
          </select>)]
      }
      if (p?.type === 'number') {
        const cur = Number(vals[name]?.[k] ?? s[k] ?? p.default ?? p.min ?? 0)
        return [(
          <span key={name + k} className="act-row">
            <input className="target-in" type="number"
              min={p.min} max={p.max} defaultValue={cur}
              onKeyDown={(e) => e.key === 'Enter' &&
                (e.target as HTMLInputElement).blur()}
              onBlur={(e) => {
                const v = Number(e.target.value)
                if (v === cur) return
                setVals((o) => ({ ...o, [name]: { ...o[name], [k]: v } }))
                run(name, filledParams(name, { [k]: v }))
              }} />
            {!compact && <span className="dim">[{p.min}–{p.max}]</span>}
          </span>)]
      }
      return []   // bool/string-параметри в маніфестах девайсів поки не зустрічаються
    })

    // дії-дефолти (ui_readonly): показуємо поточне значення читабельним чипом,
    // редагування — через правила/чат (зміна дефолту не гріє девайс)
    if ((spec as any)?.ui_readonly) {
      const stateKey = name.replace(/^set_/, '') + '_c'
      const cur = s[stateKey] ?? s[keys[0]]
      rows.push(
        <span key={name} className="tag" style={{ cursor: 'help' }}
              title={ACTION_HINTS[name] ?? ''}>
          {actionLabel(name)}: {valueLabel(cur)}
        </span>)
      continue
    }

    rows.push(
      <span key={name} className="act-row" title={ACTION_HINTS[name] ?? ''}>
        {!compact && <span className="act-lbl">{actionLabel(name)}:</span>}
        {controls}
      </span>)
  }

  return (
    <div className="devcard-actions">
      <div className="act-row">{rows}</div>
      {err && <div className="devcard-err">✗ {err}</div>}
    </div>
  )
}

export function DeviceCard({ dev, roomId, me }:
  { dev: DeviceDto; roomId?: number; me?: MeDto }) {
  const on = deviceIsOn(dev)
  const nav = useNavigate()
  return (
    <div className={`devcard devlink${on ? ' is-on' : ''}`}
         title="Open device page: events and planned work"
         onClick={() => nav(`/devices/${dev.id}`)}>
      <div className="devcard-head">
        <Pix name={pixForType(dev.type)} state={on ? 'on' : 'off'} size={18} />
      <b title={dev.id}>{englishText(dev.name)}</b>
      </div>
      <div className="devcard-state">
        <span className={on ? 'on' : 'off'}>{deviceStateText(dev)}</span>
      </div>
      <div className="devcard-actions-wrap" onClick={(e) => e.stopPropagation()}>
        <DeviceActions dev={dev} roomId={roomId} me={me} />
      </div>
    </div>
  )
}
