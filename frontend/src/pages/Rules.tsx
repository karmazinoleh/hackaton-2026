import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, can, MeDto, roomUa, DeviceDto, RoomDto } from '../api/client'
import { useRooms } from '../api/live'
import { Pix } from '../pix'

// ── ПРАВИЛА (A1a) ──────────────────────────────────────────────────
// Список з бейджами mandatory/dynamic · toggle is_active · редактор
// (cron-помічник, умови, дії З МАНІФЕСТІВ, ContextGuard для dynamic) ·
// «Перевірити» → POST /rules/validate · лог виконань по кліку.

type RuleDto = {
  id: string; name: string; type: 'mandatory' | 'dynamic'; origin: string
  is_active: boolean; trigger: any; actions: any[]; conditions?: any[]
  context_guard?: any; validity?: any; mode?: string; priority: number
  explanation?: string
}

const OPS = ['eq', 'ne', 'gt', 'lt', 'gte', 'lte', 'in'] as const
const DAY_LBL = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб']

// ── людське представлення тригера/дій ───────────────────────────
function cronHuman(cron: string): string {
  const parts = cron.trim().split(/\s+/)
  if (parts.length < 5) return cron
  const [m, h, , , dow] = parts
  const time = `${h.length === 2 ? h : '0' + h}:${m.length === 2 ? m : '0' + m}`
  let when = 'щодня'
  if (dow === '1-5' || dow === '1,2,3,4,5') when = 'пн–пт'
  else if (dow === '6,0' || dow === '0,6') when = 'сб–нд'
  else if (dow === '*') when = 'щодня'
  else when = dow.split(',').map((d) => DAY_LBL[Number(d) % 7] ?? d).join(',')
  return `${when} о ${time}`
}

function trigHuman(r: RuleDto): string {
  const t = r.trigger ?? {}
  if (t.kind === 'time') return `⏰ ${cronHuman(t.cron ?? '')}`
  if (t.kind === 'telemetry') return `📡 ${t.device}.${t.field} ${t.op} ${JSON.stringify(t.value)}`
  return '?'
}

function actionsHuman(actions: any[]): string {
  return (actions ?? []).map((a) =>
    `${a.device}.${a.action}(${Object.entries(a.params ?? {})
      .map(([k, v]) => `${k}=${String(v)}`).join(', ')})`).join(' → ')
}

function guardHuman(g: any): { label: string; cls: string } | null {
  if (!g) return null
  const src = g.source ?? 'learning'
  if (src === 'learned') return { label: `guard: вивчено автоматично (${g.samples ?? '?'} дн.)`, cls: 'learned' }
  if (src === 'manual') return { label: 'guard: заданий вручну', cls: 'dynamic' }
  return { label: `guard: ВЧИТЬСЯ (снапшотів: ${g.samples ?? 0})`, cls: 'learning' }
}

// ── редактор ────────────────────────────────────────────────────
interface Draft {
  id?: string
  name: string
  type: 'mandatory' | 'dynamic'
  triggerKind: 'time' | 'telemetry'
  time: string
  days: number[]                // 0..6 (0=нд)
  tDev: string; tField: string; tOp: string; tVal: string
  conditions: CondRow[]
  actions: ActRow[]
  guardExpect: CondRow[]
  onNoAnswer: 'execute' | 'skip' | 'arbitrate'
  preCheckMin: number
  validityDate: string          // '' = постійне
  explanation: string
}
interface CondRow { device: string; field: string; op: string; value: string }
interface ActRow { device: string; action: string; params: Record<string, unknown> }

function emptyDraft(): Draft {
  return {
    name: '', type: 'mandatory', triggerKind: 'time', time: '09:00',
    days: [1, 2, 3, 4, 5],
    tDev: '', tField: '', tOp: 'gt', tVal: '',
    conditions: [], actions: [], guardExpect: [],
    onNoAnswer: 'execute', preCheckMin: 5, validityDate: '', explanation: '',
  }
}

function cronFrom(d: Draft): string {
  const [h, m] = (d.time || '09:00').split(':')
  const dow = d.days.length === 7 ? '*'
    : d.days.slice().sort((a, b) => a - b).join(',')
  return `${Number(m) || 0} ${Number(h) || 0} * * ${dow}`
}

// value «85» → 85, «true» → true, інакше рядок (контракт SPEC §6)
function castVal(v: string): unknown {
  if (v === 'true') return true
  if (v === 'false') return false
  if (v !== '' && !isNaN(Number(v))) return Number(v)
  return v
}

function draftToRule(d: Draft): Record<string, unknown> {
  const rule: Record<string, unknown> = {
    name: d.name, type: d.type,
    trigger: d.triggerKind === 'time'
      ? { kind: 'time', cron: cronFrom(d) }
      : { kind: 'telemetry', device: d.tDev, field: d.tField, op: d.tOp,
          value: castVal(d.tVal) },
    conditions: d.conditions.map((c) => ({
      device: c.device, field: c.field, op: c.op, value: castVal(c.value) })),
    actions: d.actions.map((a) => ({ device: a.device, action: a.action, params: a.params })),
    explanation: d.explanation,
  }
  if (d.validityDate) rule.validity = { date: d.validityDate }
  if (d.type === 'dynamic') {
    rule.context_guard = d.guardExpect.length ? {
      expect: d.guardExpect.map((c) => ({
        device: c.device, field: c.field, op: c.op, value: castVal(c.value) })),
      source: 'manual', samples: 0,
      pre_check_min: d.preCheckMin, on_no_answer: d.onNoAnswer,
    } : undefined
  }
  return rule
}

export default function Rules() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canEdit = can(me, 'module:rules', 'create_rule')
  const { data: rulesRaw, refetch } = useQuery<any[]>({ queryKey: ['rules'], queryFn: () => api.get('/rules') })
  const rules: RuleDto[] = rulesRaw ?? []
  const { data: snap } = useRooms()
  const { data: manifests } = useQuery<any>({ queryKey: ['manifests'], queryFn: () => api.get('/devices/manifests') })

  const [draft, setDraft] = useState<Draft | null>(null)
  const [errors, setErrors] = useState<string[] | null>(null)
  const [okNote, setOkNote] = useState<string | null>(null)
  const [logOf, setLogOf] = useState<{ id: string; name: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const devices: { dev: DeviceDto; room: RoomDto }[] = useMemo(() =>
    (snap?.rooms ?? []).flatMap((r: RoomDto) => r.devices.map((d) => ({ dev: d, room: r }))),
    [snap])

  const act = async (fn: () => Promise<unknown>, note?: string) => {
    setBusy(true); setErrors(null); setOkNote(null)
    try { await fn(); if (note) setOkNote(note); refetch() }
    catch (e: any) { setErrors(e?.data?.errors ?? [e?.data?.detail ?? e?.message ?? 'помилка']) }
    finally { setBusy(false) }
  }

  const patch = (id: string, body: Record<string, unknown>, note: string) =>
    act(() => api.patch(`/rules/${id}`, body), note)

  const openEdit = (r: RuleDto) => {
    const t = r.trigger ?? {}
    let time = '09:00'
    let days = [1, 2, 3, 4, 5]
    if (t.kind === 'time') {
      const [m, h] = (t.cron ?? '').split(/\s+/)
      time = `${(h ?? '9').padStart(2, '0')}:${(m ?? '0').padStart(2, '0')}`
      const dow = (t.cron ?? '').split(/\s+/)[4] ?? '*'
      days = dow === '*' ? [0, 1, 2, 3, 4, 5, 6]
        : dow.split(',').map((n: string) => Number(n) % 7)
    }
    const g = r.context_guard ?? {}
    setDraft({
      id: r.id, name: r.name, type: r.type,
      triggerKind: t.kind === 'telemetry' ? 'telemetry' : 'time',
      time, days,
      tDev: t.device ?? '', tField: t.field ?? '', tOp: t.op ?? 'gt',
      tVal: t.value != null ? String(t.value) : '',
      conditions: (r.conditions ?? []).map((c: any) => ({
        device: c.device, field: c.field, op: c.op, value: String(c.value) })),
      actions: (r.actions ?? []).map((a: any) => ({
        device: a.device, action: a.action, params: { ...(a.params ?? {}) } })),
      guardExpect: (g.expect ?? []).map((c: any) => ({
        device: c.device, field: c.field, op: c.op, value: String(c.value) })),
      onNoAnswer: g.on_no_answer ?? 'execute',
      preCheckMin: g.pre_check_min ?? 5,
      validityDate: r.validity?.date ?? '',
      explanation: r.explanation ?? '',
    })
    setErrors(null); setOkNote(null)
  }

  const validate = async () => {
    if (!draft) return
    setBusy(true); setErrors(null); setOkNote(null)
    try {
      const r = await api.post('/rules/validate', draftToRule(draft))
      if ((r as any).ok) setOkNote('✓ правило валідне — можна зберігати')
      else setErrors((r as any).errors ?? ['?'])
    } catch (e: any) {
      setErrors(e?.data?.errors ?? [e?.data?.detail ?? e?.message ?? 'помилка'])
    } finally { setBusy(false) }
  }

  const save = async () => {
    if (!draft) return
    setBusy(true); setErrors(null)
    try {
      const body = draftToRule(draft)
      if (draft.id) await api.patch(`/rules/${draft.id}`, body)
      else await api.post('/rules', body)
      setDraft(null); refetch()
    } catch (e: any) {
      setErrors(e?.data?.errors ?? [e?.data?.detail ?? e?.message ?? 'помилка'])
    } finally { setBusy(false) }
  }

  return (
    <div>
      <div className="sec-title">══════ <b>ПРАВИЛА</b> ══════
        <span style={{ float: 'right' }}>
          {rules.filter((r) => r.is_active).length} активних · {rules.length} всього
        </span>
      </div>

      {canEdit && (
        <div className="rule-ctrl" style={{ marginBottom: 12 }}>
          <button className="btn" onClick={() => { setDraft(emptyDraft()); setErrors(null); setOkNote(null) }}>
            + НОВЕ ПРАВИЛО
          </button>
          <span className="dim">створення/редагування йде через валідатор (POST /rules/validate)</span>
        </div>
      )}
      {!canEdit && <div className="dim" style={{ marginBottom: 12 }}>
        ✗ редагування недоступне: потрібне право create_rule (демо: Марк — лише читання)
      </div>}

      <div className="rule-list">
        {rules.map((r) => {
          const g = guardHuman(r.context_guard)
          return (
            <div key={r.id} className={`rule-card${r.is_active ? '' : ' inactive'}`}>
              <div className="rule-head">
                <b>{r.name}</b>
                <span className={`tag ${r.type}`}>{r.type === 'mandatory' ? 'ОБОВʼЯЗКОВЕ' : 'ДИНАМІЧНЕ'}</span>
                <span className="tag origin">{r.origin}</span>
                {r.mode && <span className="tag">{r.mode}</span>}
                {r.validity?.date && <span className="tag dynamic">одноразове: {r.validity.date}</span>}
                {r.priority >= 100 && <span className="tag">безпека · p{r.priority}</span>}
              </div>
              <div className="rule-when">{trigHuman(r)}</div>
              <div className="rule-actions-line">{actionsHuman(r.actions)}</div>
              <div className="rule-tags">
                {g && <span className={`tag ${g.cls}`}>{g.label}</span>}
                {r.explanation && <span className="tag">{r.explanation}</span>}
              </div>
              {canEdit && (
                <div className="rule-ctrl">
                  <button disabled={busy}
                    onClick={() => patch(r.id, { is_active: !r.is_active },
                      r.is_active ? 'правило зупинено' : 'правило активовано')}>
                    {r.is_active ? '⏸ зупинити' : '▶ активувати'}
                  </button>
                  <button onClick={() => openEdit(r)}>✎ редагувати</button>
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ лог виконань</button>
                  {r.type === 'dynamic' && (
                    <button disabled={busy}
                      onClick={() => act(() => api.post(`/rules/${r.id}/learn-guard`, {}), 'guard перенавчений')}>
                      ⟳ вивчити guard
                    </button>
                  )}
                  <button disabled={busy}
                    onClick={() => act(() => api.del(`/rules/${r.id}`), 'правило видалено')}>
                    ✕
                  </button>
                </div>
              )}
              {!canEdit && (
                <div className="rule-ctrl">
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ лог виконань</button>
                </div>
              )}
            </div>
          )
        })}
      </div>

      {okNote && <div className="ok-note">{okNote}</div>}

      {/* ── редактор ── */}
      {draft && (
        <div className="modal-backdrop" onClick={() => setDraft(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <b>{draft.id ? 'РЕДАГУВАННЯ ПРАВИЛА' : 'НОВЕ ПРАВИЛО'}</b>
              <div className="dim">
                детерміноване: тригер → умови → guard → дії; перевірка перед збереженням
              </div>
            </div>

            <div className="frm">
              <label>назва:
                <input className="full" style={{ flex: 1 }} value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label>тип:
                <button className={`act-btn${draft.type === 'mandatory' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, type: 'mandatory' })}>обовʼязкове</button>
                <button className={`act-btn${draft.type === 'dynamic' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, type: 'dynamic' })}>динамічне</button>
              </label>

              <div className="sub-h">ТРИГЕР</div>
              <label>вид:
                <button className={`act-btn${draft.triggerKind === 'time' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, triggerKind: 'time' })}>за часом</button>
                <button className={`act-btn${draft.triggerKind === 'telemetry' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, triggerKind: 'telemetry' })}>за телеметрією</button>
              </label>

              {draft.triggerKind === 'time' && (<>
                <label>о:
                  <input type="time" value={draft.time}
                    onChange={(e) => setDraft({ ...draft, time: e.target.value })} />
                </label>
                <div className="days7">
                  {DAY_LBL.map((l, d) => (
                    <span key={d}
                      className={`chip${draft.days.includes(d) ? ' on' : ''}`}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setDraft({
                        ...draft,
                        days: draft.days.includes(d)
                          ? draft.days.filter((x) => x !== d)
                          : [...draft.days, d],
                      })}>
                      {l}
                    </span>))}
                </div>
                <div className="rule-ctrl">
                  <button className="btn ghost tiny"
                    onClick={() => setDraft({ ...draft, days: [1, 2, 3, 4, 5] })}>робочі дні</button>
                  <button className="btn ghost tiny"
                    onClick={() => setDraft({ ...draft, days: [0, 6] })}>вихідні</button>
                  <button className="btn ghost tiny"
                    onClick={() => setDraft({ ...draft, days: [0, 1, 2, 3, 4, 5, 6] })}>щодня</button>
                  <span className="dim">cron: {cronFrom(draft)}</span>
                </div>
              </>)}

              {draft.triggerKind === 'telemetry' && (
                <label className="full" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <DeviceSelect devices={devices} value={draft.tDev}
                    onChange={(id) => setDraft({ ...draft, tDev: id, tField: '' })} />
                  <select value={draft.tField}
                    onChange={(e) => setDraft({ ...draft, tField: e.target.value })}>
                    <option value="">— поле —</option>
                    {stateFields(manifests, devices, draft.tDev).map((f) => <option key={f}>{f}</option>)}
                  </select>
                  <select value={draft.tOp} onChange={(e) => setDraft({ ...draft, tOp: e.target.value })}>
                    {OPS.map((o) => <option key={o}>{o}</option>)}
                  </select>
                  <input className="target-in" style={{ width: 80 }} placeholder="значення"
                    value={draft.tVal}
                    onChange={(e) => setDraft({ ...draft, tVal: e.target.value })} />
                </label>
              )}

              <div className="sub-h">УМОВИ (опційно — чисті предикати перед діями)</div>
              {draft.conditions.map((c, i) => (
                <CondRow key={i} devices={devices} manifests={manifests} row={c}
                  onChange={(row) => setDraft({ ...draft, conditions: draft.conditions.map((x, j) => j === i ? row : x) })}
                  onDel={() => setDraft({ ...draft, conditions: draft.conditions.filter((_, j) => j !== i) })} />
              ))}
              <button className="btn ghost tiny"
                onClick={() => setDraft({ ...draft, conditions: [...draft.conditions, { device: '', field: '', op: 'eq', value: '' }] })}>
                + умова
              </button>

              <div className="sub-h">ДІЇ (девайси · дії · параметри — з маніфестів)</div>
              {draft.actions.map((a, i) => (
                <ActRowEdit key={i} devices={devices} row={a}
                  onChange={(row) => setDraft({ ...draft, actions: draft.actions.map((x, j) => j === i ? row : x) })}
                  onDel={() => setDraft({ ...draft, actions: draft.actions.filter((_, j) => j !== i) })} />
              ))}
              <button className="btn ghost tiny"
                onClick={() => setDraft({ ...draft, actions: [...draft.actions, { device: '', action: '', params: {} }] })}>
                + дія
              </button>

              {draft.type === 'dynamic' && (<>
                <div className="sub-h">CONTEXT GUARD — очікуваний контекст (пре-чек T−{draft.preCheckMin})</div>
                {draft.guardExpect.map((c, i) => (
                  <CondRow key={i} devices={devices} manifests={manifests} row={c}
                    onChange={(row) => setDraft({ ...draft, guardExpect: draft.guardExpect.map((x, j) => j === i ? row : x) })}
                    onDel={() => setDraft({ ...draft, guardExpect: draft.guardExpect.filter((_, j) => j !== i) })} />
                ))}
                <button className="btn ghost tiny"
                  onClick={() => setDraft({ ...draft, guardExpect: [...draft.guardExpect, { device: 'presence_hall', field: 'presence', op: 'eq', value: 'away' }] })}>
                  + очікування
                </button>
                <label>без відповіді на пре-чек:
                  {(['execute', 'skip', 'arbitrate'] as const).map((v) => (
                    <button key={v} className={`act-btn${draft.onNoAnswer === v ? ' is-active' : ''}`}
                      onClick={() => setDraft({ ...draft, onNoAnswer: v })}>{v}</button>))}
                </label>
                <label>пре-чек за хвилин:
                  <input className="target-in" type="number" min={1} max={60}
                    value={draft.preCheckMin}
                    onChange={(e) => setDraft({ ...draft, preCheckMin: Number(e.target.value) })} />
                </label>
                <div className="dim" style={{ fontSize: 12 }}>
                  порожній guard → бекенд навчить його з історії дому (source=learned/learning)
                </div>
              </>)}

              <label>одноразове на дату (опційно):
                <input type="date" value={draft.validityDate}
                  onChange={(e) => setDraft({ ...draft, validityDate: e.target.value })} />
              </label>
              <label>пояснення:
                <input className="full" style={{ flex: 1 }} value={draft.explanation}
                  onChange={(e) => setDraft({ ...draft, explanation: e.target.value })} />
              </label>
            </div>

            {errors && errors.length > 0 && (
              <ul className="err-list">
                {errors.map((e, i) => <li key={i}>{String(e)}</li>)}
              </ul>
            )}

            <div className="modal-actions">
              <button className="btn ghost" disabled={busy} onClick={validate}>ПЕРЕВІРИТИ</button>
              <button className="btn" disabled={busy || !draft.name} onClick={save}>ЗБЕРЕГТИ</button>
              <button className="btn ghost" onClick={() => setDraft(null)}>скасувати</button>
            </div>
          </div>
        </div>
      )}

      {logOf && <ExecLog rule={logOf} onClose={() => setLogOf(null)} />}
    </div>
  )
}

// ── дрібні контроли редактора ───────────────────────────────────
function DeviceSelect({ devices, value, onChange }:
  { devices: { dev: DeviceDto; room: RoomDto }[]; value: string; onChange: (id: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">— девайс —</option>
      {devices.map(({ dev, room }) => (
        <option key={dev.id} value={dev.id}>
          {dev.name} ({roomUa(room.name)})
        </option>))}
    </select>
  )
}

function CondRow({ devices, manifests, row, onChange, onDel }:
  { devices: { dev: DeviceDto; room: RoomDto }[]; manifests: any
    row: CondRow; onChange: (r: CondRow) => void; onDel: () => void }) {
  const fields = stateFields(manifests, devices, row.device)
  return (
    <div className="act-edit-row">
      <DeviceSelect devices={devices} value={row.device}
        onChange={(id) => onChange({ ...row, device: id, field: '' })} />
      <select value={row.field} onChange={(e) => onChange({ ...row, field: e.target.value })}>
        <option value="">— поле —</option>
        {fields.map((f) => <option key={f}>{f}</option>)}
      </select>
      <select value={row.op} onChange={(e) => onChange({ ...row, op: e.target.value })}>
        {OPS.map((o) => <option key={o}>{o}</option>)}
      </select>
      <input className="target-in" style={{ width: 90 }} value={row.value}
        placeholder="значення"
        onChange={(e) => onChange({ ...row, value: e.target.value })} />
      <button className="act-btn" onClick={onDel}>✕</button>
      <span className="dim">{manifests ? '' : '… маніфести'}</span>
    </div>
  )
}

// поля стану девайса: type з rooms-снапшота + state_schema з маніфеста
function stateFields(manifests: any, devices: { dev: DeviceDto; room: RoomDto }[], deviceId: string): string[] {
  const entry = devices.find(({ dev }) => dev.id === deviceId)
  if (!entry) return []
  const man = (manifests ?? {})[entry.dev.type]
  const state = man?.state ?? {}
  return Object.keys(state)
}

function ActRowEdit({ devices, row, onChange, onDel }:
  { devices: { dev: DeviceDto; room: RoomDto }[]; row: ActRow
    onChange: (r: ActRow) => void; onDel: () => void }) {
  const entry = devices.find(({ dev }) => dev.id === row.device)
  const actions = entry?.dev.actions ?? {}
  const spec = (actions[row.action]?.params ?? {}) as Record<string, any>

  const pickDevice = (id: string) => {
    const e2 = devices.find(({ dev }) => dev.id === id)
    const first = Object.keys(e2?.dev.actions ?? {})[0] ?? ''
    const params: Record<string, unknown> = {}
    const spec = ((e2?.dev.actions ?? {})[first]?.params ?? {}) as Record<string, any>
    for (const [k, p] of Object.entries(spec))
      params[k] = p.default ?? (p.type === 'number' ? p.min ?? 0 : p.values?.[0])
    onChange({ device: id, action: first, params })
  }
  const pickAction = (action: string) => {
    const params: Record<string, unknown> = {}
    for (const [k, p] of Object.entries((actions[action]?.params ?? {}) as Record<string, any>))
      params[k] = p.default ?? (p.type === 'number' ? p.min ?? 0 : p.values?.[0])
    onChange({ ...row, action, params })
  }

  return (
    <div className="act-edit-row">
      <DeviceSelect devices={devices} value={row.device} onChange={pickDevice} />
      <select value={row.action} onChange={(e) => pickAction(e.target.value)}>
        <option value="">— дія —</option>
        {Object.keys(actions).map((a) => <option key={a}>{a}</option>)}
      </select>
      {Object.entries(spec).map(([k, p]) => p?.type === 'enum' ? (
        <select key={k} value={String(row.params[k] ?? p.values?.[0] ?? '')}
          onChange={(e) => onChange({ ...row, params: { ...row.params, [k]: e.target.value } })}>
          {(p.values ?? []).map((v: string) => <option key={v}>{v}</option>)}
        </select>
      ) : p?.type === 'number' ? (
        <input key={k} className="target-in" type="number" min={p.min} max={p.max}
          value={Number(row.params[k] ?? p.default ?? p.min ?? 0)}
          onChange={(e) => onChange({ ...row, params: { ...row.params, [k]: Number(e.target.value) } })} />
      ) : null)}
      <button className="act-btn" onClick={onDel}>✕</button>
    </div>
  )
}

// ── лог виконань: «прозорий детермінізм» ────────────────────────
function ExecLog({ rule, onClose }: { rule: { id: string; name: string }; onClose: () => void }) {
  const { data } = useQuery<any[]>({
    queryKey: ['rule-exec', rule.id],
    queryFn: () => api.get(`/rules/${rule.id}/executions`),
  })
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>ЛОГ ВИКОНАНЬ</b>
          <div className="dim">{rule.name}</div>
        </div>
        <div style={{ marginTop: 10 }}>
          {(data ?? []).length === 0 && <div className="dim">поки не спрацьовувало</div>}
          {(data ?? []).map((e, i) => (
            <div key={i} className="logline">
              <span className="dim">{String(e.ts).slice(5, 16)}</span>{' '}
              <span className={`st-${e.status}`}>{e.status}</span>
              {e.detail ? ` · ${e.detail}` : ''}
            </div>
          ))}
        </div>
        <div className="modal-actions">
          <button className="btn ghost" onClick={onClose}>закрити</button>
        </div>
      </div>
    </div>
  )
}
