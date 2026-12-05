import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, RoomDto } from '../api/client'
import { useHomeWs } from '../api/ws'
import DeviceCard, { Manifest } from '../components/DeviceCard'

// Dashboard: живі девайси (WS), TimeMachine, QuickPrompt арбітра.
// Картки девайсів рендеряться з маніфестів (A3) — без хардкоду типів.
export default function Dashboard() {
  const [rooms, setRooms] = useState<RoomDto[]>([])
  const [prompt, setPrompt] = useState<any | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  const load = () => api.get('/rooms').then((d: { rooms: RoomDto[] }) => {
    setRooms(d.rooms)
    return d // react-query v5: queryFn не може повертати undefined
  })
  useQuery({ queryKey: ['rooms'], queryFn: load })
  const { data: manifests } = useQuery({
    queryKey: ['manifests'],
    queryFn: () => api.get('/devices/manifests'),
    staleTime: Infinity,  // маніфести статичні для запуску бекенду
  })

  useHomeWs((m) => {
    if (m.type === 'device_state' || m.type === 'snapshot') load()
    if (m.type === 'tick') load() // тротлить через refetch — для хакатону ок
    if (m.type === 'quick_prompt') setPrompt(m.data)
    if (m.type === 'savings') setSaved(`${m.data.explanation}`)
  })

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
                <DeviceCard key={d.id} device={d} manifest={(manifests as Record<string, Manifest>)?.[d.type]} />
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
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
