// Людські лейбли для сирих ідентифікаторів дому: heater_living.set_mode(mode=off)
// → «Living Room Heater → Mode: Off». Єдине джерело для Rules, Chat, Habits,
// Calendar, Moods і DeviceCard. Лейбли англійською (консистентно з i18n.ts);
// невідомі дії/значення повертаються як є — новий тип девайса не ламає рендер
// (правило 4 AGENTS.md: UI не розширюється під типи, словники спільні).
import { DeviceDto, RoomDto, RoomsSnap } from './client'
import { englishText } from '../i18n'

export type DeviceEntry = { dev: DeviceDto; room: RoomDto }

// ── словники ──────────────────────────────────────────────────────

// дії (спільні для всіх типів девайсів). R8 словник бойлера: без термінів
// target/standby/usage — «Keep warm» (між використаннями) / «Ready to use»
// (на момент душу/посуду); внутрішні імена лишаються тільки в API/валідаторі
export const ACTION_LABELS: Record<string, string> = {
  turn_on: 'Turn on', turn_off: 'Turn off',
  set_mode: 'Mode', set_target: 'Target °C',
  set_standby_target: 'Keep warm °C', set_usage_target: 'Ready to use °C',
  set_color: 'Color', set_brightness: 'Brightness',
  brew: 'Brew', start_wash: 'Start wash',
  lock: 'Lock', unlock: 'Unlock',
  play_music: 'Play music', play_movie: 'Play movie',
  play: 'Play', stop: 'Stop', pause: 'Pause', set_volume: 'Volume',
  charge: 'Charge', discharge: 'Discharge', idle: 'Idle',
  reset: 'Reset',
  // A8/A9: розумне вікно, ручні тригери сенсорів, лічильники
  open: 'Open', close: 'Close',
  // A8: двері холодильника
  door_open: 'Open door', door_close: 'Close door',
  mark_home: 'I am home', mark_away: 'I am away',
  trigger: 'Motion!',
}

// термо-виняток за типом девайса: у бойлера set_target — це «нагріти зараз»,
// а не абстрактна «цільова температура» (в обігрівача — звичайний Target °C)
const TYPE_ACTION_LABELS: Record<string, Record<string, string>> = {
  boiler: { set_target: 'Heat water to °C' },
}

// значення enum-полів стану і параметрів дій
export const VALUE_LABELS: Record<string, string> = {
  on: 'On', off: 'Off', eco: 'Eco', boost: 'Boost', normal: 'Normal',
  vacation: 'Vacation',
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
  smart_fridge: 'Smart fridge',
  // A3 plugin types
  thermostat: 'Thermostat', ac: 'Air conditioner',
  floor_heating: 'Underfloor heating', kettle: 'Kettle',
  robot_vacuum: 'Robot vacuum', humidifier: 'Humidifier',
  dishwasher: 'Dishwasher', curtain: 'Curtains',
  garage_door: 'Garage door', humidity_sensor: 'Humidity sensor',
  air_quality_sensor: 'Air quality sensor',
}

// ключі параметрів дій
export const PARAM_LABELS: Record<string, string> = {
  mode: 'Mode', target_c: 'Target °C', drink: 'Drink', minutes: 'Minutes',
  program_minutes: 'Program', color: 'Color', brightness: 'Brightness',
  volume: 'Volume', track: 'Track', title: 'Title',
}

// підказки «що робить дія» — людським словником R8, без internal-термінів
export const ACTION_HINTS: Record<string, string> = {
  set_target: 'Starts heating right now toward this temperature; the water needs time to warm up',
  set_standby_target:
    'Keep warm — the resting temperature held between uses. Changing it does NOT start heating; rules return here after use',
  set_usage_target:
    'Ready to use — the temperature wanted at the demand moment (shower, dishes). Heating rules raise the water to this before demand, then return to keep-warm',
  set_mode: 'Operating mode: eco (slow/cheap), boost (fast), off',
  turn_on: 'Power on', turn_off: 'Power off',
  brew: 'Brew a drink', start_wash: 'Start a wash cycle',
  lock: 'Lock the door', unlock: 'Unlock the door (needs unlock permission)',
  charge: 'Charge the battery (cheap window)',
  discharge: 'Discharge the battery into the evening peak',
  idle: 'Do nothing (idle)',
}

export function actionLabel(name: string, devType?: string): string {
  const byType = devType ? TYPE_ACTION_LABELS[devType]?.[name] : undefined
  return byType ?? ACTION_LABELS[name] ?? name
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

// одна дія: «Living Room Heater → Mode: Off» (тип девайса впливає на лейбл:
// у бойлера set_target — «Heat water to 65°C», а не абстрактний «Target °C»)
export function actionHuman(devices: DeviceEntry[] | undefined,
                            a: { device?: string; action?: string; params?: Record<string, unknown> } | null | undefined): string {
  const type = deviceType(devices, a?.device ?? '')
  const isBoilerHeat = type === 'boiler' && a?.action === 'set_target'
  const params = Object.entries(a?.params ?? {})
    .map(([k, v]) => isBoilerHeat
      ? `${valueLabel(v)}°C`
      : `${paramLabel(k)}: ${valueLabel(v)}`)
    .join(', ')
  const label = isBoilerHeat ? 'Heat water to' : actionLabel(a?.action ?? '', type)
  return `${deviceName(devices, a?.device ?? '')} → ${label}` +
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

// ── R14 подвійний запобіжник ─────────────────────────────────────

// У тексті з бекенду (fallback-звича, підсумки дня, LLM) просочилось
// «light_bathroom.turn_off» → проганяємо через словники: «Bathroom Light →
// Turn off». Замінюємо ЛИШЕ пари id.action, де id — відомий девайс зі
// снапшота: дати/числа/дроби (5.2) не чіпаються.
export function humanizeDeviceActionText(text: string | null | undefined,
                                         devices: DeviceEntry[] | undefined): string {
  const s = text ?? ''
  if (!s) return s
  const byId = new Map((devices ?? []).map(({ dev }) => [dev.id, dev]))
  return s.replace(/([a-z0-9_]+)\.([a-z_]+)/g, (m, id: string, action: string) => {
    const dev = byId.get(id)
    if (!dev) return m
    return `${deviceName(devices, id)} → ${actionLabel(action)}`
  })
}
