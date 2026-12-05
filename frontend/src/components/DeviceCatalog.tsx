// Device catalog UI (N5, issue #44): connecting devices without code.
//   Level 1 — AddDeviceModal: pick a type from the catalog → name → room.
//   Level 2 — ImportTypeModal (JSON tab): paste/upload a manifest.
//   Level 3 — ImportTypeModal (Describe tab): free-form description →
//     AI draft → preview → confirm. LLM offline → honest fallback to the
//     JSON tab (manual import works fully).
//   MoveDeviceSelect — a physically relocated device shows in its new room.
import { useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, can, roomEn, RoomDto } from '../api/client'
import { useRooms } from '../api/live'
import { englishError } from '../i18n'
import { Pix } from '../pix'

export type DeviceTypeDto = {
  type: string
  display: string
  icon: string
  physics: string
  builtin: boolean
  source: string
  count: number
  actions?: Record<string, unknown>
}

// /api/device-types — one query key for the whole app (WS device_type_* patches it)
export function useDeviceTypes() {
  return useQuery<{ types: DeviceTypeDto[] }>({
    queryKey: ['device-types'],
    queryFn: () => api.get('/device-types'),
  })
}

/** Render a backend error: plain string or {error:'VALIDATION_FAILED', errors[]}. */
function errLines(e: any): string[] {
  const d = e?.data?.detail ?? e?.data
  if (d && typeof d === 'object' && Array.isArray(d.errors))
    return d.errors.map((x: unknown) => englishError(x, 'Invalid value'))
  return [englishError(typeof d === 'string' ? d : e?.message, 'Request failed.')]
}

/* ---------- Level 1: connect a device of a known type ---------- */

export function AddDeviceModal({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const { data: rooms } = useRooms()
  const { data: catalog } = useDeviceTypes()
  const [typeId, setTypeId] = useState('')
  const [name, setName] = useState('')
  const [roomId, setRoomId] = useState('')
  const [errs, setErrs] = useState<string[]>([])
  const [busy, setBusy] = useState(false)

  const types = catalog?.types ?? []
  const selected = types.find((t) => t.type === typeId)

  const submit = async () => {
    setErrs([])
    if (!typeId) return setErrs(['Pick a device type from the catalog.'])
    if (!name.trim()) return setErrs(['Give the device a name.'])
    if (!roomId) return setErrs(['Pick a room.'])
    setBusy(true)
    try {
      await api.post('/devices', { type: typeId, name: name.trim(), room_id: Number(roomId) })
      qc.invalidateQueries({ queryKey: ['rooms'] })
      onClose()
    } catch (e: any) {
      setErrs(errLines(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div className="row">
            <Pix name="grid" state="blue" size={18} />
            <b>ADD DEVICE</b>
            <span className="dim">pick a type → name → room; it is live immediately</span>
          </div>
        </div>
        <div className="op" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <label className="row">
            <span className="dim" style={{ minWidth: 84 }}>Type</span>
            <select value={typeId} onChange={(e) => setTypeId(e.target.value)} style={{ flexGrow: 1 }}>
              <option value="">— catalog ({types.length} types) —</option>
              {types.map((t) => (
                <option key={t.type} value={t.type}>
                  {t.icon} {t.display} ({t.type}{t.builtin ? '' : ' · imported'})
                </option>
              ))}
            </select>
          </label>
          {selected && !selected.builtin && (
            <div className="dim" style={{ marginLeft: 84 }}>
              imported type · physics: <code>{selected.physics}</code>
            </div>
          )}
          <label className="row">
            <span className="dim" style={{ minWidth: 84 }}>Name</span>
            <input style={{ flexGrow: 1 }} value={name}
                   placeholder="e.g. Heat curtain over the door"
                   onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="row">
            <span className="dim" style={{ minWidth: 84 }}>Room</span>
            <select value={roomId} onChange={(e) => setRoomId(e.target.value)} style={{ flexGrow: 1 }}>
              <option value="">— room —</option>
              {(rooms?.rooms ?? []).map((r: RoomDto) => (
                <option key={r.id} value={String(r.id)}>{roomEn(r.name)}</option>
              ))}
            </select>
          </label>
        </div>
        {errs.length > 0 && (
          <div className="devcard-err" style={{ marginTop: 8 }}>
            {errs.map((x, i) => <div key={i}>✗ {x}</div>)}
          </div>
        )}
        <div className="modal-actions">
          <span className="dim">control permission on the room is required</span>
          <span className="grow" />
          <button className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn" disabled={busy} onClick={submit}>
            {busy ? 'Adding…' : 'Add device'}
          </button>
        </div>
      </div>
    </div>
  )
}

/* ---------- Levels 2+3: import a NEW type via manifest ---------- */

const EXAMPLE_MANIFEST = `{
  "type_id": "heat_curtain",
  "display": "Heat curtain",
  "icon": "🔥",
  "physics": "generic_switch",
  "state": {
    "level": { "type": "number", "min": 1, "max": 3, "label": "Heat level" }
  },
  "actions": {
    "set_level": { "params": { "level": { "type": "number", "min": 1, "max": 3 } } }
  },
  "telemetry": ["level"],
  "description": "Air heater over the front door"
}`

export function ImportTypeModal({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const [tab, setTab] = useState<'describe' | 'json'>('describe')
  const [description, setDescription] = useState('')
  const [jsonText, setJsonText] = useState(EXAMPLE_MANIFEST)
  const [fromAi, setFromAi] = useState(false)
  const [errs, setErrs] = useState<string[]>([])
  const [note, setNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const parseJson = (): Record<string, unknown> | null => {
    try { return JSON.parse(jsonText) } catch {
      setErrs(['The manifest is not valid JSON — check quotes and commas.'])
      return null
    }
  }

  const generate = async () => {
    setErrs([])
    setNote(null)
    if (!description.trim()) return setErrs(['Describe the device in your own words.'])
    setBusy(true)
    try {
      const res = await api.post('/device-types/generate', { description: description.trim() })
      if (res.ok && res.manifest) {
        setJsonText(JSON.stringify(res.manifest, null, 2))
        setFromAi(true)
        setTab('json')
        setNote('AI draft is ready — review, edit if needed, then Import. Nothing is saved yet.')
      } else {
        setJsonText(JSON.stringify(res.manifest ?? {}, null, 2))
        setFromAi(true)
        setTab('json')
        setErrs((res.errors ?? []).map((x: string) => englishError(x, 'Invalid manifest field')))
        setNote('The AI draft did not pass validation — fix the fields below and import manually.')
      }
    } catch (e: any) {
      // Залізне правило №1: LLM офлайн → чесний fallback на ручну форму
      const det: any = e?.data?.detail
      const friendly = det && typeof det === 'object' && det.error === 'LLM_UNAVAILABLE'
        ? (typeof det.detail === 'string' ? det.detail : 'AI is offline.')
        : (typeof det === 'string' ? det : e?.message)
      setErrs([englishError(friendly, 'AI is offline — use the JSON tab, it works fully without AI.')])
      setTab('json')
      setNote('AI assistant is unavailable. Paste or upload a JSON manifest — import works fully.')
    } finally {
      setBusy(false)
    }
  }

  const doImport = async () => {
    setErrs([])
    setNote(null)
    const manifest = parseJson()
    if (!manifest) return
    setBusy(true)
    try {
      await api.post('/device-types/import',
        { manifest, ...(fromAi ? { source: 'llm' } : {}) })
      qc.invalidateQueries({ queryKey: ['device-types'] })
      qc.invalidateQueries({ queryKey: ['rooms'] })
      onClose()
    } catch (e: any) {
      setErrs(errLines(e))
    } finally {
      setBusy(false)
    }
  }

  const onFile = (f: File | undefined) => {
    if (!f) return
    const reader = new FileReader()
    reader.onload = () => setJsonText(String(reader.result ?? ''))
    reader.readAsText(f)
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div className="row">
            <Pix name="grid" state="blue" size={18} />
            <b>IMPORT DEVICE TYPE</b>
            <span className="dim">a JSON manifest adds a new type — no code, no restart</span>
          </div>
          <div className="filters" style={{ marginTop: 8 }}>
            <button className={`btn ghost tiny${tab === 'describe' ? ' is-active' : ''}`}
                    onClick={() => setTab('describe')}>Describe (AI)</button>
            <button className={`btn ghost tiny${tab === 'json' ? ' is-active' : ''}`}
                    onClick={() => setTab('json')}>JSON manifest</button>
          </div>
        </div>

        {tab === 'describe' ? (
          <div className="op" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div className="dim">
              Example: “A 2 kW heat curtain over the front door, three heat levels,
              should turn off by schedule.”
            </div>
            <textarea rows={4} value={description} style={{ width: '100%' }}
                      placeholder="Describe the device in your own words…"
                      onChange={(e) => setDescription(e.target.value)} />
            <div className="row">
              <button className="btn" disabled={busy} onClick={generate}>
                {busy ? 'Thinking…' : 'Generate manifest draft'}
              </button>
              <span className="dim">AI proposes; the deterministic validator decides</span>
            </div>
          </div>
        ) : (
          <div className="op" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <textarea rows={14} value={jsonText} spellCheck={false}
                      style={{ width: '100%', fontFamily: 'var(--mono, monospace)', fontSize: 12 }}
                      onChange={(e) => setJsonText(e.target.value)} />
            <div className="row">
              <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }}
                     onChange={(e) => onFile(e.target.files?.[0])} />
              <button className="btn ghost tiny" onClick={() => fileRef.current?.click()}>
                ⬆ Upload .json file
              </button>
              <span className="dim">
                required: type_id, display, state, actions · physics: generic_switch | generic_sensor
              </span>
            </div>
          </div>
        )}

        {note && <div className="dim" style={{ marginTop: 8 }}>ℹ {note}</div>}
        {errs.length > 0 && (
          <div className="devcard-err" style={{ marginTop: 8 }}>
            {errs.map((x, i) => <div key={i}>✗ {x}</div>)}
          </div>
        )}
        <div className="modal-actions">
          <span className="dim">owner only · imported types survive restarts</span>
          <span className="grow" />
          <button className="btn ghost" onClick={onClose}>Cancel</button>
          <button className="btn" disabled={busy || tab === 'describe'} onClick={doImport}>
            {busy ? 'Importing…' : 'Import type'}
          </button>
        </div>
      </div>
    </div>
  )
}

/* ---------- physical relocation (issue comment): move to another room ---------- */

export function MoveDeviceSelect({ deviceId, currentRoomId, rooms, me }:
  { deviceId: string; currentRoomId?: number; rooms?: RoomDto[]; me?: any }) {
  const qc = useQueryClient()
  const [roomId, setRoomId] = useState('')
  const [errs, setErrs] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [justMoved, setJustMoved] = useState(false)
  // дзеркало бекенд-RBAC: control на девайс (рівень кімнати покриває девайс)
  const canControl = can(me, `device:${deviceId}`, 'control', currentRoomId)

  const move = async () => {
    setErrs([])
    if (!roomId) return
    setBusy(true)
    try {
      await api.post(`/devices/${deviceId}/move`, { room_id: Number(roomId) })
      qc.invalidateQueries({ queryKey: ['rooms'] })
      setJustMoved(true)
      setTimeout(() => setJustMoved(false), 2500)
    } catch (e: any) {
      setErrs(errLines(e))
    } finally {
      setBusy(false)
    }
  }

  if (!canControl) {
    return <span className="dim" style={{ fontSize: 12 }}>
      relocating needs control permission on this device and the target room
    </span>
  }

  return (
    <span className="row" style={{ fontSize: 13 }}>
      {justMoved && <span className="tag on">✓ moved — the app now shows it in the new room</span>}
      <select value={roomId} onChange={(e) => setRoomId(e.target.value)}>
        <option value="">Move to room…</option>
        {(rooms ?? []).filter((r) => r.id !== currentRoomId).map((r) => (
          <option key={r.id} value={String(r.id)}>{roomEn(r.name)}</option>
        ))}
      </select>
      <button className="btn ghost tiny" disabled={!roomId || busy} onClick={move}>
        {busy ? 'Moving…' : '↔ Moved physically'}
      </button>
      {errs.map((x, i) => <span key={i} className="devcard-err" style={{ margin: 0 }}>✗ {x}</span>)}
    </span>
  )
}
