import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, MeDto } from '../api/client'
import SettingsForm from '../components/SettingsForm'
import { useHomeWs } from '../api/ws'

/* =====================================================================
   Тестова сторінка холодильника і налаштувань девайсів (A6+A7).

   Емулює ФІЗИЧНИЙ QR-сканер (клік по продукту = POST /fridge/{id}/scan,
   як його робить залізо), показує інвентар з термінами, AI-кухаря по
   слотах доби, авто-протухання при промотуванні часу і ⚙-налаштування
   КОЖНОГО девайса через PATCH /devices/{id}/config.
   RBAC: перемкніть користувача у шапці — помилки 403 видно inline.
   ===================================================================== */

const FRIDGE_ID = 'fridge_kitchen'

type InvItem = {
  id: number; code: string; name: string; category: string; qty: number;
  days_left: number; expires_soon: boolean; status: string;
  expires_at_hhmm: string;
}
type Meal = {
  id: number; title: string; ingredients: string[]; missing: string[];
  explanation: string; uses_expiring_soon: boolean; source: string;
}
type FieldSchema = {
  type?: string; values?: (string | number)[]; min?: number; max?: number;
  label?: string; default?: number | string | boolean
}
type DevDto = {
  id: string; name: string; type: string; config: Record<string, unknown>;
  settings: Record<string, FieldSchema>
}

const parseSrv = (s: unknown) => new Date(String(s).replace(' ', 'T'))

async function getNow(): Promise<Date> {
  const t = await api.get('/sim/time')
  return parseSrv(t.now)
}

async function waitUntil(pred: () => Promise<boolean>, timeoutMs: number,
                         everyMs = 500): Promise<boolean> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await pred()) return true
    await new Promise((r) => setTimeout(r, everyMs))
  }
  return false
}

function errText(e: any): string {
  const d = e?.data?.detail
  if (typeof d === 'string') return d
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return e?.message ?? 'unknown error'
}

export default function FridgeTest() {
  const qc = useQueryClient()
  // issue #50: демо-сторінка симуляції — без права module:sim недоступна
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const [scanQty, setScanQty] = useState(1)
  const [err, setErr] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [feed, setFeed] = useState<{ ts: string; text: string }[]>([])
  const [skipping, setSkipping] = useState(false)
  const [devId, setDevId] = useState(FRIDGE_ID)

  const { data: sim } = useQuery({
    queryKey: ['sim-fridge'],
    queryFn: () => api.get('/sim/time'),
    refetchInterval: 1000,
  })

  const { data: rooms } = useQuery({
    queryKey: ['rooms-fridge'],
    queryFn: () => api.get('/rooms'),
  })
  const allDevices: { id: string; name: string }[] =
    (rooms as any)?.rooms?.flatMap((r: any) =>
      r.devices.map((d: any) => ({ id: d.id, name: d.name }))) ?? []

  const { data: catalog } = useQuery({
    queryKey: ['fridge-catalog'],
    queryFn: () => api.get(`/fridge/${FRIDGE_ID}/catalog`),
    retry: false,
  })

  const { data: inv, refetch: refInv } = useQuery({
    queryKey: ['fridge-inv'],
    // history=true: інакше прострочені/зʼїдені рядки приховані — а для тесту
    // саме вони цікаві (⌛ ПРОСТРОЧЕНО має бути видно)
    queryFn: () => api.get(`/fridge/${FRIDGE_ID}/inventory?history=true`),
    retry: false,
  })
  const items: InvItem[] = (inv as any)?.items ?? []

  const { data: mealsData, refetch: refMeals } = useQuery({
    queryKey: ['fridge-meals'],
    queryFn: () => api.get(`/fridge/${FRIDGE_ID}/meals`),
    retry: false,
  })
  const meals: Meal[] = (mealsData as any)?.meals ?? []

  const { data: dev } = useQuery({
    queryKey: ['dev-cfg', devId],
    queryFn: () => api.get(`/devices/${devId}`),
    retry: false,
  })
  const config: Record<string, unknown> = (dev as any)?.config ?? {}

  const logFeed = (text: string) =>
    setFeed((f) => [{ ts: new Date().toLocaleTimeString(), text }, ...f].slice(0, 40))

  useHomeWs((m) => {
    if (m.type === 'fridge_inventory')
      logFeed(`📦 scan: ${JSON.stringify(m.data.scanned ?? m.data.removed)}`)
    if (m.type === 'fridge_meals')
      logFeed(`🍳 AI chef: ${m.data.count} meals (slot refreshed)`)
    if (m.type === 'fridge_expiry')
      logFeed(`⌛ EXPIRED: ${(m.data.items as any[]).map((i) => i.name).join(', ')}`)
    if (m.type === 'device_config')
      logFeed(`⚙ config ${m.data.id}: ${JSON.stringify(m.data.config).slice(0, 60)}…`)
    if (m.type === 'device_state' && m.data.id === FRIDGE_ID) {
      const st = m.data.state as any
      logFeed(`🧊 door=${st.door} t=${Math.round(st.temp_c)}°C compressor=${Math.round(st.power_w)}W`)
    }
  })

  // issue #50: guard ПІСЛЯ всіх хуків — демо-сторінка симуляції без права недоступна
  if (me && !me.permissions.sim) {
    return (
      <div>
        <div className="sec-title">══════ <b>FRIDGE TEST</b> ══════</div>
        <div className="card dim">
          This demo page controls the simulated clock and is not available for
          your profile (issue #50: a profile with all rights, without
          simulation features).
        </div>
      </div>
    )
  }

  const act = async (fn: () => Promise<unknown>, okText?: string) => {
    try {
      const res = await fn()
      setErr(null)
      if (okText) setNote(okText)
      return res
    } catch (e: any) {
      setErr(errText(e))
      return null
    }
  }

  /* ---------- холодильник: скан / видалення / двері ---------- */
  const scan = (code: string) =>
    act(async () => {
      await api.post(`/fridge/${FRIDGE_ID}/scan`, { code, qty: scanQty })
      await refInv()
    })

  const remove = (code: string, status: 'consumed' | 'discarded') =>
    act(async () => {
      await api.post(`/fridge/${FRIDGE_ID}/remove`, { code, status })
      await refInv()
    })

  const door = (open: boolean) =>
    act(async () => {
      await api.post(`/devices/${FRIDGE_ID}/action`,
        { action: open ? 'door_open' : 'door_close', params: {} })
    })

  /* ---------- AI-кухар ---------- */
  const generate = () =>
    act(async () => {
      const res: any = await api.post(`/fridge/${FRIDGE_ID}/meals/generate`)
      await refMeals()
      const src = res?.meals?.[0]?.source === 'llm' ? 'LLM' : 'deterministic fallback'
      setNote(`chef answered (${src}) · slot “${res.slot_label}”`)
      return res
    })

  const setDiet = (diet: string) =>
    act(async () => {
      await api.patch(`/devices/${FRIDGE_ID}/config`, { diet })
      await qc.invalidateQueries({ queryKey: ['dev-cfg'] })
    }, `diet switched to “${diet}” — press “Suggest meals” to see the effect`)

  /* ---------- промотування: авто-протухання ---------- */
  const skip2days = async () => {
    setSkipping(true)
    setNote(null)
    try {
      const t0 = await getNow()
      await api.post('/sim/skip', { minutes: 2880 })
      const ok = await waitUntil(async () =>
        (await getNow()).getTime() >= t0.getTime() + 2879 * 60000, 240000, 1000)
      if (!ok) throw new Error('skip did not finish in time')
      await refInv()
      setNote('skipped 2 days — the expiry sweep in jobs should have marked products expired (see inventory and the WS log)')
    } catch (e: any) {
      setErr(errText(e))
    } finally {
      setSkipping(false)
    }
  }

  /* ---------- ⚙ налаштування девайсів (A7) — через спільний SettingsForm ---------- */
  const sendGarbage = () =>
    act(async () => {
      await api.patch(`/devices/${devId}/config`, { watts_cool: 99999, diet: 'keto', ___: 1 })
    })

  const checkRbac = () =>
    act(async () => {
      await api.get(`/fridge/${FRIDGE_ID}/inventory`)
    }, 'permission granted — fridge inventory is accessible')

  /* ---------- рендер ---------- */
  const invSoon = items.filter((i) => i.expires_soon && i.status === 'active')
  const invExpired = items.filter((i) => i.status === 'expired')
  const invHistory = items.filter((i) => i.status === 'consumed' || i.status === 'discarded')
  const fridgeDev = (rooms as any)?.rooms?.flatMap((r: any) => r.devices)
    ?.find((d: any) => d.id === FRIDGE_ID)

  return (
    <div>
      <div className="card" style={{ marginBottom: 12 }}>
        <b>🧪 Test: smart fridge (A6) + device customization (A7)</b>
        <div className="dim" style={{ marginTop: 4 }}>
          The scanner is physical: clicking a product below is exactly what a real
          QR scanner POSTs to the backend. The AI chef suggests dishes for the
          CURRENT time of day; without LLM a deterministic fallback runs. Shelf
          life is marked by jobs as virtual time moves. Permissions: switch the
          user in the header.
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <span className="badge">sim time: {sim ? String(sim.now).slice(11, 16) : '…'}</span>
          <span className="badge">slot: {(mealsData as any)?.slot_label ?? '—'}</span>
          <span className="badge">LLM: {sim?.ai ? `${sim.ai.calls} calls · ${sim.ai.available ? 'online' : 'offline (fallback)'}` : '—'}</span>
          <span className="badge">🧊 {fridgeDev ? `t=${Math.round(fridgeDev.state.temp_c)}°C · door=${fridgeDev.state.door}` : '…'}</span>
          <button className="btn ghost" onClick={() => door(true)}>Open door</button>
          <button className="btn ghost" onClick={() => door(false)}>Close</button>
        </div>
        {err && <div className="dev-err">⚠ {err}</div>}
        {note && <div className="step-note">✓ {note}</div>}
      </div>

      <div className="grid2">
        {/* ---------- лівий стовпець: сканер + інвентар ---------- */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card">
            <b>📷 QR scanner (hardware emulation)</b>
            <div className="dim" style={{ margin: '6px 0' }}>
              qty per scan:
              <input type="number" min={1} max={20} value={scanQty}
                     style={{ width: 48, marginLeft: 6 }}
                     onChange={(e) => setScanQty(Number(e.target.value))} />
            </div>
            <div className="row chips">
              {((catalog as any)?.items ?? []).map((f: any) => (
                <button key={f.code} className="chip"
                        title={`${f.category} · ${f.shelf_life_days} days`}
                        onClick={() => scan(f.code)}>
                  {f.name}
                </button>
              ))}
              <button className="chip" title="expects 422 VALIDATION_FAILED"
                      onClick={() => scan('smarthome:food:unicorn')}>
                ❓ unknown QR
              </button>
            </div>
          </div>

          <div className="card">
            <b>📦 Inventory with shelf life</b>
            {items.length === 0 && <div className="dim" style={{ marginTop: 6 }}>
              empty — scan products above (or the inventory has been eaten)
            </div>}
            {items.map((i) => (
              <div className="logline" key={i.id}>
                <span style={{ display: 'inline-block', minWidth: 130 }}>{i.name} ×{i.qty}</span>
                <span className="dim"> best before {i.expires_at_hhmm}</span>
                {i.status === 'active' && !i.expires_soon &&
                  <span className="badge okb">✓ {i.days_left} d</span>}
                {i.status === 'active' && i.expires_soon &&
                  <span className="badge warnb">⚠ soon: {i.days_left} d</span>}
                {i.status === 'expired' && <span className="badge badb">⌛ EXPIRED</span>}
                {i.status === 'consumed' && <span className="badge">🍽 eaten</span>}
                {i.status === 'discarded' && <span className="badge">🗑 discarded</span>}
                {i.status === 'active' && (
                  <>
                    <button className="btn ghost" style={{ marginLeft: 6 }}
                            onClick={() => remove(i.code, 'consumed')}>ate it</button>
                    <button className="btn ghost"
                            onClick={() => remove(i.code, 'discarded')}>tossed it</button>
                  </>
                )}
              </div>
            ))}
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn" disabled={skipping} onClick={skip2days}>
                {skipping ? '⏩ skipping…' : '⏩ Skip 2 days (auto-expiry)'}
              </button>
              <span className="badge warnb">⚠ soon: {invSoon.length}</span>
              <span className="badge badb">⌛ expired: {invExpired.length}</span>
              <span className="badge">🍽 eaten/tossed: {invHistory.length}</span>
            </div>
          </div>

          <div className="card">
            <b>🍳 AI chef: dishes for this time of day</b>
            <div className="row" style={{ marginTop: 8, marginBottom: 8 }}>
              <button className="btn" onClick={generate}>Suggest meals</button>
              <span className="dim">diet:</span>
              <span className="seg">
                {['none', 'vegetarian', 'vegan'].map((d) => (
                  <button key={d}
                          className={config.diet === d ? 'active' : ''}
                          onClick={() => setDiet(d)}>
                    {d === 'none' ? 'no restrictions' : d === 'vegetarian' ? 'vegetarian' : 'vegan'}
                  </button>
                ))}
              </span>
            </div>
            {meals.length === 0 && <div className="dim">
              no suggestions yet — press “Suggest meals” (an empty fridge yields 0 dishes)
            </div>}
            {meals.map((m) => (
              <div key={m.id} style={{ borderTop: '1px solid var(--line)', paddingTop: 8, marginTop: 8 }}>
                <b>{m.title}</b>
                {m.uses_expiring_soon && <span className="badge warnb"> ⚠ rescues food expiring soon</span>}
                <span className={`badge ${m.source === 'llm' ? 'okb' : ''}`}>
                  {m.source === 'llm' ? 'LLM' : 'fallback'}
                </span>
                <div className="dim">ingredients: {m.ingredients.join(', ')}</div>
                {m.missing.length > 0 && <div className="dim">to buy: {m.missing.join(', ')}</div>}
                <div className="step-note">{m.explanation}</div>
              </div>
            ))}
          </div>
        </div>

        {/* ---------- right column: ⚙ settings + WS ---------- */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card">
            <b>⚙ Customization of EVERY device (A7)</b>
            <div className="row" style={{ marginTop: 8, marginBottom: 8 }}>
              <select value={devId}
                      onChange={(e) => { setDevId(e.target.value); setErr(null); setNote(null) }}>
                {allDevices.map((d) => (
                  <option key={d.id} value={d.id}>{d.name} ({d.id})</option>
                ))}
              </select>
              <button className="btn ghost" onClick={sendGarbage}>🧹 garbage test (422)</button>
            </div>
            <SettingsForm devId={devId} dev={dev as any}
                          onApplied={() => qc.invalidateQueries({ queryKey: ['dev-cfg'] })} />
          </div>

          <div className="card">
            <b>RBAC check</b>
            <div className="dim" style={{ marginTop: 4 }}>
              Current user is in the header. Guest Mark expects 403 on the fridge;
              Alice has control on fridge_kitchen but not on the TV (try ⚙ for tv_living).
            </div>
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn ghost" onClick={checkRbac}>Check fridge permission</button>
            </div>
          </div>

          <div className="card">
            <b>Event log (WS, live)</b>
            {feed.length === 0 && <div className="dim" style={{ marginTop: 6 }}>
              empty — scan/skip, events land here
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
