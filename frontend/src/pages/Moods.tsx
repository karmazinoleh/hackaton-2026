import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../api/client'
import { useHomeWs } from '../api/ws'

/* =====================================================================
   Настрої дому (A6 + R11, docs/MOODS_PLAN.md).

   Галерея настроїв → активація одним кліком → видно усе, що зробив рушій:
   applied/skipped (з RBAC-поясненнями) → живі стани девайсів по WS →
   подієвий лог.

   R11:
   - явний вибір девайсів у слотах (чекліст по кімнатах; резолвер не
     підмінює вибір — лише падає до першого доступного, якщо вибраний
     недоступний, з чесною нотаткою в applied/skipped);
   - планування настрою на дату/час (schedule → активується сам, 0 LLM);
   - дії-наслідки (формат правил) — валідуються спільним ядром валідатора;
   - слот-редактор з живим превʼю (кольори/напої з МАНІФЕСТІВ), без
     вільного емодзі-поля (іконка — з фіксованого набору).
   ===================================================================== */

type MoodItem = { slot: string; room_hint?: string; params: Record<string, unknown>; devices?: string[] }
type Mood = {
  id: number; name: string; icon: string; description: string
  items: MoodItem[]; actions?: { device: string; action: string; params: Record<string, unknown> }[]
  schedule?: { date: string; time: string; last_fired?: string } | null
  origin: string; created_by: number | null; is_active: boolean
}
type MoodProposal = {
  id: number; user_id: number; kind: 'create' | 'schedule'; name: string
  explanation: string; status: string; created: string
  payload: { items?: MoodItem[]; icon?: string; description?: string
             schedule?: { date: string; time: string } | null }
}

const errText = (e: any): string => {
  const d = e?.data?.detail
  if (typeof d === 'string') return d
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return e?.message ?? 'невідома помилка'
}

const SLOT_ICON: Record<string, string> = { lights: '💡', music: '🎵', drink: '☕', movie: '📺' }

/* hex-мапа палітри світла (маніфест light.state.color.values) для превʼю */
const COLOR_HEX: Record<string, string> = {
  warm_gold: '#e6b34d', candle: '#ffd9a0', white: '#f5f5f5', red: '#e53935',
  green: '#2e9e4f', blue: '#3d6deb', purple: '#8e44ad', pink: '#f06292',
  orange: '#f57c00', teal: '#26a69a',
}

const ICONS = ['✨', '🎄', '❤️', '🎬', '🎉', '🛋️', '🌙', '🎃', '☕', '🌟']

function itemText(it: MoodItem): string {
  const p = it.params
  switch (it.slot) {
    case 'lights':
      return `${p.color}·${p.brightness}%${it.room_hint ? ` (${it.room_hint})` : ''}`
    case 'music':
      return `${p.track}·vol ${p.volume}`
    case 'drink':
      return `${p.drink}·${p.minutes}хв`
    case 'movie':
      return String(p.title)
    default:
      return it.slot
  }
}

/* короткий опис стану девайса для «живої» панелі */
function devSummary(type: string, st: any): string {
  switch (type) {
    case 'light':
      return st.power === 'on' ? `🔥 ${st.color} ${Math.round(st.brightness)}%` : 'вимк.'
    case 'speaker':
      return st.playing ? `▶ ${st.track} (vol ${Math.round(st.volume)})` : 'тихо'
    case 'coffee':
      return st.brewing ? ` варить ${st.drink} (${Math.round(st.minutes_left)}хв)` : 'очікує'
    case 'tv':
      return st.playing ? `▶ ${st.title}` : 'вимк.'
    default:
      return st.power ?? ''
  }
}

type ExtraAction = { device: string; action: string; params: Record<string, any> }

type FormState = {
  name: string; icon: string; description: string
  lights: { on: boolean; room: string; color: string; brightness: number; devices: string[] }
  music: { on: boolean; track: string; volume: number; device: string }
  drink: { on: boolean; drink: string; minutes: number; device: string }
  movie: { on: boolean; title: string; device: string }
  schedule: { on: boolean; date: string; time: string }
  extra: ExtraAction[]
}

const emptyForm: FormState = {
  name: '', icon: '✨', description: '',
  lights: { on: true, room: 'Living Room', color: 'warm_gold', brightness: 60, devices: [] },
  music: { on: true, track: '', volume: 35, device: '' },
  drink: { on: true, drink: 'cacao', minutes: 8, device: '' },
  movie: { on: false, title: '', device: '' },
  schedule: { on: false, date: '', time: '20:00' },
  extra: [],
}

/* інпут одного параметра дії з маніфесту (enum → select, number, bool, string) */
function ParamInput({ spec, value, onChange }: { spec: any; value: any; onChange: (v: any) => void }) {
  if (spec?.type === 'enum')
    return (
      <select value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {spec.values.map((v: any) => <option key={String(v)} value={v}>{String(v)}</option>)}
      </select>
    )
  if (spec?.type === 'number')
    return <input type="number" min={spec.min} max={spec.max} style={{ width: 70 }}
                  value={value ?? ''} onChange={(e) => onChange(Number(e.target.value))} />
  if (spec?.type === 'bool')
    return <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
  return <input type="text" style={{ width: 90 }} value={value ?? ''}
                onChange={(e) => onChange(e.target.value)} />
}

export default function Moods() {
  const qc = useQueryClient()
  const [result, setResult] = useState<any | null>(null)
  const [error, setError] = useState('')
  const [feed, setFeed] = useState<{ ts: string; text: string }[]>([])
  const [devs, setDevs] = useState<Record<string, { name: string; type: string; st: any }>>({})
  const [form, setForm] = useState<FormState>(emptyForm)
  const [prompt, setPrompt] = useState('')
  const [gen, setGen] = useState<any | null>(null)
  const [genBusy, setGenBusy] = useState(false)
  const [busy, setBusy] = useState(false)

  const { data: moods } = useQuery({ queryKey: ['moods'], queryFn: () => api.get('/moods') })
  // пропозиції ШІ (R11b): ШІ не створює настрій сам — чекає підтвердження тут
  const { data: proposals } = useQuery({
    queryKey: ['mood-proposals'], queryFn: () => api.get('/moods/proposals'),
  })
  // своя пара ключів: ключ ['rooms'] у Dashboard має queryFn без return
  // (дані undefined) — не додаємось до «отруєного» кешу react-query
  const { data: rooms } = useQuery({
    queryKey: ['moods-rooms'], queryFn: () => api.get('/rooms'),
  })
  const { data: manifests } = useQuery({
    queryKey: ['manifests'], queryFn: () => api.get('/devices/manifests'),
  })

  const colors: string[] = manifests?.light?.state?.color?.values ?? ['warm_gold']
  const drinks: string[] =
    manifests?.coffee?.actions?.brew?.params?.drink?.values ?? ['espresso']

  /* R11: списки девайсів слотів — з живого снапшоту кімнат */
  const allDevices: any[] = (rooms as any)?.rooms?.flatMap((r: any) =>
    (r.devices ?? []).map((d: any) => ({ ...d, room: r.name }))) ?? []
  const devicesOfType = (t: string) => allDevices.filter((d) => d.type === t)
  const devName = (id: string) => allDevices.find((d) => d.id === id)?.name ?? id
  const devType = (id: string) => allDevices.find((d) => d.id === id)?.type

  const refreshDevs = (snap: any) => {
    const out: Record<string, { name: string; type: string; st: any }> = {}
    for (const r of snap?.rooms ?? []) {
      for (const d of r.devices) {
        if (['light', 'speaker', 'coffee', 'tv'].includes(d.type))
          out[d.id] = { name: d.name, type: d.type, st: d.state }
      }
    }
    setDevs(out)
    return snap
  }
  useQuery({ queryKey: ['moods-devs'], queryFn: async () => refreshDevs(await api.get('/rooms')) })

  const logFeed = (text: string) =>
    setFeed((f) => [{ ts: new Date().toLocaleTimeString(), text }, ...f].slice(0, 40))

  useHomeWs((m) => {
    if (m.type === 'mood_changed') {
      logFeed(`${m.data.is_active ? '🟢' : '⚪'} ${m.data.icon} «${m.data.name}» ` +
              `${m.data.is_active ? `увімкнено (${m.data.status ?? 'ok'})` : 'вимкнено'} — ${m.data.by || 'розклад'}`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    }
    if (m.type === 'mood_proposal_ready') {
      logFeed(`🤖 пропозиція ШІ: «${m.data.name}» (${m.data.kind}) — чекає підтвердження`)
      qc.invalidateQueries({ queryKey: ['mood-proposals'] })
    }
    if (m.type === 'mood_proposal_accepted') {
      logFeed(`✅ пропозицію прийнято: «${m.data.name}» — ${m.data.by}`)
      qc.invalidateQueries({ queryKey: ['mood-proposals'] })
      qc.invalidateQueries({ queryKey: ['moods'] })
    }
    if (m.type === 'mood_proposal_rejected') {
      logFeed(`✖ пропозицію відхилено: «${m.data.name}» — ${m.data.by}`)
      qc.invalidateQueries({ queryKey: ['mood-proposals'] })
    }
    if (m.type === 'mood_created') {
      logFeed(`➕ створено «${m.data.name}» — ${m.data.by}`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    }
    if (m.type === 'mood_scheduled') {
      logFeed(m.data.status === 'cancelled'
        ? `🕒✕ розклад знято: «${m.data.name}»`
        : m.data.status === 'fired'
          ? `⏰ за розкладом увімкнено «${m.data.name}» (${m.data.at})`
          : `🕒 заплановано «${m.data.name}» на ${m.data.at}`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    }
    if (m.type === 'device_state' && devs[m.data.id as string]) {
      setDevs((p) => ({ ...p, [m.data.id as string]: {
        ...p[m.data.id as string], st: m.data.state as any } }))
    }
  })

  const refreshDevsNow = async () => {
    refreshDevs(await api.get('/rooms'))
  }

  /* ---------- дії ---------- */

  const activate = async (m: Mood) => {
    setBusy(true); setError('')
    try {
      const res: any = await api.post(`/moods/${m.id}/activate`)
      setResult(res)
      logFeed(`⚡ «${m.name}»: ${res.status}, applied ${res.applied.length}, skipped ${res.skipped.length}`)
      await refreshDevsNow()
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const deactivate = async () => {
    setBusy(true); setError('')
    try {
      const res: any = await api.post('/moods/deactivate')
      setResult(res)
      logFeed(`↩︎ відкат: ${res.mood ?? res.error ?? '—'} (${res.status})`)
      await refreshDevsNow()
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const remove = async (m: Mood) => {
    setBusy(true); setError('')
    try {
      await api.del(`/moods/${m.id}`)
      logFeed(`🗑 видалено «${m.name}»`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const unschedule = async (m: Mood) => {
    setBusy(true); setError('')
    try {
      await api.del(`/moods/${m.id}/schedule`)
      logFeed(`🕒✕ розклад знято: «${m.name}»`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* ---------- пропозиції ШІ (R11b) ---------- */

  const acceptProposal = async (p: MoodProposal) => {
    setBusy(true); setError('')
    try {
      await api.post(`/moods/proposals/${p.id}/accept`)
      logFeed(`✅ пропозицію прийнято: «${p.name}»`)
      qc.invalidateQueries({ queryKey: ['mood-proposals'] })
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const rejectProposal = async (p: MoodProposal) => {
    setBusy(true); setError('')
    try {
      await api.post(`/moods/proposals/${p.id}/reject`)
      logFeed(`✖ пропозицію відхилено: «${p.name}»`)
      qc.invalidateQueries({ queryKey: ['mood-proposals'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* R11: тіло POST /moods з форми (слоти з явним вибором + наслідки + розклад) */
  const buildPayload = () => {
    const items: MoodItem[] = []
    if (form.lights.on)
      items.push({ slot: 'lights', room_hint: form.lights.room,
                   params: { color: form.lights.color, brightness: form.lights.brightness },
                   devices: form.lights.devices })
    if (form.music.on && form.music.track.trim())
      items.push({ slot: 'music', params: { track: form.music.track, volume: form.music.volume },
                   devices: form.music.device ? [form.music.device] : [] })
    if (form.drink.on)
      items.push({ slot: 'drink', params: { drink: form.drink.drink, minutes: form.drink.minutes },
                   devices: form.drink.device ? [form.drink.device] : [] })
    if (form.movie.on && form.movie.title.trim())
      items.push({ slot: 'movie', params: { title: form.movie.title },
                   devices: form.movie.device ? [form.movie.device] : [] })
    return {
      name: form.name.trim() || 'Мій настрій', icon: form.icon || '✨',
      description: form.description, origin: 'user', items,
      actions: form.extra.filter((a) => a.device && a.action),
      schedule: form.schedule.on && form.schedule.date && form.schedule.time
        ? { date: form.schedule.date, time: form.schedule.time } : null,
    }
  }

  const createFromForm = async () => {
    setBusy(true); setError(''); setResult(null)
    try {
      const payload = buildPayload()
      const res: any = await api.post('/moods', payload)
      logFeed(`➕ створено «${payload.name}» (руками)` +
              (payload.schedule ? ` — заплановано на ${payload.schedule.date} ${payload.schedule.time}` : ''))
      setForm(emptyForm)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* дії-наслідки: зміна девайса/дії підставляє дефолти параметрів з маніфесту */
  const setExtra = (i: number, patch: Partial<ExtraAction>) => {
    setForm((f) => {
      const extra = f.extra.map((a, j) => j === i ? { ...a, ...patch } : a)
      if (patch.device !== undefined || patch.action !== undefined) {
        const t = devType(extra[i].device)
        const spec = (manifests as any)?.[t]?.actions?.[extra[i].action]
        const params: Record<string, any> = {}
        for (const [k, p] of Object.entries(spec?.params ?? {}))
          if ((p as any)?.default !== undefined) params[k] = (p as any).default
        extra[i] = { ...extra[i], params }
      }
      return { ...f, extra }
    })
  }

  const generate = async () => {
    setGenBusy(true); setGen(null); setError('')
    try {
      const res: any = await api.post('/moods/generate', { prompt })
      setGen(res)
      logFeed(`🤖 чернетка «${res.draft?.name}» (джерело: ${res.source})` +
              (res.draft?.schedule ? ` — на ${res.draft.schedule.date} ${res.draft.schedule.time}` : ''))
    } catch (e: any) { setError(errText(e)) }
    setGenBusy(false)
  }

  const saveGen = async () => {
    if (!gen?.draft) return
    setBusy(true); setError('')
    try {
      await api.post('/moods', { ...gen.draft, origin: 'ai' })
      logFeed(`➕ збережено ШІ-настрій «${gen.draft.name}»` +
              (gen.draft.schedule ? ` — на ${gen.draft.schedule.date} ${gen.draft.schedule.time}` : ''))
      setGen(null); setPrompt('')
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* ---------- рендер ---------- */

  const active = (moods as any[])?.find((m: Mood) => m.is_active)

  return (
    <div>
      <div className="card" style={{ marginBottom: 12 }}>
        <b>🧪 Настрої дому (A6 + R11)</b>
        <div className="dim" style={{ marginTop: 4 }}>
          Один клік = узгоджений стан дому: світло + музика + напій + фільм +
          дії-наслідки. Слот lights задає світло ВСЬОГО дому: кімнати, охоплені
          слотами, отримують запитаний вигляд, а увімкнене світло поза ними
          гаситься. Обраний девайс слота використовується саме той, який ви
          вибрали (якщо він недоступний — чесна нотатка і перший доступний).
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <span className="dim">Активний:</span>
          {active
            ? <span className="badge">{active.icon} {active.name}</span>
            : <span className="badge">—</span>}
          {active && <button className="btn ghost" disabled={busy} onClick={deactivate}>
            ⏹ Вимкнути (відкат)
          </button>}
        </div>
        {error && <div className="pg-error" style={{ marginTop: 8, padding: '6px 10px' }}>{error}</div>}
      </div>

      {/* ---------- пропозиції ШІ: Підтвердити / Відхилити ---------- */}
      {(proposals as MoodProposal[])?.length > 0 && (
        <div className="card" style={{ marginBottom: 12, borderColor: '#7c6' }}>
          <b>🤖 Пропозиції ШІ (чікають вашого підтвердження)</b>
          <div className="dim" style={{ marginTop: 2 }}>
            ШІ нічого не створює і не планує сам — лише пропонує. «Підтвердити»
            = настрій зʼявиться (або отримає розклад) через спільний валідатор.
          </div>
          {(proposals as MoodProposal[]).map((p) => {
            // kind=create: payload = нормалізований настрій {name, icon, items, schedule}
            // kind=schedule: payload = {mood_id, schedule}
            const it: MoodItem[] = p.kind === 'create'
              ? (p.payload?.items ?? [])
              : []
            const sched = p.payload?.schedule
            const icon = p.kind === 'create' ? (p.payload?.icon ?? '✨') : '🕒'
            const desc = p.kind === 'create' ? p.payload?.description : undefined
            return (
              <div key={p.id} className="prompt" style={{ marginTop: 8 }}>
                <div className="row">
                  <span className="mood-icon">{icon}</span>
                  <b>{p.name}</b>
                  <span className="badge">{p.kind === 'create' ? 'новий настрій' : 'розклад для існуючого'}</span>
                  {sched && <span className="chip">🕒 {sched.date} {sched.time}</span>}
                </div>
                {desc && <div className="dim">{desc}</div>}
                <div className="row chips" style={{ marginTop: 6 }}>
                  {it.map((x, i) => (
                    <span className="chip" key={i}>
                      {SLOT_ICON[x.slot] ?? '•'} {itemText(x)}
                      {x.devices?.length ? ` [${x.devices.map(devName).join(', ')}]` : ''}
                    </span>
                  ))}
                </div>
                {p.explanation && <div className="dim" style={{ marginTop: 4 }}>{p.explanation}</div>}
                <div className="row" style={{ marginTop: 6 }}>
                  <button className="btn" disabled={busy} onClick={() => acceptProposal(p)}>
                    ✅ Підтвердити
                  </button>
                  <button className="btn ghost" disabled={busy} onClick={() => rejectProposal(p)}>
                    ✖ Відхилити
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* ---------- галерея ---------- */}
      <div className="moods" style={{ marginBottom: 12 }}>
        {(moods as any[] ?? []).map((m: Mood) => (
          <div key={m.id} className={`mood-card${m.is_active ? ' mood-active' : ''}`}>
            <div className="row">
              <span className="mood-icon">{m.icon}</span>
              <b>{m.name}</b>
              <span className="badge">{m.origin}</span>
              {m.is_active && <span className="badge on">активний</span>}
              {m.schedule?.date && !m.is_active &&
                <span className="chip">🕒 {m.schedule.date} {m.schedule.time}</span>}
            </div>
            <div className="dim" style={{ margin: '4px 0 6px' }}>{m.description}</div>
            <div className="row chips">
              {m.items.map((it, i) => (
                <span className="chip" key={i}>
                  {SLOT_ICON[it.slot] ?? '•'} {itemText(it)}
                  {it.devices?.length ? ` [${it.devices.map(devName).join(', ')}]` : ''}
                </span>
              ))}
              {(m.actions ?? []).map((a, i) => (
                <span className="chip" key={`a${i}`}>
                  ⚙ {a.device}.{a.action}
                </span>
              ))}
            </div>
            <div className="row" style={{ marginTop: 8 }}>
              {!m.is_active && (
                <button className="btn" disabled={busy} onClick={() => activate(m)}>
                  ▶ Увімкнути
                </button>
              )}
              {m.schedule?.date && !m.is_active && (
                <button className="btn ghost" disabled={busy} onClick={() => unschedule(m)}
                        title="зняти з розкладу">
                  🕒✕
                </button>
              )}
              {m.origin !== 'default' && (
                <button className="btn ghost" disabled={busy} onClick={() => remove(m)}>
                  🗑
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {/* ---------- результат останньої активації ---------- */}
      {result && (
        <div className="card" style={{ marginBottom: 12 }}>
          <b>Остання дія: {result.mood ?? ''} <span className={`st-${result.status}`}>
            {result.status}</span></b>
          {result.applied && (
            <div style={{ marginTop: 6 }}>
              <span className="dim">applied ({result.applied.length}):</span>
              {result.applied.map((a: any, i: number) => (
                <div className="logline" key={i}>
                  <span className="on">✓</span> {a.device}.{a.action}
                  <span className="dim"> {JSON.stringify(a.params)}</span>
                </div>
              ))}
            </div>
          )}
          {result.skipped?.length > 0 && (
            <div style={{ marginTop: 6 }}>
              <span className="dim">skipped ({result.skipped.length}):</span>
              {result.skipped.map((s: any, i: number) => (
                <div className="logline" key={i}>
                  <span className="st-skipped">✗</span> {s.device}.{s.action}
                  <span className="dim"> — {s.errors?.[0]}</span>
                </div>
              ))}
            </div>
          )}
          {result.notes?.length > 0 && (
            <div className="dim" style={{ marginTop: 6 }}>
              notes: {result.notes.join(' | ')}
            </div>
          )}
        </div>
      )}

      <div className="grid2">
        {/* ---------- створення руками ---------- */}
        <div className="card">
          <b>Створити настрій</b>
          <div className="row" style={{ marginTop: 8 }}>
            <input placeholder="назва" value={form.name}
                   onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <input placeholder="короткий опис" style={{ flex: 1 }} value={form.description}
                   onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>
          {/* іконка — з фіксованого набору (без вільного емодзі-поля) */}
          <div className="row" style={{ marginTop: 6, gap: 4 }}>
            {ICONS.map((ic) => (
              <button key={ic} className={`btn ghost${form.icon === ic ? ' on' : ''}`}
                      style={{ padding: '2px 8px', opacity: form.icon === ic ? 1 : 0.55 }}
                      onClick={() => setForm({ ...form, icon: ic })}>
                {ic}
              </button>
            ))}
          </div>

          {/* ---------- слот lights: чекліст девайсів по кімнатах ---------- */}
          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.lights.on}
                     onChange={(e) => setForm({ ...form, lights: { ...form.lights, on: e.target.checked } })} />
              💡 світло
            </label>
            <div className="row">
              <select value={form.lights.room}
                      onChange={(e) => setForm({ ...form, lights: { ...form.lights, room: e.target.value } })}>
                <option value="">весь дім</option>
                {(rooms as any)?.rooms?.map((r: any) => (
                  <option key={r.id} value={r.name}>{r.name}</option>
                ))}
              </select>
              <span style={{
                display: 'inline-block', width: 16, height: 16, borderRadius: 4,
                background: COLOR_HEX[form.lights.color] ?? '#999', border: '1px solid #666' }} />
              <select value={form.lights.color}
                      onChange={(e) => setForm({ ...form, lights: { ...form.lights, color: e.target.value } })}>
                {colors.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
              <input type="number" min={1} max={100} style={{ width: 60 }} value={form.lights.brightness}
                     onChange={(e) => setForm({ ...form, lights: { ...form.lights, brightness: Number(e.target.value) } })} />%
            </div>
            {/* чекліст світла по кімнатах: порожньо = авто (усі в межах кімнати) */}
            <div className="dim" style={{ marginTop: 4 }}>
              девайси (порожньо = авто):
              <div className="row" style={{ gap: 10, flexWrap: 'wrap', marginTop: 2 }}>
                {devicesOfType('light').map((d) => (
                  <label key={d.id} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                    <input type="checkbox"
                           checked={form.lights.devices.includes(d.id)}
                           onChange={(e) => setForm({ ...form, lights: {
                             ...form.lights,
                             devices: e.target.checked
                               ? [...form.lights.devices, d.id]
                               : form.lights.devices.filter((x) => x !== d.id) } })} />
                    {d.name} <span className="dim" style={{ fontSize: 11 }}>({d.room})</span>
                  </label>
                ))}
                {devicesOfType('light').length === 0 && <span className="dim">— немає світла в домі</span>}
              </div>
            </div>
          </div>

          {/* ---------- music / drink / movie: вибір конкретного девайса ---------- */}
          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.music.on}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, on: e.target.checked } })} />
              🎵 музика
            </label>
            <div className="row">
              <input placeholder="трек / плейлист" value={form.music.track}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, track: e.target.value } })} />
              <input type="number" min={0} max={100} style={{ width: 60 }} value={form.music.volume}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, volume: Number(e.target.value) } })} />%
              <select value={form.music.device}
                      onChange={(e) => setForm({ ...form, music: { ...form.music, device: e.target.value } })}>
                <option value="">колонка: авто</option>
                {devicesOfType('speaker').map((d) => (
                  <option key={d.id} value={d.id}>{d.name} ({d.room})</option>
                ))}
              </select>
            </div>
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.drink.on}
                     onChange={(e) => setForm({ ...form, drink: { ...form.drink, on: e.target.checked } })} />
              ☕ напій
            </label>
            <div className="row">
              <select value={form.drink.drink}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, drink: e.target.value } })}>
                {drinks.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
              <input type="number" min={1} max={30} style={{ width: 60 }} value={form.drink.minutes}
                     onChange={(e) => setForm({ ...form, drink: { ...form.drink, minutes: Number(e.target.value) } })} />хв
              <select value={form.drink.device}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, device: e.target.value } })}>
                <option value="">кавоварка: авто</option>
                {devicesOfType('coffee').map((d) => (
                  <option key={d.id} value={d.id}>{d.name} ({d.room})</option>
                ))}
              </select>
            </div>
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.movie.on}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, on: e.target.checked } })} />
              📺 фільм
            </label>
            <div className="row">
              <input placeholder="назва" style={{ flex: 1 }} value={form.movie.title}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, title: e.target.value } })} />
              <select value={form.movie.device}
                      onChange={(e) => setForm({ ...form, movie: { ...form.movie, device: e.target.value } })}>
                <option value="">ТВ: авто</option>
                {devicesOfType('tv').map((d) => (
                  <option key={d.id} value={d.id}>{d.name} ({d.room})</option>
                ))}
              </select>
            </div>
          </div>

          {/* ---------- дії-наслідки (формат правил, спільний валідатор) ---------- */}
          <div className="slot-form">
            <div className="row">
              <span>⚙ додаткові дії (наслідки)</span>
              <button className="btn ghost" style={{ padding: '2px 8px' }}
                      onClick={() => setForm({ ...form, extra: [
                        ...form.extra, { device: '', action: '', params: {} } ]})}>
                + додати
              </button>
            </div>
            {form.extra.map((a, i) => {
              const t = devType(a.device)
              const actions = Object.keys((manifests as any)?.[t]?.actions ?? {})
              const pspec = (manifests as any)?.[t]?.actions?.[a.action]?.params ?? {}
              return (
                <div className="row" key={i} style={{ marginTop: 4 }}>
                  <select value={a.device}
                          onChange={(e) => setExtra(i, { device: e.target.value, action: '' })}>
                    <option value="">— девайс —</option>
                    {allDevices.map((d) => (
                      <option key={d.id} value={d.id}>{d.name} ({d.room})</option>
                    ))}
                  </select>
                  <select value={a.action}
                          onChange={(e) => setExtra(i, { action: e.target.value })}>
                    <option value="">— дія —</option>
                    {actions.map((x) => <option key={x} value={x}>{x}</option>)}
                  </select>
                  {Object.entries(pspec).map(([k, p]) => (
                    <span key={k} className="row" style={{ gap: 2 }}>
                      <span className="dim" style={{ fontSize: 11 }}>{k}</span>
                      <ParamInput spec={p} value={a.params[k]}
                                  onChange={(v) => setForm((f) => ({
                                    ...f, extra: f.extra.map((x, j) => j === i
                                      ? { ...x, params: { ...x.params, [k]: v } } : x) }))} />
                    </span>
                  ))}
                  <button className="btn ghost" style={{ padding: '2px 6px' }}
                          onClick={() => setForm({ ...form, extra: form.extra.filter((_, j) => j !== i) })}>
                    ✕
                  </button>
                </div>
              )
            })}
            {form.extra.length > 0 && (
              <div className="dim" style={{ marginTop: 4 }}>
                виконуються рушієм при активації; валідація — спільне ядро
                валідатора (маніфести + RBAC)
              </div>
            )}
          </div>

          {/* ---------- планування на дату/час ---------- */}
          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.schedule.on}
                     onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, on: e.target.checked } })} />
              🕒 запланувати на дату/час
            </label>
            {form.schedule.on && (
              <div className="row">
                <input type="date" value={form.schedule.date}
                       onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, date: e.target.value } })} />
                <input type="time" value={form.schedule.time}
                       onChange={(e) => setForm({ ...form, schedule: { ...form.schedule, time: e.target.value } })} />
              </div>
            )}
          </div>

          {/* ---------- живе превʼю ---------- */}
          <div className="prompt" style={{ marginTop: 10 }}>
            <b>Превʼю</b>
            <div className="row chips" style={{ marginTop: 6 }}>
              {form.lights.on && (
                <span className="chip">
                  <span style={{
                    display: 'inline-block', width: 12, height: 12, borderRadius: 3,
                    background: COLOR_HEX[form.lights.color] ?? '#999', marginRight: 4 }} />
                  {form.lights.color}·{form.lights.brightness}%
                  {form.lights.devices.length
                    ? ` → ${form.lights.devices.map(devName).join(', ')}`
                    : ` → ${form.lights.room || 'весь дім'}`}
                </span>
              )}
              {form.music.on && form.music.track.trim() && (
                <span className="chip">🎵 {form.music.track}·vol {form.music.volume}
                  {form.music.device ? ` → ${devName(form.music.device)}` : ''}</span>
              )}
              {form.drink.on && (
                <span className="chip">☕ {form.drink.drink}·{form.drink.minutes}хв
                  {form.drink.device ? ` → ${devName(form.drink.device)}` : ''}</span>
              )}
              {form.movie.on && form.movie.title.trim() && (
                <span className="chip">📺 {form.movie.title}
                  {form.movie.device ? ` → ${devName(form.movie.device)}` : ''}</span>
              )}
              {form.extra.map((a, i) => a.device && a.action && (
                <span className="chip" key={`x${i}`}>⚙ {a.device}.{a.action}</span>
              ))}
              {form.schedule.on && form.schedule.date && (
                <span className="chip">🕒 {form.schedule.date} {form.schedule.time}</span>
              )}
            </div>
          </div>

          <button className="btn" style={{ marginTop: 10 }} disabled={busy} onClick={createFromForm}>
            💾 Зберегти настрій
          </button>
        </div>

        {/* ---------- ШІ-генерація ---------- */}
        <div className="card">
          <b>🤖 Створити з ШІ</b>
          <div className="dim" style={{ marginTop: 4 }}>
            Опиши настрій словами — модель зберіть чернетку (LLM офлайн →
            детермінований fallback за ключовими словами). Можна назвати свято
            або дату («різдвяний вечір 25 грудня») — чернетка одразу містить
            розклад, і настрій увімкнеться сам. Чернетку видно нижче, у БД
            нічого не пишеться, поки не натиснеш «Зберегти».
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <input placeholder="напр.: тихий вечір для двох з фільмом" style={{ flex: 1 }}
                   value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            <button className="btn" disabled={genBusy || !prompt.trim()} onClick={generate}>
              {genBusy ? '…думає' : '✨ Згенерувати'}
            </button>
          </div>

          {gen && (
            <div className="prompt" style={{ marginTop: 10 }}>
              <div className="row">
                <span className="mood-icon">{gen.draft.icon}</span>
                <b>{gen.draft.name}</b>
                <span className="badge">{gen.source}</span>
                {gen.draft.schedule &&
                  <span className="chip">🕒 {gen.draft.schedule.date} {gen.draft.schedule.time}</span>}
              </div>
              <div className="dim">{gen.draft.description}</div>
              <div className="row chips" style={{ marginTop: 6 }}>
                {gen.draft.items.map((it: MoodItem, i: number) => (
                  <span className="chip" key={i}>{SLOT_ICON[it.slot]} {itemText(it)}</span>
                ))}
              </div>
              {gen.explanation && <div className="dim" style={{ marginTop: 6 }}>{gen.explanation}</div>}
              {gen.errors?.length > 0 && (
                <div className="pg-error" style={{ marginTop: 6, padding: '4px 8px' }}>
                  {gen.errors.join('; ')}
                </div>
              )}
              {gen.warnings?.length > 0 && (
                <div className="dim" style={{ marginTop: 6 }}>
                  ⚠ {gen.warnings.join('; ')}
                </div>
              )}
              <button className="btn" style={{ marginTop: 8 }} disabled={busy} onClick={saveGen}>
                💾 Зберегти чернетку
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="grid2" style={{ marginTop: 12 }}>
        {/* ---------- живі девайси ---------- */}
        <div className="card">
          <b>Живі стани (слоти настроїв)</b>
          <div className="devices" style={{ marginTop: 8 }}>
            {Object.entries(devs).map(([id, d]) => (
              <div className="dev" key={id}>
                <div className="name">{d.name}</div>
                <div className="val">{devSummary(d.type, d.st)}</div>
              </div>
            ))}
            {Object.keys(devs).length === 0 && <span className="dim">…завантаження</span>}
          </div>
        </div>

        {/* ---------- подієвий лог ---------- */}
        <div className="card">
          <b>Подієвий лог (WS, живий)</b>
          {feed.length === 0 && (
            <div className="dim" style={{ marginTop: 6 }}>
              Порожньо — події прилітають тут у реальному часі.
            </div>
          )}
          {feed.map((f, i) => (
            <div className="logline" key={i}>
              <span className="dim">{f.ts}</span> {f.text}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
