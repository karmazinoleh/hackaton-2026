import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, RoomDto, DeviceDto } from '../api/client'
import { useHomeWs } from '../api/ws'

// Dashboard фундаменту: живі девайси (WS), TimeMachine, QuickPrompt арбітра.
export default function Dashboard() {
  const [rooms, setRooms] = useState<RoomDto[]>([])
  const [prompt, setPrompt] = useState<any | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  // ФІКС: queryFn мусить повертати дані (react-query ругався «Query data cannot
  // be undefined» на ключ ['rooms']); навколо локального стану — без змін логіки
  const load = () => api.get('/rooms').then((d: { rooms: RoomDto[] }) => {
    setRooms(d.rooms)
    return d
  })
  useQuery({ queryKey: ['rooms'], queryFn: load })

  useHomeWs((m) => {
    if (m.type === 'device_state' || m.type === 'snapshot') load()
    if (m.type === 'tick') load() // тротлить через refetch — для хакатону ок
    if (m.type === 'quick_prompt') setPrompt(m.data)
    if (m.type === 'savings') setSaved(`${m.data.explanation}`)
  })

  const act = (dev: DeviceDto, action: string) =>
    api.post(`/devices/${dev.id}/action`, { action, params: {} }).catch((e) =>
      alert(e.data?.detail ?? e.message))

  // E2: дефолти бойлера — зміна НЕ гріє одразу (set_standby/usage_target
  // лише запамʼятовуються: для стану спокою та нових правил ШІ)
  const devAction = (dev: DeviceDto, action: string, params: unknown) =>
    api.post(`/devices/${dev.id}/action`, { action, params })
      .catch((e) => alert(e.data?.detail ?? e.message))

  const answer = async (value: string) => {
    if (!prompt) return
    await api.post(`/chat/prompts/${prompt.id}/answer`, { answer: value })
    setPrompt(null)
  }

  return (
    <div>
      <TimeMachine />

      {saved && <div className="banner">💰 {saved}</div>}

      {prompt && (
        <div className="prompt">
          <b>🤖 Арбітр:</b> {String(prompt.question)}
          <div className="row" style={{ marginTop: 8 }}>
            {(prompt.options ?? []).map((o: any) => (
              <button key={o.value} className="btn ghost" onClick={() => answer(o.value)}>
                {o.label}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="rooms">
        {(rooms ?? []).map((r) => (
          <div key={r.id} className="card">
            <div className="row">
              <b>{r.name}</b>
            </div>
            <div className="devices" style={{ marginTop: 8 }}>
              {r.devices.map((d) => (
                <div key={d.id} className="dev">
                  <div className="name">{d.name}</div>
                  <div className="val">{renderState(d)}</div>
                  <div>
                    {Object.keys(d.actions ?? {})
                      .filter((a) => ['turn_on', 'turn_off', 'lock', 'brew'].includes(a))
                      .map((a) => (
                        <button key={a} onClick={() => act(d, a)}>{a}</button>
                      ))}
                    {(d.actions ?? {}).set_usage_target && (
                      <span className="row" style={{ gap: 4, marginLeft: 8, flexWrap: 'wrap' }}>
                        <span className="dim">підтримка:</span>
                        <input className="target-in" type="number" min={30} max={85}
                          defaultValue={(d.state as any).standby_target_c ?? 55}
                          onBlur={(e) => devAction(d, 'set_standby_target',
                            { target_c: Number(e.target.value) })}
                          onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()} />
                        <span className="dim">використання:</span>
                        <input className="target-in" type="number" min={30} max={85}
                          defaultValue={(d.state as any).usage_target_c ?? 65}
                          onBlur={(e) => devAction(d, 'set_usage_target',
                            { target_c: Number(e.target.value) })}
                          onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()} />
                        <span className="dim">°C</span>
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function renderState(d: DeviceDto): string {
  const s: any = d.state ?? {}
  if (d.type === 'boiler' || d.type === 'heater')
    return <span className={s.power === 'on' ? 'on' : 'off'}>
      {Math.round(s.temp_c ?? 0)}°C / {s.target_c}°C · {s.mode}
    </span> as unknown as string
  if (d.type === 'light' || d.type === 'smart_plug')
    return <span className={s.power === 'on' ? 'on' : 'off'}>
      {s.power === 'on' ? 'увімк.' : 'вимк.'}
    </span> as unknown as string
  if (d.type === 'coffee' || d.type === 'washer')
    return <span className={s.brewing || s.running ? 'on' : 'off'}>
      {s.brewing || s.running ? 'працює' : 'вимк.'}
    </span> as unknown as string
  if (d.type === 'motion_sensor' || d.type === 'presence_sensor')
    return <span className={s.state === 'motion' || s.presence === 'home' ? 'on' : 'off'}>
      {s.state ?? s.presence ?? '—'}
    </span> as unknown as string
  if (d.type === 'temp_sensor') return `${s.temp_c ?? '—'}°C`
  if (d.type === 'smart_lock') return <span className={s.lock === 'locked' ? 'on' : 'off'}>
    {s.lock === 'locked' ? '🔒 замкнено' : '🔓 відкрито'}
  </span> as unknown as string
  if (d.type === 'energy_meter') return `${(s.total_kwh ?? 0).toFixed(2)} кВт·год · ${s.current_w} Вт`
  if (d.type === 'water_meter') return `${(s.total_liters ?? 0).toFixed(0)} л`
  return JSON.stringify(s).slice(0, 40)
}

function TimeMachine() {
  const [busy, setBusy] = useState(false)
  const { refetch } = useQuery({ queryKey: ['sim2'], queryFn: () => api.get('/sim/time') })

  const speed = async (v: number) => { await api.post('/sim/speed', { speed: v }); refetch() }
  const skip = async (m: number) => { setBusy(true); await api.post('/sim/skip', { minutes: m }); setBusy(false) }
  const history = async () => { setBusy(true); await api.post('/sim/generate_history', { days: 7 }); setBusy(false) }

  return (
    <div className="card row" style={{ marginBottom: 12 }}>
      <span className="dim">⏩ Time Machine:</span>
      <button className="btn ghost" onClick={() => speed(1)}>1x</button>
      <button className="btn ghost" onClick={() => speed(60)}>60x</button>
      <button className="btn ghost" onClick={() => speed(300)}>300x</button>
      <button className="btn ghost" disabled={busy} onClick={() => skip(60)}>+1 год</button>
      <button className="btn ghost" disabled={busy} onClick={() => skip(360)}>+6 год</button>
      <button className="btn" disabled={busy} onClick={history}>Згенерувати тиждень історії</button>
    </div>
  )
}
