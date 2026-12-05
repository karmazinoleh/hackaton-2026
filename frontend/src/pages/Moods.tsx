import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { api, MeDto } from '../api/client'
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
  const room = it.room_hint ? ` (${englishText(it.room_hint)})` : ''
  switch (it.slot) {
    case 'lights':
      return `${englishText(p.color)} · ${p.brightness}%${room}`
    case 'music':
      return `${englishText(p.track)} · vol ${p.volume}${room}`
    case 'drink':
      return `${englishText(p.drink)} · ${p.minutes} min${room}`
    case 'movie':
      return `${englishText(p.title)}${room}`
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
  music: { on: boolean; room: string; track: string; volume: number }
  drink: { on: boolean; room: string; drink: string; minutes: number }
  movie: { on: boolean; room: string; title: string }
}

const emptyForm: FormState = {
  name: '', icon: '✨', description: '',
  lights: { on: true, room: 'Living Room', color: 'warm_gold', brightness: 60 },
  music: { on: true, room: '', track: '', volume: 35 },
  drink: { on: true, room: '', drink: 'cacao', minutes: 8 },
  movie: { on: false, room: '', title: '' },
}

export default function Moods() {
  const qc = useQueryClient()
  const [result, setResult] = useState<any | null>(null)
  const [error, setError] = useState('')
  const [devs, setDevs] = useState<Record<string, { name: string; type: string; st: any }>>({})
  const [form, setForm] = useState<FormState>(emptyForm)
  const [editing, setEditing] = useState<Mood | null>(null)
  const [prompt, setPrompt] = useState('')
  const [gen, setGen] = useState<any | null>(null)
  const [genBusy, setGenBusy] = useState(false)
  const [busy, setBusy] = useState(false)

  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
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

  useHomeWs((m) => {
    if (m.type === 'mood_changed' || m.type === 'mood_created') {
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
      await refreshDevsNow()
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  const remove = async (m: Mood) => {
    setBusy(true); setError('')
    try {
      await api.del(`/moods/${m.id}`)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* ---------- форма: створення НОВОГО настрою або редагування існуючого ---------- */

  const formFromMood = (m: Mood): FormState => {
    const f: FormState = {
      name: m.name, icon: m.icon, description: m.description,
      lights: { on: false, room: '', color: 'warm_gold', brightness: 60 },
      music: { on: false, room: '', track: '', volume: 35 },
      drink: { on: false, room: '', drink: 'espresso', minutes: 8 },
      movie: { on: false, room: '', title: '' },
    }
    for (const it of m.items ?? []) {
      const p = it.params ?? {}
      if (it.slot === 'lights')
        f.lights = { on: true, room: it.room_hint ?? '',
                     color: String(p.color ?? 'warm_gold'),
                     brightness: Number(p.brightness ?? 60) }
      if (it.slot === 'music')
        f.music = { on: true, room: it.room_hint ?? '',
                    track: String(p.track ?? ''), volume: Number(p.volume ?? 35) }
      if (it.slot === 'drink')
        f.drink = { on: true, room: it.room_hint ?? '',
                    drink: String(p.drink ?? 'espresso'), minutes: Number(p.minutes ?? 8) }
      if (it.slot === 'movie')
        f.movie = { on: true, room: it.room_hint ?? '', title: String(p.title ?? '') }
    }
    return f
  }

  const startEdit = (m: Mood) => {
    setEditing(m)
    setForm(formFromMood(m))
    setError(''); setResult(null)
    // форма живе нижче галереї — одразу ведемо очі туди
    setTimeout(() =>
      document.getElementById('mood-form')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50)
  }

  const cancelEdit = () => {
    setEditing(null)
    setForm(emptyForm)
    setError('')
  }

  const canEdit = (m: Mood): boolean =>
    me?.role === 'owner' || (m.created_by != null && m.created_by === me?.id)

  const saveForm = async () => {
    setBusy(true); setError(''); setResult(null)
    const items: MoodItem[] = []
    if (form.lights.on)
      items.push({ slot: 'lights', room_hint: form.lights.room,
                   params: { color: form.lights.color, brightness: form.lights.brightness } })
    if (form.music.on && form.music.track.trim())
      items.push({ slot: 'music', room_hint: form.music.room,
                   params: { track: form.music.track, volume: form.music.volume } })
    if (form.drink.on)
      items.push({ slot: 'drink', room_hint: form.drink.room,
                   params: { drink: form.drink.drink, minutes: form.drink.minutes } })
    if (form.movie.on && form.movie.title.trim())
      items.push({ slot: 'movie', room_hint: form.movie.room,
                   params: { title: form.movie.title } })
    const body = {
      name: form.name.trim() || 'My Mood', icon: form.icon || '✨',
      description: form.description, items,
    }
    try {
      if (editing) {
        await api.put(`/moods/${editing.id}`, body)
      } else {
        await api.post('/moods', { ...body, origin: 'user' })
      }
      setForm(emptyForm)
      setEditing(null)
      qc.invalidateQueries({ queryKey: ['moods'] })
    } catch (e: any) { setError(errText(e)) }
    setBusy(false)
  }

  /* прев'ю резолвера: ЯКІ конкретні девайси вразить кожен увімкнений слот */
  const slotTargets = (slot: string, room: string): string[] => {
    const type: Record<string, string> = {
      lights: 'light', music: 'speaker', drink: 'coffee', movie: 'tv',
    }
    let list = devices.filter((d) => d.dev.type === type[slot])
    const r = (room || '').trim().toLowerCase()
    if (r)
      list = list.filter((d) =>
        d.room.name.toLowerCase().includes(r) || r.includes(d.room.name.toLowerCase()))
    return list.map((d) => englishText(d.dev.name))
  }

  const Targets = ({ slot, room }: { slot: string; room: string }) => {
    const names = slotTargets(slot, room)
    if (names.length === 0)
      return <span className="dim" style={{ fontSize: 11 }}>→ no matching device in this home</span>
    return <span className="dim" style={{ fontSize: 11 }}>→ {names.join(', ')}</span>
  }

  const RoomSelect = ({ value, onChange }: {
    value: string; onChange: (v: string) => void
  }) => (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">Whole home</option>
      {(rooms as any)?.rooms?.map((r: any) => (
        <option key={r.id} value={r.name}>{r.name}</option>
      ))}
    </select>
  )

  const generate = async () => {
    setGenBusy(true); setGen(null); setError('')
    try {
      const res: any = await api.post('/moods/generate', { prompt })
      setGen(res)
    } catch (e: any) { setError(errText(e)) }
    setGenBusy(false)
  }

  const saveGen = async () => {
    if (!gen?.draft) return
    setBusy(true); setError('')
    try {
      await api.post('/moods', { ...gen.draft, origin: 'ai', tokens: gen.tokens ?? 0 })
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
              {canEdit(m) && (
                <button className="btn ghost" disabled={busy}
                        title={m.origin === 'default'
                          ? 'Edit this built-in preset (owner)'
                          : 'Edit this mood'}
                        onClick={() => startEdit(m)}>
                  ✎ EDIT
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
        {/* ---------- створення руками / редагування ---------- */}
        <div className="card" id="mood-form">
          <b>{editing ? `✎ EDIT MOOD${editing.origin === 'default' ? ' (built-in preset)' : ''}` : 'CREATE A MOOD'}</b>
          {editing && (
            <div className="dim" style={{ marginTop: 4 }}>
              Saving changes to “{englishText(editing.name)}” — the updated preset
              survives restarts.
            </div>
          )}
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
              <RoomSelect value={form.lights.room}
                          onChange={(v) => setForm({ ...form, lights: { ...form.lights, room: v } })} />
              <select value={form.lights.color}
                      onChange={(e) => setForm({ ...form, lights: { ...form.lights, color: e.target.value } })}>
                {colors.map((c) => <option key={c} value={c}>{englishText(c)}</option>)}
              </select>
              <input type="number" min={1} max={100} style={{ width: 60 }} value={form.lights.brightness}
                     onChange={(e) => setForm({ ...form, lights: { ...form.lights, brightness: Number(e.target.value) } })} />%
            </div>
            {form.lights.on && <Targets slot="lights" room={form.lights.room} />}
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.music.on}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, on: e.target.checked } })} />
              <SlotIcon slot="music" state={form.music.on ? 'on' : 'off'} /> Music
            </label>
            <div className="row">
              <RoomSelect value={form.music.room}
                          onChange={(v) => setForm({ ...form, music: { ...form.music, room: v } })} />
              <input placeholder="Track / playlist" style={{ flex: 1 }} value={form.music.track}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, track: e.target.value } })} />
              <input type="number" min={0} max={100} style={{ width: 60 }} value={form.music.volume}
                     onChange={(e) => setForm({ ...form, music: { ...form.music, volume: Number(e.target.value) } })} />%
            </div>
            {form.music.on && form.music.track.trim() && <Targets slot="music" room={form.music.room} />}
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.drink.on}
                     onChange={(e) => setForm({ ...form, drink: { ...form.drink, on: e.target.checked } })} />
              <SlotIcon slot="drink" state={form.drink.on ? 'on' : 'off'} /> Drink
            </label>
            <div className="row">
              <RoomSelect value={form.drink.room}
                          onChange={(v) => setForm({ ...form, drink: { ...form.drink, room: v } })} />
              <select value={form.drink.drink}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, drink: e.target.value } })}>
                {drinks.map((d) => <option key={d} value={d}>{englishText(d)}</option>)}
              </select>
              <input type="number" min={1} max={30} style={{ width: 60 }} value={form.drink.minutes}
                      onChange={(e) => setForm({ ...form, drink: { ...form.drink, minutes: Number(e.target.value) } })} /> min
            </div>
            {form.drink.on && <Targets slot="drink" room={form.drink.room} />}
          </div>

          <div className="slot-form">
            <label>
              <input type="checkbox" checked={form.movie.on}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, on: e.target.checked } })} />
              <SlotIcon slot="movie" state={form.movie.on ? 'on' : 'off'} /> Movie
            </label>
            <div className="row">
              <RoomSelect value={form.movie.room}
                          onChange={(v) => setForm({ ...form, movie: { ...form.movie, room: v } })} />
              <input placeholder="Title" style={{ flex: 1 }} value={form.movie.title}
                     onChange={(e) => setForm({ ...form, movie: { ...form.movie, title: e.target.value } })} />
            </div>
            {form.movie.on && form.movie.title.trim() && <Targets slot="movie" room={form.movie.room} />}
          </div>

          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn" disabled={busy} onClick={saveForm}>
              {editing ? 'SAVE CHANGES' : 'SAVE MOOD'}
            </button>
            {editing && (
              <button className="btn ghost" disabled={busy} onClick={cancelEdit}>
                CANCEL
              </button>
            )}
          </div>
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

      {/* ---------- живі девайси ---------- */}
      <div className="card" style={{ marginTop: 12 }}>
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
    </div>
  )
}
