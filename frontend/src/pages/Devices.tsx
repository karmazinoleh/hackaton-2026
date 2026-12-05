import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, roomEn } from '../api/client'
import { useRooms } from '../api/live'
import { DeviceCard, deviceIsOn } from '../components/DeviceCard'
import { AddDeviceModal, ImportTypeModal, useDeviceTypes } from '../components/DeviceCatalog'
import { TYPE_LABELS } from '../api/labels'
import { Pix } from '../pix'

// ── ПАНЕЛЬ ДЕВАЙСІВ (FE2) ─────────────────────────────────────────
// Всі девайси одним списком: фільтри кімната/тип/стан. Картки —
// маніфест-дрівен (A3); дії без права — disabled з підказкою (RBAC-демо).
// N5 (#44): «+ Add device» = підключення інстанса з каталогу типів,
// «Import type» = новий тип через JSON-маніфест (owner).


export default function Devices() {
  const { data, isLoading } = useRooms()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: catalog } = useDeviceTypes()
  const [roomF, setRoomF] = useState('')     // '' = усі
  const [typeF, setTypeF] = useState('')
  const [stateF, setStateF] = useState('')  // '' | on | off
  const [addOpen, setAddOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)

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
      <div className="sec-title">══════ <b>DEVICE DASHBOARD</b> ══════
        <span style={{ float: 'right' }}>
          <span className="on">{onCount}</span> / {flat.length} active
        </span>
      </div>

      <div className="filters">
        <select value={roomF} onChange={(e) => setRoomF(e.target.value)}>
          <option value="">All rooms</option>
          {rooms.map((r) => (
            <option key={r.id} value={String(r.id)}>{roomEn(r.name)}</option>))}
        </select>
        <select value={typeF} onChange={(e) => setTypeF(e.target.value)}>
          <option value="">All types</option>
          {types.map((t) => (
            <option key={t} value={t}>{TYPE_LABELS[t] ?? t}</option>))}
        </select>
        <select value={stateF} onChange={(e) => setStateF(e.target.value)}>
          <option value="">All statuses</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </select>
        <span className="dim">Showing {shown.length}</span>
        <span className="spacer" />
        <button className="btn ghost" title="Connect a device from the catalog: type → name → room"
                onClick={() => setAddOpen(true)}>
          <Pix name="grid" state="text" size={14} /> + Add device
        </button>
        {me?.role === 'owner' && (
          <button className="btn ghost" title="Import a new device type via JSON manifest (N5)"
                  onClick={() => setImportOpen(true)}>
            <Pix name="mood" state="blue" size={14} /> Import type
            {catalog?.types && (
              <span className="dim"> ({catalog.types.filter((t) => !t.builtin).length} imported)</span>
            )}
          </button>
        )}
        <Link to="/plan" className="btn ghost" style={{ display: 'inline-flex',
          alignItems: 'center', gap: 6, fontSize: 13 }}>
          <Pix name="plan" state="text" size={14} /> Floor plan
        </Link>
      </div>

      {isLoading && <div className="dim">… Loading devices</div>}

      <div className="devices-grid">
        {shown.map(({ dev, room }) => (
          <DeviceCard key={dev.id} dev={dev} roomId={room.id} me={me} />
        ))}
      </div>

      {addOpen && <AddDeviceModal onClose={() => setAddOpen(false)} />}
      {importOpen && <ImportTypeModal onClose={() => setImportOpen(false)} />}
    </div>
  )
}
