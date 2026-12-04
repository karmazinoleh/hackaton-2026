import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, roomUa } from '../api/client'
import { useRooms } from '../api/live'
import { DeviceCard, deviceIsOn } from '../components/DeviceCard'
import { Pix } from '../pix'

// ── ПАНЕЛЬ ДЕВАЙСІВ (FE2) ─────────────────────────────────────────
// Всі девайси одним списком: фільтри кімната/тип/стан. Картки —
// маніфест-дрівен (A3); дії без права — disabled з підказкою (RBAC-демо).

const TYPE_UA: Record<string, string> = {
  boiler: 'бойлер', heater: 'обігрівач', light: 'світло', smart_plug: 'розетка',
  coffee: 'кавоварка', washer: 'пральна', speaker: 'колонка', tv: 'ТВ',
  smart_lock: 'замок', motion_sensor: 'датчик руху',
  presence_sensor: 'присутність', window_sensor: 'віконний датчик',
  temp_sensor: 'термометр', energy_meter: 'електролічильник',
  water_meter: 'водолічильник', battery: 'батарея',
}

export default function Devices() {
  const { data, isLoading } = useRooms()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const [roomF, setRoomF] = useState('')     // '' = усі
  const [typeF, setTypeF] = useState('')
  const [stateF, setStateF] = useState('')  // '' | on | off

  const rooms = data?.rooms ?? []
  const flat = useMemo(() => rooms.flatMap((r) =>
    r.devices.map((d) => ({ dev: d, room: r }))), [rooms])
  const types = useMemo(() =>
    [...new Set(flat.map(({ dev }) => dev.type))].sort(), [flat])

  const shown = flat.filter(({ dev, room }) =>
    (!roomF || String(room.id) === roomF) &&
    (!typeF || dev.type === typeF) &&
    (!stateF || (stateF === 'on') === deviceIsOn(dev)))

  const onCount = flat.filter(({ dev }) => deviceIsOn(dev)).length

  return (
    <div>
      <div className="sec-title">══════ <b>ПАНЕЛЬ ДЕВАЙСІВ</b> ══════
        <span style={{ float: 'right' }}>
          <span className="on">{onCount}</span> / {flat.length} активні
        </span>
      </div>

      <div className="filters">
        <select value={roomF} onChange={(e) => setRoomF(e.target.value)}>
          <option value="">усі кімнати</option>
          {rooms.map((r) => (
            <option key={r.id} value={String(r.id)}>{roomUa(r.name)}</option>))}
        </select>
        <select value={typeF} onChange={(e) => setTypeF(e.target.value)}>
          <option value="">усі типи</option>
          {types.map((t) => (
            <option key={t} value={t}>{TYPE_UA[t] ?? t}</option>))}
        </select>
        <select value={stateF} onChange={(e) => setStateF(e.target.value)}>
          <option value="">усі стани</option>
          <option value="on">працюють</option>
          <option value="off">вимкнені</option>
        </select>
        <span className="dim">показано {shown.length}</span>
        <span className="spacer" />
        <Link to="/plan" className="btn ghost" style={{ display: 'inline-flex',
          alignItems: 'center', gap: 6, fontSize: 13 }}>
          <Pix name="plan" state="text" size={14} /> на план квартири
        </Link>
      </div>

      {isLoading && <div className="dim">… завантаження девайсів</div>}

      <div className="devices-grid">
        {shown.map(({ dev, room }) => (
          <DeviceCard key={dev.id} dev={dev} roomId={room.id} me={me} />
        ))}
      </div>
    </div>
  )
}
