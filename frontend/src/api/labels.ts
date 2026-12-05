// Людські лейбли для сирих ідентифікаторів дому: heater_living.set_mode(mode=off)
// → «Living Room Heater → Mode: Off». Єдине джерело для Rules, Chat, Habits,
// Calendar, Moods і DeviceCard. Лейбли англійською (консистентно з i18n.ts);
// невідомі дії/значення повертаються як є — новий тип девайса не ламає рендер
// (правило 4 AGENTS.md: UI не розширюється під типи, словники спільні).
import { DeviceDto, RoomDto, RoomsSnap } from './client'
import { englishText } from '../i18n'

export type DeviceEntry = { dev: DeviceDto; room: RoomDto }

// ── словники ──────────────────────────────────────────────────────

// дії (спільні для всіх типів девайсів)
export const ACTION_LABELS: Record<string, string> = {
  turn_on: 'Turn on', turn_off: 'Turn off',
  set_mode: 'Mode', set_target: 'Target °C',
  set_standby_target: 'Standby °C', set_usage_target: 'Usage °C',
  set_color: 'Color', set_brightness: 'Brightness',
  brew: 'Brew', start_wash: 'Start wash',
  lock: 'Lock', unlock: 'Unlock',
  play_music: 'Play music', play_movie: 'Play movie',
  play: 'Play', stop: 'Stop', pause: 'Pause', set_volume: 'Volume',
  charge: 'Charge', discharge: 'Discharge', idle: 'Idle',
  reset: 'Reset',
}

// значення enum-полів стану і параметрів дій
export const VALUE_LABELS: Record<string, string> = {
  on: 'On', off: 'Off', eco: 'Eco', boost: 'Boost',
  charge: 'Charge', discharge: 'Discharge', idle: 'Idle',
  home: 'Home', away: 'Away', motion: 'Motion', clear: 'Clear',
  locked: 'Locked', unlocked: 'Unlocked', closed: 'Closed', open: 'Open',
  espresso: 'Espresso', cappuccino: 'Cappuccino', latte: 'Latte',
  cacao: 'Cocoa', tea: 'Tea',
  warm_gold: 'Warm gold', candle: 'Candle', white: 'White', red: 'Red',
  green: 'Green', blue: 'Blue', purple: 'Purple', pink: 'Pink',
  orange: 'Orange', teal: 'Teal',
}

// типи девайсів (спільні: Devices, Plan — тултіпи; новий тип → fallback t)
export const TYPE_LABELS: Record<string, string> = {
  boiler: 'Boiler', heater: 'Heater', light: 'Light', smart_plug: 'Smart plug',
  coffee: 'Coffee maker', washer: 'Washer', speaker: 'Speaker', tv: 'TV',
  smart_lock: 'Smart lock', motion_sensor: 'Motion sensor',
  presence_sensor: 'Presence sensor', window_sensor: 'Window sensor',
  temp_sensor: 'Temperature sensor', energy_meter: 'Energy meter',
  water_meter: 'Water meter', battery: 'Battery',
}

// ключі параметрів дій
export const PARAM_LABELS: Record<string, string> = {
  mode: 'Mode', target_c: 'Target °C', drink: 'Drink', minutes: 'Minutes',
  program_minutes: 'Program', color: 'Color', brightness: 'Brightness',
  volume: 'Volume', track: 'Track', title: 'Title',
}

// підказки «що робить дія» — термо-дефолти E2 плутають користувачів
export const ACTION_HINTS: Record<string, string> = {
  set_target: 'Working target — the device heats toward this temperature right now',
  set_standby_target:
    'Standby target — resting temperature kept between uses (overnight eco). Changing it does NOT start heating; rules return here after use',
  set_usage_target:
    'Usage target — temperature wanted at the demand moment (e.g. a shower). AI rules raise the working target to this before demand, then return to standby',
  set_mode: 'Operating mode: eco (slow/cheap), boost (fast), off',
  turn_on: 'Power on', turn_off: 'Power off',
  brew: 'Brew a drink', start_wash: 'Start a wash cycle',
  lock: 'Lock the door', unlock: 'Unlock the door (needs unlock permission)',
  charge: 'Charge the battery (cheap window)',
  discharge: 'Discharge the battery into the evening peak',
  idle: 'Do nothing (idle)',
}

export function actionLabel(name: string): string {
  return ACTION_LABELS[name] ?? name
}

export function valueLabel(v: unknown): string {
  if (v == null || v === '') return '—'
  const s = String(v)
  return VALUE_LABELS[s] ?? s
}

export function paramLabel(key: string): string {
  return PARAM_LABELS[key] ?? key
}

// ── девайси ───────────────────────────────────────────────────────

// плоский список { dev, room } зі снапшота /rooms (одинаковий у всіх сторінок)
export function deviceEntries(snap: RoomsSnap | undefined): DeviceEntry[] {
  return (snap?.rooms ?? []).flatMap((r) => r.devices.map((d) => ({ dev: d, room: r })))
}

// імʼя девайса: назва з БД через i18n («Обігрівач (вітальня)» → «Living Room
// Heater»), інакше — сирий id (девайс зник або ще не в снапшоті)
export function deviceName(devices: DeviceEntry[] | undefined, id: string): string {
  const e = (devices ?? []).find((x) => x.dev.id === id)
  return e?.dev?.name ? englishText(e.dev.name) : id
}

export function deviceType(devices: DeviceEntry[] | undefined, id: string): string {
  return (devices ?? []).find((x) => x.dev.id === id)?.dev.type ?? ''
}

// лейбл поля стану з маніфеста (label є не всюди — фолбек на сирий ключ)
export function fieldLabel(manifest: any, field: string): string {
  return manifest?.state?.[field]?.label ?? field
}

// ── людські рядки дій ─────────────────────────────────────────────

// одна дія: «Living Room Heater → Mode: Off»
export function actionHuman(devices: DeviceEntry[] | undefined,
                            a: { device?: string; action?: string; params?: Record<string, unknown> } | null | undefined): string {
  const params = Object.entries(a?.params ?? {})
    .map(([k, v]) => `${paramLabel(k)}: ${valueLabel(v)}`)
    .join(', ')
  return `${deviceName(devices, a?.device ?? '')} → ${actionLabel(a?.action ?? '')}` +
    (params ? `: ${params}` : '')
}

// перелік дій правила: «… → …»
export function actionsHuman(devices: DeviceEntry[] | undefined,
                             actions: { device: string; action: string; params?: Record<string, unknown> }[] | null | undefined): string {
  return (actions ?? []).map((a) => actionHuman(devices, a)).join(' → ')
}

// аргументи tool_call у чат-логі: device_id → імʼя, action → лейбл,
// params → лейбли значень; інші ключі — як є (JSON для вкладених обʼєктів)
export function toolArgsHuman(devices: DeviceEntry[] | undefined, args: unknown): string {
  if (!args || typeof args !== 'object') return JSON.stringify(args) ?? ''
  if (Array.isArray(args)) return JSON.stringify(args)
  return Object.entries(args as Record<string, unknown>).map(([k, v]) => {
    if ((k === 'device_id' || k === 'device') && typeof v === 'string')
      return `${paramLabel(k)}: ${deviceName(devices, v)}`
    if (k === 'action' && typeof v === 'string') return `action: ${actionLabel(v)}`
    if (k === 'params' && v && typeof v === 'object')
      return `params: ${Object.entries(v as Record<string, unknown>)
        .map(([pk, pv]) => `${paramLabel(pk)}: ${valueLabel(pv)}`).join(', ')}`
    if (v && typeof v === 'object') return `${k}: ${JSON.stringify(v)}`
    return `${k}: ${valueLabel(v)}`
  }).join(', ')
}
