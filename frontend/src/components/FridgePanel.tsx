import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, can, MeDto } from '../api/client'
import SettingsForm from './SettingsForm'
import { useHomeWs } from '../api/ws'
import { englishError } from '../i18n'

/* =====================================================================
   Smart fridge panel (A8 UI integration into DevicePage).

   Everything the fridge domain offers, on the device's own page:
   QR scanner emulation (a chip click POSTs exactly what the physical
   scanner on the fridge posts), inventory with shelf-life badges,
   the AI chef with per-time-of-day slots, and the ⚙ feature settings
   from the device manifest. Live via the shared WS events.
   ===================================================================== */

type InvItem = {
  id: number; code: string; name: string; category: string; qty: number;
  days_left: number; expires_soon: boolean; status: string;
  expires_at_hhmm: string;
}
type Meal = {
  id: number; title: string; ingredients: string[]; missing: string[];
  explanation: string; uses_expiring_soon: boolean; source: string;
}
type DevDto = {
  id: string; name: string; type: string; config: Record<string, unknown>;
  settings: Record<string, unknown>
}

const DIET_LABELS: Record<string, string> = {
  none: 'No restrictions', vegetarian: 'Vegetarian', vegan: 'Vegan',
}

function errText(e: any): string {
  const d = e?.data?.detail
  if (typeof d === 'string') return englishError(d, d)
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return e?.message ?? 'Unknown error'
}

export default function FridgePanel({ deviceId, me, roomId }: {
  deviceId: string; me?: MeDto; roomId?: number
}) {
  const qc = useQueryClient()
  const [scanQty, setScanQty] = useState(1)
  const [err, setErr] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [showSettings, setShowSettings] = useState(false)

  const canRead = can(me, `device:${deviceId}`, 'read', roomId)
  const canControl = can(me, `device:${deviceId}`, 'control', roomId)

  const { data: catalog } = useQuery({
    queryKey: ['fridge-catalog', deviceId],
    queryFn: () => api.get(`/fridge/${deviceId}/catalog`),
    enabled: canRead, retry: false,
  })
  const { data: inv, refetch: refInv } = useQuery({
    queryKey: ['fridge-inv', deviceId],
    // history=true: eaten/discarded rows stay visible until the day ends
    queryFn: () => api.get(`/fridge/${deviceId}/inventory?history=true`),
    enabled: canRead, retry: false,
  })
  const items: InvItem[] = (inv as any)?.items ?? []

  const { data: mealsData, refetch: refMeals } = useQuery({
    queryKey: ['fridge-meals', deviceId],
    queryFn: () => api.get(`/fridge/${deviceId}/meals`),
    enabled: canRead, retry: false,
  })
  const meals: Meal[] = (mealsData as any)?.meals ?? []

  const { data: dev } = useQuery({
    queryKey: ['dev-cfg', deviceId],
    queryFn: () => api.get(`/devices/${deviceId}`) as Promise<DevDto>,
    retry: false,
  })
  const config: Record<string, unknown> = (dev as any)?.config ?? {}

  // live: any fridge event for THIS device refreshes the lists
  useHomeWs((m) => {
    if ((m.data as any)?.device_id !== deviceId) return
    if (m.type === 'fridge_inventory') { refInv(); setNote(null) }
    if (m.type === 'fridge_meals') refMeals()
    if (m.type === 'fridge_expiry') refInv()
    if (m.type === 'device_config') qc.invalidateQueries({ queryKey: ['dev-cfg'] })
  })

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

  /* ---------- scanner emulation (what the physical QR scanner POSTs) ---------- */
  const scan = (code: string) =>
    act(async () => {
      await api.post(`/fridge/${deviceId}/scan`, { code, qty: scanQty })
      await refInv()
    })

  const remove = (code: string, status: 'consumed' | 'discarded') =>
    act(async () => {
      await api.post(`/fridge/${deviceId}/remove`, { code, status })
      await refInv()
    })

  /* ---------- AI chef ---------- */
  const generate = () =>
    act(async () => {
      const res: any = await api.post(`/fridge/${deviceId}/meals/generate`)
      await refMeals()
      const src = res?.meals?.[0]?.source === 'llm' ? 'LLM' : 'deterministic fallback'
      setNote(`Chef answered (${src}) · slot “${res.slot_label}”`)
      return res
    })

  const setDiet = (diet: string) =>
    act(async () => {
      await api.patch(`/devices/${deviceId}/config`, { diet })
      await qc.invalidateQueries({ queryKey: ['dev-cfg'] })
    }, `Diet switched to “${DIET_LABELS[diet] ?? diet}” — press “Suggest meals” to see the effect`)

  if (!canRead) {
    return (
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="sec-title" style={{ margin: '0 0 10px' }}>
          ══════ <b>FRIDGE · INVENTORY &amp; CHEF</b> ══════
        </div>
        <div className="dim">
          Food inventory and meal suggestions need <code>read</code> permission
          on this device.
        </div>
      </div>
    )
  }

  const invSoon = items.filter((i) => i.expires_soon && i.status === 'active')
  const invExpired = items.filter((i) => i.status === 'expired')

  return (
    <div className="dp-grid" style={{ marginBottom: 12 }}>
      {/* ---------- left: scanner + inventory ---------- */}
      <div className="card">
        <div className="sec-title" style={{ margin: '0 0 10px' }}>
          ══════ <b>FRIDGE · INVENTORY</b> ══════
          <span className="grow" />
          <span className="badge warnb">⚠ expiring soon: {invSoon.length}</span>
          <span className="badge badb">⌛ expired: {invExpired.length}</span>
        </div>

        <div className="row" style={{ marginBottom: 8 }}>
          <span className="dim">📷 QR scanner emulation</span>
          <span className="dim">qty per scan:</span>
          <input type="number" min={1} max={20} value={scanQty}
                 style={{ width: 48 }}
                 onChange={(e) => setScanQty(Number(e.target.value))} />
        </div>
        <div className="row chips">
          {((catalog as any)?.items ?? []).map((f: any) => (
            <button key={f.code} className="chip" disabled={!canControl}
                    title={`${f.category} · shelf life ${f.shelf_life_days} days`}
                    onClick={() => scan(f.code)}>
              {f.name}
            </button>
          ))}
        </div>

        <div style={{ marginTop: 10 }}>
          {items.length === 0 && <div className="dim">
            The fridge is empty — scan products above.
          </div>}
          {items.map((i) => (
            <div className="logline" key={i.id}>
              <span style={{ display: 'inline-block', minWidth: 130 }}>{i.name} ×{i.qty}</span>
              <span className="dim"> best before {i.expires_at_hhmm}</span>
              {i.status === 'active' && !i.expires_soon &&
                <span className="badge okb">✓ {i.days_left} d</span>}
              {i.status === 'active' && i.expires_soon &&
                <span className="badge warnb">⚠ {i.days_left} d left</span>}
              {i.status === 'expired' && <span className="badge badb">⌛ EXPIRED</span>}
              {i.status === 'consumed' && <span className="badge">🍽 eaten</span>}
              {i.status === 'discarded' && <span className="badge">🗑 discarded</span>}
              {i.status === 'active' && (
                <>
                  <button className="btn ghost" style={{ marginLeft: 6 }}
                          disabled={!canControl}
                          onClick={() => remove(i.code, 'consumed')}>ate it</button>
                  <button className="btn ghost" disabled={!canControl}
                          onClick={() => remove(i.code, 'discarded')}>tossed it</button>
                </>
              )}
            </div>
          ))}
        </div>
        {err && <div className="dev-err">⚠ {err}</div>}
        {note && <div className="step-note">✓ {note}</div>}
      </div>

      {/* ---------- right: AI chef + settings ---------- */}
      <div className="card">
        <div className="sec-title" style={{ margin: '0 0 10px' }}>
          ══════ <b>AI CHEF</b> ══════
          <span className="dim"> slot: {(mealsData as any)?.slot_label ?? '—'}</span>
        </div>
        <div className="row" style={{ marginBottom: 8 }}>
          <button className="btn" disabled={!canControl} onClick={generate}>
            Suggest meals
          </button>
          <span className="dim">diet:</span>
          <span className="seg">
            {['none', 'vegetarian', 'vegan'].map((d) => (
              <button key={d} disabled={!canControl}
                      className={config.diet === d ? 'active' : ''}
                      onClick={() => setDiet(d)}>
                {DIET_LABELS[d] ?? d}
              </button>
            ))}
          </span>
        </div>
        {meals.length === 0 && <div className="dim">
          No suggestions yet — press “Suggest meals” (an empty fridge yields 0 dishes).
        </div>}
        {meals.map((m) => (
          <div key={m.id}
               style={{ borderTop: '1px solid var(--line)', paddingTop: 8, marginTop: 8 }}>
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

        <div style={{ marginTop: 12, borderTop: '1px solid var(--line)', paddingTop: 8 }}>
          <button className="btn ghost"
                  onClick={() => setShowSettings(!showSettings)}>
            ⚙ Fridge features {showSettings ? '▲' : '▼'}
          </button>
          {showSettings && (
            <div style={{ marginTop: 8 }}>
              <SettingsForm devId={deviceId} dev={dev as any}
                            onApplied={() => qc.invalidateQueries({ queryKey: ['dev-cfg'] })} />
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
