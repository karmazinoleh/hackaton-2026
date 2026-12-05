import { useEffect } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, roomEn } from '../api/client'
import { useRooms } from '../api/live'
import { DeviceCard, deviceIsOn } from '../components/DeviceCard'
import { Pix, pixForType } from '../pix'

// ── КІМНАТА (FE1) ─────────────────────────────────────────────────
// Вхід з плану квартири; повернення — кнопка «⟵ ПЛАН», Esc або
// браузерний Back. Картки девайсів — з маніфестів (A3).

export default function Room() {
  const { id } = useParams()
  const nav = useNavigate()
  const { data, isLoading } = useRooms()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })

  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') nav('/plan') }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [nav])

  const roomId = Number(id)
  const room = data?.rooms.find((r) => r.id === roomId)

  if (isLoading) return <div className="dim">… Loading room</div>
  if (!room) return <Navigate to="/plan" replace />

  const onCount = room.devices.filter(deviceIsOn).length

  return (
    <div>
      <div className="crumb">
        <Link to="/plan" className="back-link">
          <Pix name="back" state="text" size={14} /> FLOOR PLAN
        </Link>
        <b>{roomEn(room.name).toUpperCase()}</b>
        <span className="dim">· {onCount}/{room.devices.length} active</span>
      </div>

      <div className="devices-grid">
        {room.devices.map((d) => (
          <DeviceCard key={d.id} dev={d} roomId={room.id} me={me} />
        ))}
      </div>

      {room.devices.length === 0 && (
        <div className="card dim">There are no devices in this room yet.</div>
      )}

      <div style={{ marginTop: 16 }}>
        <Link to="/plan" className="btn ghost" style={{ display: 'inline-flex',
          alignItems: 'center', gap: 6 }}>
          <Pix name="plan" state="text" size={14} /> Back to floor plan
        </Link>
      </div>
    </div>
  )
}
