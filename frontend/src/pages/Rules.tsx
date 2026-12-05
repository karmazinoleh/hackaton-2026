import { useEffect, useId, useMemo, useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, can, MeDto, roomEn } from '../api/client'
import { useRooms } from '../api/live'
import { actionLabel, actionsHuman, deviceEntries, deviceName, deviceType,
         fieldLabel, valueLabel, DeviceEntry } from '../api/labels'
import { Pix } from '../pix'
import { englishError, englishOptimizerText, englishText } from '../i18n'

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

// Внутрішні опи — контракт SPEC §6 (у JSON зберігаються eq/gt/…),
// у UI показуємо математичні символи.
const OPS = ['eq', 'ne', 'gt', 'lt', 'gte', 'lte', 'in'] as const
const OP_SYMBOL: Record<string, string> = {
  eq: '=', ne: '≠', gt: '>', lt: '<', gte: '≥', lte: '≤', in: '∈',
}
// порівняння >, < можливі лише для числових полів
const OPS_NUMERIC_ONLY: readonly string[] = ['gt', 'lt', 'gte', 'lte']
const DAY_LBL = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

// ── людське представлення тригера/дій ───────────────────────────
function cronHuman(cron: string): string {
  const parts = cron.trim().split(/\s+/)
  if (parts.length < 5) return cron
  const [m, h, , , dow] = parts
  const time = `${h.length === 2 ? h : '0' + h}:${m.length === 2 ? m : '0' + m}`
  let when = 'Every day'
  if (dow === '1-5' || dow === '1,2,3,4,5') when = 'Mon–Fri'
  else if (dow === '6,0' || dow === '0,6') when = 'Sat–Sun'
  else if (dow === '*') when = 'Every day'
  else when = dow.split(',').map((d) => DAY_LBL[Number(d) % 7] ?? d).join(',')
  return `${when} at ${time}`
}

function trigHuman(r: RuleDto, devices: DeviceEntry[], manifests: any): string {
  const t = r.trigger ?? {}
  if (t.kind === 'time') return `⏰ ${cronHuman(t.cron ?? '')}`
  if (t.kind === 'telemetry') {
    const man = manifests?.[deviceType(devices, t.device)] ?? {}
    return `📡 ${deviceName(devices, t.device)} · ${fieldLabel(man, t.field)} ` +
      `${OP_SYMBOL[t.op] ?? t.op} ${valueLabel(t.value)}`
  }
  return '?'
}

function guardHuman(g: any): { label: string; cls: string } | null {
  if (!g) return null
  const src = g.source ?? 'learning'
  if (src === 'learned') return { label: `Guard: learned automatically (${g.samples ?? '?'} days)`, cls: 'learned' }
  if (src === 'manual') return { label: 'Guard: set manually', cls: 'dynamic' }
  return { label: `Guard: learning (${g.samples ?? 0} snapshots)`, cls: 'learning' }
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

  // deep-link зі сторінки девайса: /rules?edit=<rule_id> одразу відкриває редактор
  const [sp, setSp] = useSearchParams()
  const editParam = sp.get('edit')

  const devices: DeviceEntry[] = useMemo(() => deviceEntries(snap), [snap])

  const act = async (fn: () => Promise<unknown>, note?: string) => {
    setBusy(true); setErrors(null); setOkNote(null)
    try { await fn(); if (note) setOkNote(note); refetch() }
    catch (e: any) {
      setErrors((e?.data?.errors ?? [e?.data?.detail ?? e?.message]).map(
        (x: unknown) => englishError(x, 'The operation failed. Please review the rule.')))
    }
    finally { setBusy(false) }
  }

  const patch = (id: string, body: Record<string, unknown>, note: string) =>
    act(() => api.patch(`/rules/${id}`, body), note)

  // зміна поля тригера: оператор скидається, якщо він недоступний для нового типу
  const pickTField = (f: string) => {
    if (!draft) return
    const ops = opsFor(fieldSpecs(manifests, devices, draft.tDev)[f]?.type ?? null)
    setDraft({ ...draft, tField: f, tOp: ops.includes(draft.tOp) ? draft.tOp : (ops[0] ?? 'eq'), tVal: '' })
  }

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
    setReadyBy(null); setShiftNote(null)   // редактор нової/іншої правила — перемикач скидається
  }

  // deep-link /rules?edit=<rule_id>: одне відкриття редактора на параметр
  const editSeen = useMemo(() => ({} as Record<string, boolean>), [])
  useEffect(() => {
    if (!editParam || !rules.length || editSeen[editParam]) return
    editSeen[editParam] = true
    const target = rules.find((r) => r.id === editParam)
    if (target && canEdit) openEdit(target)
    setSp({}, { replace: true })
  }, [editParam, rules.length, canEdit])  // eslint-disable-line react-hooks/exhaustive-deps

  // ── термо-підказка в редакторі: set_target на boiler/heater ──────────
  // Литерально правило означає «О At ПОЧАТИ гріти до target», а не «О At вода
  // вже target». Показуємо чесну eta (дзеркало денної фізики) і даємо
  // READY-BY: зсувати тригер назад так, щоб target була НА момент At.
  const thermalAct = useMemo(() => {
    if (!draft || draft.triggerKind !== 'time') return null
    for (const a of draft.actions) {
      const t = deviceType(devices, a.device)
      if ((t === 'boiler' || t === 'heater') && a.action === 'set_target') {
        const modeAct = draft.actions.find((x) => x.device === a.device && x.action === 'set_mode')
        const mode = String((modeAct?.params as any)?.mode ?? 'boost')
        // R8: людська підказка температури — дефолт «ready to use» бойлера
        const usage = Number((devices.find((d) => d.dev.id === a.device)?.dev.state as any)
          ?.usage_target_c ?? 0)
        return { device: a.device, type: t, target: Number(a.params?.target_c ?? 0), mode,
                 usageHint: t === 'boiler' && usage >= 30 ? usage : null }
      }
    }
    return null
  }, [draft, devices])

  const [eta, setEta] = useState<any>(null)
  const [shiftNote, setShiftNote] = useState<{ ok: boolean; text: string } | null>(null)
  // READY-BY як ПЕРЕМИКАЧ: запамʼятовуємо час/ціль до натискання, щоб
  // відтискання повернуло правило до початкового вигляду
  const [readyBy, setReadyBy] = useState<null | { time: string; target: number; addedMode: boolean }>(null)
  useEffect(() => {
    setEta(null)
    if (!draft || !thermalAct || !(thermalAct.target > 0)) return
    const t = setTimeout(async () => {
      try {
        setEta(await api.get(`/devices/${thermalAct.device}/heat-eta` +
          `?at=${encodeURIComponent(draft.time)}&target_c=${thermalAct.target}&mode=${thermalAct.mode}`))
      } catch { /* підказка не критична */ }
    }, 400)
    return () => clearTimeout(t)
  }, [draft?.time, thermalAct?.device, thermalAct?.target, thermalAct?.mode])  // eslint-disable-line

  const toggleReadyBy = async () => {
    if (!draft || !thermalAct) return
    // ── відтискання: повернути час і target, зняти авто-доданий mode ──
    if (readyBy) {
      let actions = draft.actions.map((a) =>
        a.device === thermalAct.device && a.action === 'set_target'
          ? { ...a, params: { ...a.params, target_c: readyBy.target } } : a)
      if (readyBy.addedMode)
        actions = actions.filter((a) =>
          !(a.device === thermalAct.device && a.action === 'set_mode'))
      setDraft({ ...draft, time: readyBy.time, actions })
      setReadyBy(null)
      setShiftNote(null)
      return
    }
    // ── натискання: порахувати зсув і застосувати ──
    setShiftNote(null)
    const at = draft.time
    try {
      const r: any = await api.get(`/devices/${thermalAct.device}/ready-shift` +
        `?at=${encodeURIComponent(at)}&target_c=${thermalAct.target}&mode=${thermalAct.mode}`)
      if (!r.feasible || !r.plan) {
        setShiftNote({ ok: false, text: englishError(r.reason,
          'Not feasible: the target cannot be reached even with an early start.') })
        return
      }
      const p = r.plan
      const hadMode = draft.actions.some((a) =>
        a.device === thermalAct.device && a.action === 'set_mode')
      let actions = draft.actions.map((a) =>
        a.device === thermalAct.device && a.action === 'set_target'
          ? { ...a, params: { ...a.params, target_c: p.heat_end_c } } : a)
      if (!hadMode)
        actions = [{ device: thermalAct.device, action: 'set_mode', params: { mode: p.mode } }, ...actions]
      setDraft({ ...draft, time: p.start_hhmm, actions })
      setReadyBy({ time: at, target: thermalAct.target, addedMode: !hadMode })
      setShiftNote({ ok: true, text:
        `✓ Trigger moved to ${p.start_hhmm} · heat to ${p.heat_end_c}°C ` +
        `(cooling-compensated, ~${Math.round(p.tau_min)} min, ${p.kwh} kWh) → ` +
        `${thermalAct.target}°C at ${at}` })
    } catch (e: any) {
      setShiftNote({ ok: false, text: englishError(e?.data?.detail ?? e?.message,
        'Unable to compute the ready-by shift.') })
    }
  }

  const validate = async () => {
    if (!draft) return
    setBusy(true); setErrors(null); setOkNote(null)
    try {
      const r = await api.post('/rules/validate', draftToRule(draft))
      if ((r as any).ok) setOkNote('✓ Rule is valid and ready to save.')
      else setErrors((r as any).errors ?? ['?'])
    } catch (e: any) {
      setErrors((e?.data?.errors ?? [e?.data?.detail ?? e?.message]).map(
        (x: unknown) => englishError(x, 'Validation failed. Review the rule details.')))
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
      setErrors((e?.data?.errors ?? [e?.data?.detail ?? e?.message]).map(
        (x: unknown) => englishError(x, 'Unable to save the rule.')))
    } finally { setBusy(false) }
  }

  return (
    <div>
      <div className="sec-title">══════ <b>RULES</b> ══════
        <span style={{ float: 'right' }}>
          {rules.filter((r) => r.is_active).length} active · {rules.length} total
        </span>
      </div>

      {canEdit && (
        <div className="rule-ctrl" style={{ marginBottom: 12 }}>
          <button className="btn" onClick={() => { setDraft(emptyDraft()); setErrors(null); setOkNote(null); setReadyBy(null); setShiftNote(null) }}>
            + NEW RULE
          </button>
          <span className="dim">Rules are validated before saving (POST /rules/validate)</span>
        </div>
      )}
      {!canEdit && <div className="dim" style={{ marginBottom: 12 }}>
        ✗ Editing unavailable: create_rule permission required (demo: Mark has read-only access)
      </div>}

      <div className="rule-list">
        {rules.map((r) => {
          const g = guardHuman(r.context_guard)
          return (
            <div key={r.id} className={`rule-card${r.is_active ? '' : ' inactive'}`}>
              <div className="rule-head">
                <b>{englishText(r.name)}</b>
                <span className={`tag ${r.type}`}>{r.type === 'mandatory' ? 'MANDATORY' : 'DYNAMIC'}</span>
                <span className="tag origin">{r.origin}</span>
                {r.mode && <span className="tag">{r.mode}</span>}
                {r.validity?.date && <span className="tag dynamic">One-time: {r.validity.date}</span>}
                {r.priority >= 100 && <span className="tag">Safety · p{r.priority}</span>}
              </div>
              <div className="rule-when">{trigHuman(r, devices, manifests)}</div>
              <div className="rule-actions-line">{actionsHuman(devices, r.actions)}</div>
              <div className="rule-tags">
                {g && <span className={`tag ${g.cls}`}>{g.label}</span>}
                {r.explanation && <span className="tag">{englishOptimizerText(r.explanation)}</span>}
              </div>
              {canEdit && (
                <div className="rule-ctrl">
                  <button disabled={busy}
                    onClick={() => patch(r.id, { is_active: !r.is_active },
                      r.is_active ? 'Rule paused.' : 'Rule activated.')}>
                    {r.is_active ? '⏸ Pause' : '▶ Activate'}
                  </button>
                  <button onClick={() => openEdit(r)}>✎ Edit</button>
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ Execution log</button>
                  {r.type === 'dynamic' && (
                    <button disabled={busy}
                      onClick={() => act(() => api.post(`/rules/${r.id}/learn-guard`, {}), 'Guard updated from history.')}>
                      ⟳ Learn guard
                    </button>
                  )}
                  <button disabled={busy}
                    onClick={() => act(() => api.del(`/rules/${r.id}`), 'Rule deleted.')}>
                    ✕
                  </button>
                </div>
              )}
              {!canEdit && (
                <div className="rule-ctrl">
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ Execution log</button>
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
              <b>{draft.id ? 'EDIT RULE' : 'NEW RULE'}</b>
              <div className="dim">
                Deterministic flow: trigger → conditions → guard → actions; validation before saving.
              </div>
            </div>

            <div className="frm">
              <label>Name:
                <input className="full" style={{ flex: 1 }} value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
              </label>
              <label>Type:
                <button className={`act-btn${draft.type === 'mandatory' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, type: 'mandatory' })}>Mandatory</button>
                <button className={`act-btn${draft.type === 'dynamic' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, type: 'dynamic' })}>Dynamic</button>
              </label>

              <div className="sub-h">TRIGGER</div>
              <label>Kind:
                <button className={`act-btn${draft.triggerKind === 'time' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, triggerKind: 'time' })}>Time</button>
                <button className={`act-btn${draft.triggerKind === 'telemetry' ? ' is-active' : ''}`}
                  onClick={() => setDraft({ ...draft, triggerKind: 'telemetry' })}>Telemetry</button>
              </label>

              {draft.triggerKind === 'time' && (<>
                <label>At:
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
                    onClick={() => setDraft({ ...draft, days: [1, 2, 3, 4, 5] })}>Weekdays</button>
                  <button className="btn ghost tiny"
                    onClick={() => setDraft({ ...draft, days: [0, 6] })}>Weekends</button>
                  <button className="btn ghost tiny"
                    onClick={() => setDraft({ ...draft, days: [0, 1, 2, 3, 4, 5, 6] })}>Every day</button>
                  <span className="dim">cron: {cronFrom(draft)}</span>
                </div>
              </>)}

              {draft.triggerKind === 'telemetry' && (
                <label className="full" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <DeviceSelect devices={devices} value={draft.tDev}
                    onChange={(id) => setDraft({ ...draft, tDev: id, tField: '', tOp: 'eq', tVal: '' })} />
                  <select value={draft.tField}
                    onChange={(e) => pickTField(e.target.value)}>
                    <option value="">— Select field —</option>
                    {Object.entries(fieldSpecs(manifests, devices, draft.tDev)).map(([k, spec]) =>
                      <option key={k} value={k}>{spec?.label ?? k}</option>)}
                  </select>
                  <select value={opsFor(fieldSpecs(manifests, devices, draft.tDev)[draft.tField]?.type ?? null).includes(draft.tOp)
                    ? draft.tOp : 'eq'}
                    onChange={(e) => setDraft({ ...draft, tOp: e.target.value })}>
                    {opsFor(fieldSpecs(manifests, devices, draft.tDev)[draft.tField]?.type ?? null).map((o) =>
                      <option key={o} value={o}>{OP_SYMBOL[o]}</option>)}
                  </select>
                  <ValueInput spec={fieldSpecs(manifests, devices, draft.tDev)[draft.tField]}
                    op={draft.tOp} value={draft.tVal} style={{ width: 80 }}
                    onChange={(v) => setDraft({ ...draft, tVal: v })} />
                  <ValueHint spec={fieldSpecs(manifests, devices, draft.tDev)[draft.tField]} />
                </label>
              )}

              <div className="sub-h">CONDITIONS (optional predicates evaluated before actions)</div>
              {draft.conditions.map((c, i) => (
                <CondRow key={i} devices={devices} manifests={manifests} row={c}
                  onChange={(row) => setDraft({ ...draft, conditions: draft.conditions.map((x, j) => j === i ? row : x) })}
                  onDel={() => setDraft({ ...draft, conditions: draft.conditions.filter((_, j) => j !== i) })} />
              ))}
              <button className="btn ghost tiny"
                onClick={() => setDraft({ ...draft, conditions: [...draft.conditions, { device: '', field: '', op: 'eq', value: '' }] })}>
                + Add condition
              </button>

              <div className="sub-h">ACTIONS (devices, actions, and parameters from manifests)</div>
              {draft.actions.map((a, i) => (
                <ActRowEdit key={i} devices={devices} row={a}
                  onChange={(row) => setDraft({ ...draft, actions: draft.actions.map((x, j) => j === i ? row : x) })}
                  onDel={() => setDraft({ ...draft, actions: draft.actions.filter((_, j) => j !== i) })} />
              ))}
              <button className="btn ghost tiny"
                onClick={() => setDraft({ ...draft, actions: [...draft.actions, { device: '', action: '', params: {} }] })}>
                + Add action
              </button>

              {/* термо-підказка: литеральна семантика (старт нагріву о At) +
                  кнопка READY-BY — зсув тригера назад з компенсацією остигання */}
              {thermalAct && (
                <div className="heat-hint">
                  {eta && (
                    <div className="dim" style={{ fontSize: 12.5 }}>
                      ℹ️ Heating starts at {draft.time} — {thermalAct.target}°C reached at ≈{eta.reaches_at}
                      {eta.eta_min === 0 && eta.note
                        ? ` (${eta.note})`
                        : ` (~${eta.eta_min} min, from ~${eta.temp_at_c}°C)`}.
                    </div>
                  )}
                  {thermalAct.usageHint != null && (
                    <div className="dim" style={{ fontSize: 12.5 }}>
                      💡 Usual hot-water temperature: {thermalAct.usageHint}°C (ready to use).
                    </div>
                  )}
                  <div className="row" style={{ marginTop: 4 }}>
                    <button className={`btn ghost tiny${readyBy ? ' is-active' : ''}`}
                            title={readyBy ? 'Click to revert to the original trigger' :
                                            'Shift the trigger earlier + cooling compensation (as the optimizer does)'}
                            onClick={toggleReadyBy}>
                      {readyBy
                        ? `⏱ ${thermalAct.type === 'boiler' ? 'HOT WATER READY BY' : 'WARM BY'} ON — ` +
                          `${readyBy.target}°C at ${readyBy.time} · click to revert`
                        : `⏱ ${thermalAct.type === 'boiler' ? '🔥 HOT WATER READY BY' : '⏱ WARM BY'}: ` +
                          `${thermalAct.target}°C at ${draft.time}`}
                    </button>
                    {!readyBy && (
                      <span className="dim">starts heating earlier so {thermalAct.type === 'boiler'
                        ? 'hot water' : 'the room'} is ready by {draft.time} (cooling compensated)</span>
                    )}
                  </div>
                  {shiftNote && (
                    <div style={{ marginTop: 4, fontSize: 12.5,
                                  color: shiftNote.ok ? 'var(--green)' : 'var(--red)' }}>
                      {shiftNote.text}
                    </div>
                  )}
                </div>
              )}

              {draft.type === 'dynamic' && (<>
                <div className="sub-h">CONTEXT GUARD — expected context (pre-check T−{draft.preCheckMin})</div>
                {draft.guardExpect.map((c, i) => (
                  <CondRow key={i} devices={devices} manifests={manifests} row={c}
                    onChange={(row) => setDraft({ ...draft, guardExpect: draft.guardExpect.map((x, j) => j === i ? row : x) })}
                    onDel={() => setDraft({ ...draft, guardExpect: draft.guardExpect.filter((_, j) => j !== i) })} />
                ))}
                <button className="btn ghost tiny"
                  onClick={() => setDraft({ ...draft, guardExpect: [...draft.guardExpect, { device: 'presence_hall', field: 'presence', op: 'eq', value: 'away' }] })}>
                  + Add expectation
                </button>
                <label>If there is no pre-check answer:
                  {(['execute', 'skip', 'arbitrate'] as const).map((v) => (
                    <button key={v} className={`act-btn${draft.onNoAnswer === v ? ' is-active' : ''}`}
                      onClick={() => setDraft({ ...draft, onNoAnswer: v })}>{v}</button>))}
                </label>
                <label>Pre-check lead time (minutes):
                  <input className="target-in" type="number" min={1} max={60}
                    value={draft.preCheckMin}
                    onChange={(e) => setDraft({ ...draft, preCheckMin: Number(e.target.value) })} />
                </label>
                <div className="dim" style={{ fontSize: 12 }}>
                  Empty guard → the backend learns from home history (source=learned/learning).
                </div>
              </>)}

              <label>One-time date (optional):
                <input type="date" value={draft.validityDate}
                  onChange={(e) => setDraft({ ...draft, validityDate: e.target.value })} />
              </label>
              <label>Explanation:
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
              <button className="btn ghost" disabled={busy} onClick={validate}>VALIDATE</button>
              <button className="btn" disabled={busy || !draft.name} onClick={save}>SAVE</button>
              <button className="btn ghost" onClick={() => setDraft(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {logOf && <ExecLog rule={logOf} devices={devices} onClose={() => setLogOf(null)} />}
    </div>
  )
}

// ── Small editor controls ────────────────────────────────────────
function DeviceSelect({ devices, value, onChange }:
  { devices: DeviceEntry[]; value: string; onChange: (id: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">— Select device —</option>
      {devices.map(({ dev, room }) => (
        <option key={dev.id} value={dev.id}>
          {englishText(dev.name)} ({roomEn(room.name)})
        </option>))}
    </select>
  )
}

function CondRow({ devices, manifests, row, onChange, onDel }:
  { devices: DeviceEntry[]; manifests: any
    row: CondRow; onChange: (r: CondRow) => void; onDel: () => void }) {
  const specs = fieldSpecs(manifests, devices, row.device)
  const ops = opsFor(specs[row.field]?.type ?? null)
  const op = ops.includes(row.op) ? row.op : (ops[0] ?? 'eq')
  const pickDevice = (id: string) =>
    onChange({ ...row, device: id, field: '', op: 'eq', value: '' })
  const pickField = (f: string) => {
    const nextOps = opsFor(specs[f]?.type ?? null)
    onChange({ ...row, field: f, op: nextOps.includes(row.op) ? row.op : (nextOps[0] ?? 'eq'), value: '' })
  }
  return (
    <div className="act-edit-row">
      <DeviceSelect devices={devices} value={row.device} onChange={pickDevice} />
      <select value={row.field} onChange={(e) => pickField(e.target.value)}>
        <option value="">— Select field —</option>
        {Object.entries(specs).map(([k, spec]) =>
          <option key={k} value={k}>{spec?.label ?? k}</option>)}
      </select>
      <select value={op} onChange={(e) => onChange({ ...row, op: e.target.value })}>
        {ops.map((o) => <option key={o} value={o}>{OP_SYMBOL[o]}</option>)}
      </select>
      <ValueInput spec={specs[row.field]} op={op} value={row.value}
        onChange={(v) => onChange({ ...row, value: v })} style={{ width: 110 }} />
      <button className="act-btn" onClick={onDel}>✕</button>
      <ValueHint spec={specs[row.field]} />
      <span className="dim">{manifests ? '' : '… Loading manifests'}</span>
    </div>
  )
}

// поля стану девайса: type з rooms-снапшота + state_schema з маніфеста
type FieldSpec = { type?: string; values?: unknown[]; min?: number; max?: number; readonly?: boolean; label?: string }

function fieldSpecs(manifests: any, devices: DeviceEntry[], deviceId: string): Record<string, FieldSpec> {
  const entry = devices.find(({ dev }) => dev.id === deviceId)
  if (!entry) return {}
  const man = (manifests ?? {})[entry.dev.type]
  return (man?.state ?? {}) as Record<string, FieldSpec>
}

// людська підказка: які значення приймає поле (з маніфеста девайса)
function fieldHint(spec?: FieldSpec | null): string {
  if (!spec) return ''
  if (spec.type === 'enum' && spec.values?.length) {
    const vals = spec.values.map((v) => valueLabel(v)).join(' · ')
    return `allowed: ${vals}`
  }
  if (spec.type === 'bool') return 'allowed: true · false'
  if (spec.type === 'number') {
    const lo = spec.min ?? '−∞'
    const hi = spec.max ?? '∞'
    const range = (spec.min != null || spec.max != null) ? `range: ${lo}…${hi}` : 'any number'
    return spec.readonly ? `${range} (sensor)` : range
  }
  if (spec.type === 'string') return 'free text'
  return ''
}

function valuePlaceholder(spec?: FieldSpec | null, op?: string): string {
  if (spec?.type === 'enum' && spec.values?.length) {
    const vals = spec.values.map((v) => String(v))
    return op === 'in' ? vals.join(', ') : vals[0]
  }
  if (spec?.type === 'bool') return op === 'in' ? 'true, false' : 'true'
  if (spec?.type === 'number') {
    if (spec.min != null && spec.max != null) return `e.g. ${Math.round((spec.min + spec.max) / 2)}`
    return 'e.g. 20'
  }
  if (op === 'in') return 'v1, v2'
  return 'Value'
}

// поле value: список дозволених значень з маніфеста (select для eq/ne,
// datalist-підказки для in / чисел / рядків)
function ValueInput({ spec, op, value, onChange, style }:
  { spec?: FieldSpec | null; op: string; value: string; onChange: (v: string) => void; style?: CSSProperties }) {
  const listId = useId()
  const allowed = (spec?.type === 'enum' && spec?.values?.length ? spec.values
    : spec?.type === 'bool' ? [true, false] : []).map((v) => String(v))
  const pickable = allowed.length > 0 && op !== 'in'

  if (pickable) {
    return (
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">— value —</option>
        {allowed.map((v) => <option key={v} value={v}>{valueLabel(v)}</option>)}
      </select>
    )
  }

  const datalist = allowed.length > 0 ? (
    <datalist id={listId}>{allowed.map((v) => <option key={v} value={v} />)}</datalist>
  ) : null
  const isNum = spec?.type === 'number' && op !== 'in'
  return (<>
    <input className="target-in" style={style}
      type={isNum ? 'number' : 'text'}
      min={isNum ? spec?.min : undefined} max={isNum ? spec?.max : undefined}
      list={datalist ? listId : undefined}
      value={value} placeholder={valuePlaceholder(spec, op)}
      onChange={(e) => onChange(e.target.value)} />
    {datalist}
  </>)
}

// підказка в рядку редагування (праворуч від value)
function ValueHint({ spec }: { spec?: FieldSpec | null }) {
  const hint = fieldHint(spec)
  if (!hint) return null
  return <span className="dim val-hint">{hint}</span>
}

// доступні оператори: для числових полів — всі, для решти — без >,<,≥,≤
// (невідомий тип — поки дозволяємо всі, фінальну перевірку робить валідатор)
function opsFor(ftype: string | null): string[] {
  if (!ftype || ftype === 'number') return [...OPS]
  return OPS.filter((o) => !OPS_NUMERIC_ONLY.includes(o))
}

function ActRowEdit({ devices, row, onChange, onDel }:
  { devices: DeviceEntry[]; row: ActRow
    onChange: (r: ActRow) => void; onDel: () => void }) {
  const entry = devices.find(({ dev }) => dev.id === row.device)
  const actions = entry?.dev.actions ?? {}
  const spec = (actions[row.action]?.params ?? {}) as Record<string, any>
  // R8: дії-дефолти (ui_readonly у маніфесті — set_standby_target /
  // set_usage_target бойлера) у правилах не створюють: вони не гріють
  // девайс, це налаштування «Keep warm» / «Ready to use» на сторінці девайса.
  // Виняток — уже обрана дія існуючого правила, щоб рядок редагувався чесно
  const actionNames = Object.keys(actions)
    .filter((a) => !(actions[a] as any)?.ui_readonly || a === row.action)

  const pickDevice = (id: string) => {
    const e2 = devices.find(({ dev }) => dev.id === id)
    const first = Object.keys(e2?.dev.actions ?? {})
      .filter((a) => !(e2?.dev.actions?.[a] as any)?.ui_readonly)[0] ?? ''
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
        <option value="">— Select action —</option>
        {actionNames.map((a) =>
          <option key={a} value={a}>{actionLabel(a, entry?.dev.type)}</option>)}
      </select>
      {Object.entries(spec).map(([k, p]) => p?.type === 'enum' ? (
        <select key={k} value={String(row.params[k] ?? p.values?.[0] ?? '')}
          onChange={(e) => onChange({ ...row, params: { ...row.params, [k]: e.target.value } })}>
          {(p.values ?? []).map((v: unknown) =>
            <option key={String(v)} value={String(v)}>{valueLabel(v)}</option>)}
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

// ── Execution log: transparent deterministic behavior ───────────
function execDetail(detail: any, devices: DeviceEntry[]): string {
  if (!detail) return ''
  if (typeof detail === 'string') return ` · ${detail}`
  if (detail.actions?.length) return ` · ${actionsHuman(devices, detail.actions)}`
  if (detail.precheck) return ` · pre-check: ${detail.precheck}`
  return ''
}

function ExecLog({ rule, devices, onClose }:
  { rule: { id: string; name: string }; devices: DeviceEntry[]; onClose: () => void }) {
  const { data } = useQuery<any[]>({
    queryKey: ['rule-exec', rule.id],
    queryFn: () => api.get(`/rules/${rule.id}/executions`),
  })
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>EXECUTION LOG</b>
          <div className="dim">{rule.name}</div>
        </div>
        <div style={{ marginTop: 10 }}>
          {(data ?? []).length === 0 && <div className="dim">No executions yet.</div>}
          {(data ?? []).map((e, i) => (
            <div key={i} className="logline">
              <span className="dim">{String(e.ts).slice(5, 16)}</span>{' '}
              <span className={`st-${e.status}`}>{e.status}</span>
              {execDetail(e.detail, devices)}
            </div>
          ))}
        </div>
        <div className="modal-actions">
          <button className="btn ghost" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}
