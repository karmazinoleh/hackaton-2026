import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../api/client'
import SettingsForm from '../components/SettingsForm'
import { ActionCtl, formatValue } from '../components/DeviceCard'
import { useHomeWs } from '../api/ws'

/* =====================================================================
   🛠 Девелоперська панель девайсів (A7): керування і кастомізація
   КОЖНОГО девайса з одного екрана — включно з вікнами, замками,
   сенсорами і лічильниками.

   Усе генерується з маніфестів (єдине джерело правди):
   - дії  -> POST /devices/{id}/action  (RBAC: control / unlock)
   - ⚙   -> PATCH /devices/{id}/config  (+ reset-config)
   Помилки 403/400/422 видно inline — перемикайте користувача у шапці.
   ===================================================================== */

type AnyDevice = {
  id: string; name: string; type: string; room_id: number | string;
  state: Record<string, unknown>
}
type Manifest = {
  type: string; display?: string
  state: Record<string, any>
  actions: Record<string, { params?: Record<string, any>; requires?: string }>
  settings?: Record<string, any>
}

function errText(e: any): string {
  const d = e?.data?.detail
  if (typeof d === 'string') return d
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return e?.message ?? 'невідома помилка'
}

export default function DevDevices() {
  const qc = useQueryClient()
  const [devId, setDevId] = useState('window_bedroom')
  const [err, setErr] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [feed, setFeed] = useState<{ ts: string; text: string }[]>([])

  const { data: rooms } = useQuery({ queryKey: ['rooms-dev'], queryFn: () => api.get('/rooms') })
  const { data: manifests } = useQuery({
    queryKey: ['manifests-dev'], queryFn: () => api.get('/devices/manifests'),
  })
  const { data: dev } = useQuery({
    queryKey: ['dev-full', devId],
    queryFn: () => api.get(`/devices/${devId}`),
    retry: false,
  })

  const allDevices: AnyDevice[] =
    (rooms as any)?.rooms?.flatMap((r: any) =>
      r.devices.map((d: any) => ({ ...d, room_id: r.id }))) ?? []
  const manifestsMap: Record<string, Manifest> = (manifests as any) ?? {}
  // стан беремо з dev-full (GET /devices/{id}) — він рефетчиться після кожної
  // дії; rooms-снапшот для списку і назв
  const current: AnyDevice | undefined = (() => {
    const base = allDevices.find((d) => d.id === devId)
    if (!base) return undefined
    const full = dev as any
    return { ...base, state: full?.state ?? base.state }
  })()
  const manifest: Manifest | undefined = current && manifestsMap[current.type]
  const roomName = (rooms as any)?.rooms?.find((r: any) =>
    r.devices.some((d: any) => d.id === devId))?.name ?? ''

  const logFeed = (text: string) =>
    setFeed((f) => [{ ts: new Date().toLocaleTimeString(), text }, ...f].slice(0, 40))

  useHomeWs((m) => {
    if (m.type === 'device_state' && m.data.id === devId) {
      const st = m.data.state as Record<string, unknown>
      logFeed(`🔄 ${m.data.id}: ${Object.entries(st).slice(0, 4)
        .map(([k, v]) => `${k}=${typeof v === 'number' ? Math.round(v as number) : v}`).join(' ')}`)
    }
    if (m.type === 'device_config' && m.data.id === devId)
      logFeed(`⚙ config оновлено`)
  })

  const act = (action: string, params: Record<string, unknown> = {}) =>
    api.post(`/devices/${devId}/action`, { action, params })
      .then(() => { setErr(null); setNote(`✓ ${action} виконано`); qc.invalidateQueries({ queryKey: ['dev-full'] }) })
      .catch((e) => setErr(errText(e)))

  return (
    <div>
      <div className="card" style={{ marginBottom: 12 }}>
        <b>🛠 Девелоперська панель: керування і кастомізація КОЖНОГО девайса (A7)</b>
        <div className="dim" style={{ marginTop: 4 }}>
          Усе з маніфестів — жодного хардкоду типів. Дії з manifest.actions
          (керування, для замків/гаража — гранулярний unlock), налаштування з
          manifest.settings (калібрування, авто-закриття, фічі). Вікна, сенсори
          присутності/руху і лічильники теж керовані: тригери, гео-оверайди,
          reset. RBAC: перемкніть користувача у шапці.
        </div>
      </div>

      <div className="grid2">
        <div className="card">
          <b>Список девайсів ({allDevices.length})</b>
          <div style={{ marginTop: 8, maxHeight: '62vh', overflowY: 'auto' }}>
            {allDevices.map((d) => {
              const m = manifestsMap[d.type]
              const can = Object.keys(m?.actions ?? {}).length > 0 ||
                          Object.keys(m?.settings ?? {}).length > 0
              return (
                <button key={d.id} className={`logline ${d.id === devId ? 'active' : ''}`}
                        style={{
                          display: 'block', width: '100%', textAlign: 'left',
                          background: d.id === devId ? 'var(--accent)' : undefined,
                          cursor: 'pointer',
                        }}
                        onClick={() => { setDevId(d.id); setErr(null); setNote(null) }}>
                  <span style={{ opacity: can ? 1 : 0.5 }}>
                    {can ? '🛠' : '👁'} {d.name}
                  </span>{' '}
                  <span className="dim">{d.id} · {m?.display ?? d.type}</span>
                </button>
              )
            })}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card">
            <b>{current?.name ?? devId}</b>{' '}
            <span className="badge">{manifest?.display ?? current?.type}</span>{' '}
            <span className="badge dim">{roomName}</span>
            {err && <div className="dev-err">⚠ {err}</div>}
            {note && <div className="step-note">{note}</div>}

            <div className="dim" style={{ marginTop: 10 }}>стан (live WS):</div>
            <div className="dev-state">
              {Object.entries(manifest?.state ?? {}).map(([key, sch]) => {
                const { text, cls } = formatValue(key, sch, current?.state?.[key])
                return (
                  <div key={key} className="vline">
                    {sch.label && <span className="vlabel">{sch.label}</span>}
                    <span className={cls ?? ''}>{text}</span>
                  </div>
                )
              })}
            </div>

            <div className="dim" style={{ marginTop: 10 }}>керування (actions):</div>
            <div className="dev-actions">
              {manifest && Object.keys(manifest.actions ?? {}).length > 0
                ? Object.entries(manifest.actions).map(([name, spec]) => (
                    <ActionCtl key={name} name={name} spec={spec}
                               state={current?.state ?? {}} act={act} />
                  ))
                : <span className="dim">дій нема — девайс лише телеметрія/налаштування</span>}
            </div>
          </div>

          <div className="card">
            <b>⚙ Налаштування (config)</b>
            <div style={{ marginTop: 8 }}>
              <SettingsForm devId={devId} dev={dev as any}
                            onApplied={() => qc.invalidateQueries({ queryKey: ['dev-full'] })} />
            </div>
          </div>

          <div className="card">
            <b>Подієвий лог (WS, живий)</b>
            {feed.length === 0 && <div className="dim" style={{ marginTop: 6 }}>
              порожньо — натисніть дію або змініть налаштування
            </div>}
            {feed.map((f, i) => (
              <div className="logline" key={i}>
                <span className="dim">{f.ts}</span> {f.text}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
