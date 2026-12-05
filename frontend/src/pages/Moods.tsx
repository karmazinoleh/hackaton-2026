import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { api } from '../api/client'
import { useHomeWs } from '../api/ws'
import { actionHuman, deviceEntries } from '../api/labels'
import { Pix } from '../pix'
import { englishError, englishText } from '../i18n'

/* =====================================================================
   НАСТРОЇ ДОМУ (A6, docs/MOODS_PLAN.md) — pixel-terminal редакція.

   Галерея настроїв → активація одним кліком → видно усе, що зробив рушій:
   applied/skipped (з RBAC-поясненнями) → живі стани девайсів по WS →
   подієвий лог. Плюс: створення руками і «опиши настрій — ШІ зберіть».
   Палітри кольорів/напоїв тягнуться з МАНІФЕСТІВ девайсів (/devices/manifests).
   ===================================================================== */

type MoodItem = { slot: string; room_hint?: string; params: Record<string, unknown> }
type Mood = {
  id: number; name: string; icon: string; description: string
  items: MoodItem[]; origin: string; created_by: number | null; is_active: boolean
}

const errText = (e: any): string => {
  const d = e?.data?.detail
  if (typeof d === 'string') return d
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return englishError(e?.message, 'Unknown error')
}

// слоти настрою — піксельними іконками (замість емодзі)
const SLOT_PIX: Record<string, string> = {
  lights: 'light', music: 'speaker', drink: 'coffee', movie: 'tv',
}
function SlotIcon({ slot, state = 'text' as const }: { slot: string; state?: 'text' | 'on' | 'off' }) {
  return <Pix name={SLOT_PIX[slot] ?? 'grid'} state={state} size={12} />
}

function itemText(it: MoodItem): string {
  const p = it.params
  switch (it.slot) {
    case 'lights':
      return `${englishText(p.color)} · ${p.brightness}%${it.room_hint ? ` (${englishText(it.room_hint)})` : ''}`
    case 'music':
      return `${englishText(p.track)} · vol ${p.volume}`
    case 'drink':
      return `${englishText(p.drink)} · ${p.minutes} min`
    case 'movie':
      return englishText(p.title)
    default:
      return it.slot
  }
}

/* короткий опис стану девайса для «живої» панелі */
function devSummary(type: string, st: any): string {
  switch (type) {
    case 'light':
      return st.power === 'on' ? `🔥 ${englishText(st.color)} ${Math.round(st.brightness)}%` : 'Off'
    case 'speaker':
      return st.playing ? `▶ ${englishText(st.track)} (vol ${Math.round(st.volume)})` : 'Silent'
    case 'coffee':
      return st.brewing ? ` Brewing ${englishText(st.drink)} (${Math.round(st.minutes_left)} min)` : 'Idle'
    case 'tv':
      return st.playing ? `▶ ${englishText(st.title)}` : 'Off'
    default:
      return st.power ?? ''
  }
}

type FormState = {
  name: string; icon: string; description: string
  lights: { on: boolean; room: string; color: string; brightness: number }
  music: { on: boolean; track: string; volume: number }
  drink: { on: boolean; drink: string; minutes: number }
  movie: { on: boolean; title: string }
}

const emptyForm: FormState = {
  name: '', icon: '✨', description: '',
  lights: { on: true, room: 'Living Room', color: 'warm_gold', brightness: 60 },
  music: { on: true, track: '', volume: 35 },
  drink: { on: true, drink: 'cacao', minutes: 8 },
  movie: { on: false, title: '' },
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
  // своя пара ключів: ключ ['rooms'] у Dashboard має queryFn без return
  // (дані undefined) — не додаємось до «отруєного» кешу react-query
  const { data: rooms } = useQuery({
    queryKey: ['moods-rooms'], queryFn: () => api.get('/rooms'),
  })
  const { data: manifests } = useQuery({
    queryKey: ['manifests'], queryFn: () => api.get('/devices/manifests'),
  })
  const devices = useMemo(() => deviceEntries(rooms), [rooms])

  const colors: string[] = manifests?.light?.state?.color?.values ?? ['warm_gold']
  const drinks: string[] =
    manifests?.coffee?.actions?.brew?.params?.drink?.values ?? ['espresso']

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
      logFeed(`${m.data.is_active ? '🟢' : '⚪'} ${m.data.icon} “${englishText(m.data.name)}” ` +
              `${m.data.is_active ? `activated (${m.data.status ?? 'ok'})` : 'deactivated'} — ${englishText(m.data.by)}`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    }
    if (m.type === 'mood_created') {
      logFeed(`➕ Created “${englishText(m.data.name)}” — ${englishText(m.data.by)}`)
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
      logFeed(`⚡ “${englishText(m.name)}”: ${res.status}, applied ${res.applied.length}, skipped ${res.skipped.length}`)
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
      logFeed(`↩︎ Restored: ${englishText(res.mood ?? res.error ?? '—')} (${res.status})`)
      await refreshDevsNow()
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const remove = async (m: Mood) => {
    setBusy(true); setError('')
    try {
      await api.del(`/moods/${m.id}`)
      logFeed(`🗑 Deleted “${englishText(m.name)}”`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const createFromForm = async () => {
    setBusy(true); setError(''); setResult(null)
    const items: MoodItem[] = []
    if (form.lights.on)
      items.push({ slot: 'lights', room_hint: form.lights.room,
                   params: { color: form.lights.color, brightness: form.lights.brightness } })
    if (form.music.on && form.music.track.trim())
      items.push({ slot: 'music', params: { track: form.music.track, volume: form.music.volume } })
    if (form.drink.on)
      items.push({ slot: 'drink', params: { drink: form.drink.drink, minutes: form.drink.minutes } })
    if (form.movie.on && form.movie.title.trim())
      items.push({ slot: 'movie', params: { title: form.movie.title } })
    try {
      await api.post('/moods', {
        name: form.name.trim() || 'My Mood', icon: form.icon || '✨',
        description: form.description, origin: 'user', items,
      })
      logFeed(`➕ Created “${form.name.trim() || 'My Mood'}” (manually)`)
      setForm(emptyForm)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const generate = async () => {
    setGenBusy(true); setGen(null); setError('')
    try {
      const res: any = await api.post('/moods/generate', { prompt })
      setGen(res)
      logFeed(`🤖 Draft “${englishText(res.draft?.name)}” (source: ${res.source})`)
    } catch (e: any) { setError(errText(e)) }
    setGenBusy(false)
  }

  const saveGen = async () => {
    if (!gen?.draft) return
    setBusy(true); setError('')
    try {
      await api.post('/moods', { ...gen.draft, origin: 'ai', tokens: gen.tokens ?? 0 })
      logFeed(`➕ Saved AI mood “${englishText(gen.draft.name)}”`)
      setGen(null); setPrompt('')
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* ---------- рендер ---------- */

  const active = (moods as any[])?.find((m: Mood) => m.is_active)

  return (
    <div>
      <div className="sec-title">══════ <b>HOME MOODS</b> ══════
        <span style={{ float: 'right' }}>
          Lights + music + drink + movie — one click
        </span>
      </div>

      <div className="card" style={{ marginBottom: 12 }}>
        <div className="row">
          <span className="dim">Active:</span>
          {active
            ? <span className="badge on">{active.icon} {englishText(active.name)}</span>
            : <span className="badge">—</span>}
          {active && <button className="btn ghost" disabled={busy} onClick={deactivate}>
            ⏹ RESTORE (return to previous state)
          </button>}
        </div>
        <div className="dim" style={{ marginTop: 6 }}>
          The lights slot controls lighting across the WHOLE home: rooms matching
          the room hint get the requested look, and lights elsewhere are turned off.
          The applied/skipped lists show actions skipped due to permissions (RBAC),
          rather than silently ignored.
        </div>
        {error && <div className="pg-error" style={{ marginTop: 8, padding: '6px 10px' }}>{error}</div>}
      </div>

      {/* ---------- галерея ---------- */}
      <div className="moods" style={{ marginBottom: 12 }}>
        {(moods as any[] ?? []).map((m: Mood) => (
          <div key={m.id} className={`mood-card${m.is_active ? ' mood-active' : ''}`}>
            <div className="row">
              <span className="mood-icon">{m.icon}</span>
              <b>{englishText(m.name)}</b>
              <span className={`tag ${m.origin === 'default' ? '' : 'origin'}`}>{m.origin}</span>
              {m.is_active && <span className="tag learned">ACTIVE</span>}
            </div>
            <div className="dim" style={{ margin: '4px 0 6px' }}>{englishText(m.description)}</div>
            <div className="row chips">
              {m.items.map((it, i) => (
                <span className="chip" key={i}>
                  <SlotIcon slot={it.slot} /> {itemText(it)}
                </span>
              ))}
            </div>
            <div className="row" style={{ marginTop: 8 }}>
              {!m.is_active && (
                <button className="btn" disabled={busy} onClick={() => activate(m)}>
                  ▶ ACTIVATE
                </button>
              )}
              {m.origin !== 'default' && (
                <button className="btn ghost" disabled={busy} onClick={() => remove(m)}>
                  ✕
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {/* ---------- результат останньої активації ---------- */}
      {result && (
        <div className="card" style={{ marginBottom: 12 }}>
          <b>Last action: {englishText(result.mood ?? '')} <span className={`st-${result.status}`}>
            {result.status}</span></b>
          {result.applied && (
            <div style={{ marginTop: 6 }}>
              <span className="dim">applied ({result.applied.length}):</span>
              {result.applied.map((a: any, i: number) => (
                <div className="logline" key={i}>
                  <span className="on">✓</span> {actionHuman(devices, a)}
                </div>
              ))}
            </div>
          )}
          {result.skipped?.length > 0 && (
            <div style={{ marginTop: 6 }}>
              <span className="dim">skipped ({result.skipped.length}):</span>
              {result.skipped.map((s: any, i: number) => (
                <div className="logline" key={i}>
                  <span className="st-skipped">✗</span> {actionHuman(devices, s)}
                  <span className="dim"> — {englishError(s.errors?.[0], 'Action skipped due to validation or permissions.')}</span>
                </div>
              ))}
            </div>
          )}
          {result.notes?.length > 0 && (
            <div className="dim" style={{ marginTop: 6 }}>
              notes: {englishError(result.notes.join(' | '), 'Additional action notes are available.')}
            </div>
          )}
        </div>
      )}

      <div className="grid2">
        {/* ---------- створення руками ---------- */}
        <div className="card">
          <b>CREATE A MOOD</b>
          <div className="row" style={{ marginTop: 8 }}>
            <input placeholder="Name" value={form.name}
                   onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <input placeholder="✨" style={{ width: 40 }} value={form.icon}
                   onChange={(e) => setForm({ ...form, icon: e.target.value })} />
            <input placeholder="Short description" style={{ flex: 1 }} value={form.description}
                   onChange={(e) => setForm({ ...form, description: e.target.value })} />
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.lights.on}
                     onChange={(e) => setForm({ ...form, lights: { ...form.lights, on: e.target.checked } })} />
              <SlotIcon slot="lights" state={form.lights.on ? 'on' : 'off'} /> Lights
            </label>
            <div className="row">
              <select value={form.lights.room}
                      onChange={(e) => setForm({ ...form, lights: { ...form.lights, room: e.target.value } })}>
                <option value="">Whole home</option>
                {(rooms as any)?.rooms?.map((r: any) => (
                  <option key={r.id} value={r.name}>{r.name}</option>
                ))}
              </select>
              <select value={form.lights.color}
                      onChange={(e) => setForm({ ...form, lights: { ...form.lights, color: e.target.value } })}>
                {colors.map((c) => <option key={c} value={c}>{englishText(c)}</option>)}
              </select>
              <input type="number" min={1} max={100} style={{ width: 60 }} value={form.lights.brightness}
                     onChange={(e) => setForm({ ...form, lights: { ...form.lights, brightness: Number(e.target.value) } })} />%
            </div>
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.music.on}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, on: e.target.checked } })} />
              <SlotIcon slot="music" state={form.music.on ? 'on' : 'off'} /> Music
            </label>
            <div className="row">
              <input placeholder="Track / playlist" value={form.music.track}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, track: e.target.value } })} />
              <input type="number" min={0} max={100} style={{ width: 60 }} value={form.music.volume}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, volume: Number(e.target.value) } })} />%
            </div>
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.drink.on}
                     onChange={(e) => setForm({ ...form, drink: { ...form.drink, on: e.target.checked } })} />
              <SlotIcon slot="drink" state={form.drink.on ? 'on' : 'off'} /> Drink
            </label>
            <div className="row">
              <select value={form.drink.drink}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, drink: e.target.value } })}>
                {drinks.map((d) => <option key={d} value={d}>{englishText(d)}</option>)}
              </select>
              <input type="number" min={1} max={30} style={{ width: 60 }} value={form.drink.minutes}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, minutes: Number(e.target.value) } })} /> min
            </div>
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.movie.on}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, on: e.target.checked } })} />
              <SlotIcon slot="movie" state={form.movie.on ? 'on' : 'off'} /> Movie
            </label>
            <div className="row">
              <input placeholder="Title" style={{ flex: 1 }} value={form.movie.title}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, title: e.target.value } })} />
            </div>
          </div>

          <button className="btn" style={{ marginTop: 10 }} disabled={busy} onClick={createFromForm}>
            SAVE MOOD
          </button>
        </div>

        {/* ---------- ШІ-генерація ---------- */}
        <div className="card">
          <b>CREATE WITH AI</b>
          <div className="dim" style={{ marginTop: 4 }}>
            Describe a mood in your own words and the model will draft it. If the
            LLM is offline, a deterministic keyword-based fallback is used. Nothing
            is saved until you choose Save.
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <input placeholder="e.g. a quiet movie night for two" style={{ flex: 1 }}
                   value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            <button className="btn" disabled={genBusy || !prompt.trim()} onClick={generate}>
              {genBusy ? '…thinking' : '✨ GENERATE'}
            </button>
          </div>

          {gen && (
            <div className="prompt" style={{ marginTop: 10 }}>
              <div className="row">
                <span className="mood-icon">{gen.draft.icon}</span>
                <b>{englishText(gen.draft.name)}</b>
                <span className="badge">{gen.source}</span>
              </div>
              <div className="dim">{englishError(englishText(gen.draft.description), 'AI-generated mood description.')}</div>
              <div className="row chips" style={{ marginTop: 6 }}>
                {gen.draft.items.map((it: MoodItem, i: number) => (
                  <span className="chip" key={i}><SlotIcon slot={it.slot} /> {itemText(it)}</span>
                ))}
              </div>
              {gen.explanation && <div className="dim" style={{ marginTop: 6 }}>
                {englishError(gen.explanation, 'AI-generated mood explanation.')}
              </div>}
              {gen.errors?.length > 0 && (
                <div className="pg-error" style={{ marginTop: 6, padding: '4px 8px' }}>
                  {englishError(gen.errors.join('; '), 'Some mood actions could not be generated.')}
                </div>
              )}
              {gen.warnings?.length > 0 && (
                <div className="dim" style={{ marginTop: 6 }}>
                  ⚠ {englishError(gen.warnings.join('; '), 'Some generated actions may need review.')}
                </div>
              )}
              <button className="btn" style={{ marginTop: 8 }} disabled={busy} onClick={saveGen}>
                SAVE DRAFT
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="grid2" style={{ marginTop: 12 }}>
        {/* ---------- живі девайси ---------- */}
        <div className="card">
          <b>LIVE STATES (mood slots · WS)</b>
          <div className="devices" style={{ marginTop: 8 }}>
            {Object.entries(devs).map(([id, d]) => (
              <div className="dev" key={id}>
                <div className="name">{d.name}</div>
                <div className="val">{devSummary(d.type, d.st)}</div>
              </div>
            ))}
            {Object.keys(devs).length === 0 && <span className="dim">…Loading</span>}
          </div>
        </div>

        {/* ---------- подієвий лог ---------- */}
        <div className="card">
          <b>EVENT LOG (WS · LIVE)</b>
          {feed.length === 0 && (
            <div className="dim" style={{ marginTop: 6 }}>
              Nothing here yet — events will appear in real time.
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
