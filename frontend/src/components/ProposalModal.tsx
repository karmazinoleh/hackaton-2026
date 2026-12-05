import { useRef, useState } from 'react'
import { api } from '../api/client'
import { actionLabel, actionsHuman, deviceEntries, deviceType, paramLabel, valueLabel } from '../api/labels'
import { Pix } from '../pix'
import { englishError, englishPrompt, englishText } from '../i18n'

/* Спільна модалка пропозицій (E2 Mode Builder + R7 календар): чат і календар —
   два входи до одного proposal-ядра. Кнопки Підтвердити / Скасувати / Редагувати;
   редагування проходить ТОЙ САМИЙ валідатор на accept.
   R7-розширення:
   · validity-діапазон (date_from/date_to) у редакторі часу;
   · для kind='calendar' — заголовок події (meta.event) + ручний білдер дій
     з маніфестів девайсів (порожня заготовка при AI-офлайн = ручний шлях). */

export type Op = { op: 'create' | 'update'; rule?: any; rule_id?: string; name?: string; merged?: any; changes?: any; outcome?: { ready_at: string; goal?: string; heat_min?: number; cost_pln?: number; saved_pln?: number; window_start?: number } }
export type Proposal = { id: number; name: string; kind: string; explanation: string; operations: Op[]; status?: string; meta?: { event?: EventDraft } | null }
export type EventDraft = { title?: string; date?: string | null; date_from?: string | null; date_to?: string | null; time?: string | null }

export const DAYS: [string, number][] = [['Mon', 1], ['Tue', 2], ['Wed', 3], ['Thu', 4], ['Fri', 5], ['Sat', 6], ['Sun', 0]]

export function pad(n: number) { return String(n).padStart(2, '0') }

export function parseCron(cron: string): { time: string; dow: string } {
  const p = (cron ?? '').split(/\s+/)
  return { time: `${pad(Number(p[1] ?? 0))}:${pad(Number(p[0] ?? 0))}`, dow: p.length >= 5 ? p[4] : '*' }
}

export function buildCron(time: string, dow: string): string {
  const [h, m] = time.split(':')
  return `${Number(m)} ${Number(h)} * * ${dow || '*'}`
}

export function parseDow(dow: string): Set<number> {
  const out = new Set<number>()
  for (const part of (dow || '*').split(',')) {
    if (part === '*') return new Set(DAYS.map(([, n]) => n))
    const r = part.match(/^(\d+)-(\d+)$/)
    if (r) { for (let i = Number(r[1]); i <= Number(r[2]); i++) out.add(i) }
    else if (part) out.add(Number(part))
  }
  return out
}

export function buildDow(sel: Set<number>): string {
  if (sel.size === 7) return '*'
  const arr = [...sel].sort((a, b) => (a === 0 ? 7 : a) - (b === 0 ? 7 : b))
  if (arr.join() === '1,2,3,4,5') return '1-5'
  return arr.join(',')
}

export function dowLabel(dow: string, validity?: { date?: string | null; date_from?: string | null; date_to?: string | null } | null): string {
  if (validity?.date) return `only ${validity.date}`
  if (validity?.date_from && validity?.date_to)
    return `${validity.date_from} → ${validity.date_to}`
  if (validity && (validity.date_from || validity.date_to))
    return validity.date_from ? `from ${validity.date_from}` : `until ${validity.date_to}`
  if (dow === '*') return 'every day'
  if (dow === '1-5') return 'Mon–Fri'
  const sel = parseDow(dow)
  const names = DAYS.filter(([, n]) => sel.has(n)).map(([l]) => l)
  return names.join('+') || dow
}

export function describeOp(op: Op, devices: ReturnType<typeof deviceEntries>): string {
  const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
  const { time, dow } = parseCron(base.trigger?.cron ?? '')
  const acts = actionsHuman(devices, base.actions ?? [])
  const head = op.op === 'update'
    ? `Update “${englishText(op.name ?? base.name ?? op.rule_id)}”`
    : `Create “${englishText(base.name)}”`
  return `${head}: ${acts} — ${time} (${dowLabel(dow, base.validity)})`
}

export function errText(e: any): string {
  const d = e?.data?.detail ?? e?.data
  if (d?.errors)
    return englishError(`${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`,
      'Validation failed. Review the submitted values and try again.')
  return typeof d === 'string'
    ? englishError(d, 'The request could not be completed.')
    : (e?.message ?? 'Error')
}

/* ---------- edit state: time + weekday / date / RANGE (R7) ---------- */

type EditState = { time: string; days: Set<number>; date: string; dateFrom: string; dateTo: string; range: boolean }

function initEdit(op: Op): EditState {
  const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
  const { time, dow } = parseCron(base.trigger?.cron ?? '')
  const v = base.validity ?? {}
  return {
    time, days: parseDow(dow), date: v.date ?? '',
    dateFrom: v.date_from ?? '', dateTo: v.date_to ?? '',
    range: !v.date && !!(v.date_from || v.date_to),
  }
}

export function readyMinutes(outcome: Op['outcome'], startTime: string): number | null {
  if (!outcome?.ready_at) return null
  const [sh, sm] = startTime.split(':').map(Number)
  const [rh, rm] = outcome.ready_at.split(':').map(Number)
  let diff = (rh * 60 + rm) - (sh * 60 + sm)
  if (diff < 0) diff += 1440
  return diff
}

function rebuildOp(op: Op, ed: EditState): Op {
  // JS getDay(): 0=нд…6=сб — збігається з cron-полем дня тижня (0/7=нд)
  let dow: string
  let validity: any
  if (ed.range && ed.dateFrom && ed.dateTo) {
    // подія-діапазон: одне правило validity {date_from, date_to};
    // дні тижня в cron лишаються вибором користувача (all → '*')
    dow = buildDow(ed.days)
    validity = { date_from: ed.dateFrom, date_to: ed.dateTo }
  } else if (ed.date) {
    dow = String(new Date(ed.date + 'T00:00:00').getDay())
    validity = { date: ed.date }
  } else {
    dow = buildDow(ed.days)
    validity = null
  }
  const trigger = { kind: 'time', cron: buildCron(ed.time, dow) }
  if (op.op === 'create') {
    return { ...op, rule: { ...op.rule, trigger, validity } }
  }
  // update: зміни поверх поточного правила (незаторкнуті поля лишаються)
  return { ...op, changes: { ...(op.changes ?? {}), trigger, validity } }
}

function blankOp(name: string): Op {
  // порожня заготовка ручного шляху (R7): «що має статися» збирає користувач
  return { op: 'create', rule: { name, type: 'mandatory',
    trigger: { kind: 'time', cron: '0 9 * * *' }, actions: [],
    validity: null, explanation: '' } }
}

/* ---------- action builder з маніфестів (ручне складання, R7) ---------- */

function ActionRow({ act, devices, onChange, onRemove }: {
  act: { device: string; action: string; params: Record<string, any> }
  devices: ReturnType<typeof deviceEntries>
  onChange: (next: { device: string; action: string; params: Record<string, any> }) => void
  onRemove: () => void
}) {
  const entry = devices.find((x) => x.dev.id === act.device)
  const actions = entry?.dev?.actions ?? {}
  const spec: any = actions[act.action] ?? null
  const params = Object.entries(spec?.params ?? {}) as [string, any][]

  const pickDevice = (id: string) => onChange({ device: id, action: '', params: {} })
  const pickAction = (name: string) => {
    const s: any = actions[name]
    const defaults: Record<string, any> = {}
    for (const [k, p] of Object.entries(s?.params ?? {}) as [string, any][]) {
      if (p && typeof p === 'object' && 'default' in p) defaults[k] = p.default
    }
    onChange({ device: act.device, action: name, params: defaults })
  }
  const setParam = (k: string, v: any) =>
    onChange({ ...act, params: { ...act.params, [k]: v } })

  return (
    <div className="row" style={{ gap: 6, margin: '4px 0', flexWrap: 'wrap' }}>
      <select value={act.device} onChange={(e) => pickDevice(e.target.value)}>
        <option value="">device…</option>
        {devices.map((d) => (
          <option key={d.dev.id} value={d.dev.id}>{englishText(d.dev.name)}</option>
        ))}
      </select>
      {act.device && (
        <select value={act.action} onChange={(e) => pickAction(e.target.value)}>
          <option value="">action…</option>
          {Object.keys(actions).map((a) => (
            <option key={a} value={a}>{actionLabel(a)}</option>
          ))}
        </select>
      )}
      {params.map(([k, p]) => (
        p.type === 'enum' ? (
          <select key={k} value={act.params[k] ?? ''}
            onChange={(e) => setParam(k, e.target.value)}>
            {(p.values ?? []).map((v: string) => (
              <option key={v} value={v}>{valueLabel(v)}</option>
            ))}
          </select>
        ) : (
          <input key={k} type="number" style={{ width: 76 }}
            placeholder={paramLabel(k)}
            min={p.min} max={p.max} value={act.params[k] ?? ''}
            onChange={(e) => setParam(k, e.target.value === '' ? '' : Number(e.target.value))} />
        )
      ))}
      <button className="btn ghost tiny" onClick={onRemove} title="Remove action">✕</button>
    </div>
  )
}

type EvState = { title: string; date: string; dateFrom: string; dateTo: string; time: string }

export default function ProposalModal({ proposal, devices, onClose, onDone }: {
  proposal: Proposal
  devices: ReturnType<typeof deviceEntries>
  onClose: () => void
  onDone: (msg: string) => void
}) {
  const isCal = proposal.kind === 'calendar'
  const [ops, setOps] = useState<Op[]>(() =>
    isCal && proposal.operations.length === 0 ? [blankOp(proposal.name)] : proposal.operations)
  const [ev, setEv] = useState<EvState>(() => ({
    title: proposal.meta?.event?.title ?? proposal.name,
    date: proposal.meta?.event?.date ?? '',
    dateFrom: proposal.meta?.event?.date_from ?? '',
    dateTo: proposal.meta?.event?.date_to ?? '',
    time: proposal.meta?.event?.time ?? '',
  }))
  const [editing, setEditing] = useState(() =>
    isCal && proposal.operations.length === 0)
  const [edits, setEdits] = useState<EditState[]>(() =>
    (isCal && proposal.operations.length === 0 ? [blankOp(proposal.name)] : proposal.operations).map(initEdit))
  const [details, setDetails] = useState<Record<number, any>>({})
  const [considerDraws, setConsiderDraws] = useState(false)   // #46: враховувати забори
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  /* #46: перемикач «Consider draws» — тільки для водяного бойлера.
     Забори (змішування об'ємів, літри) — суто водяна фізика; електричний
     обігрівач теж термо-девайс (heat-preview малює криву), але водозаборів
     не має → чіп для нього не показуємо. */
  const hasBoilerHeat = ops.some((op) => {
    const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
    const heatAct = (base.actions ?? []).find(
      (a: any) => a.action === 'set_mode' && ['boost', 'eco'].includes(a.params?.mode))
    return !!heatAct && deviceType(devices, heatAct.device) === 'boiler'
  })

  const seqRef = useRef<Record<number, number>>({})

  const opTarget = (base: any): number | null => {
    const a = (base.actions ?? []).find((x: any) => x.action === 'set_target')
    return a ? Number(a.params?.target_c) : null
  }

  const heatActionOf = (i: number): any => {
    const op = ops[i]
    const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
    return (base.actions ?? []).find(
      (a: any) => a.action === 'set_mode' && ['boost', 'eco'].includes(a.params?.mode))
  }

  const expectedStartTemp = (i: number): number | null => {
    // очікувана t°C на момент спрацювання цієї дії: ціль ПОПЕРЕДНЬОЇ дії
    // режиму (напр. «повернення в eco» стартує з ~65°C після душу, не з поточної)
    let exp: number | null = null
    for (let j = 0; j < i; j++) {
      const b = ops[j].op === 'update' ? ops[j].merged : ops[j].rule
      const st = (b?.actions ?? []).find((a: any) => a.action === 'set_target')
      if (st && Number.isFinite(Number(st.params?.target_c))) exp = Number(st.params.target_c)
    }
    return exp
  }

  const fetchPreview = async (i: number, heatAct: any, target: number | null,
                              useDraws: boolean = considerDraws) => {
    const [h, m] = edits[i].time.split(':').map(Number)
    const readyMin = readyMinutes(ops[i].outcome, edits[i].time)
    // горизонт мусить покривати ready_at (+год) — вікно плану може бути раніше
    const minutes = Math.max(180, (readyMin ?? 0) + 60)
    let url = `/devices/${heatAct.device}/heat-preview?mode=${heatAct.params.mode}` +
      `&start_min=${h * 60 + m}&minutes=${minutes}`
    if (target != null) url += `&target_c=${target}`
    const ft = expectedStartTemp(i)
    if (ft != null && (target == null || ft > target)) url += `&from_temp=${ft}`
    // #46: майбутні водозабори у прогнозі (демо-забори + заплановані якорі)
    if (useDraws) {
      url += '&consider_draws=1'
      if (readyMin != null) url += `&ready_min=${(h * 60 + m + readyMin) % 1440}`
    }
    const seq = (seqRef.current[i] = (seqRef.current[i] ?? 0) + 1)
    const res = await api.get(url)
    if (seqRef.current[i] !== seq) return          // останнє введення виграє
    const prev = details[i]
    const det: any = { ...res, editTarget: target ?? res.target_c }
    const adj = useDraws ? res.adjusted : null
    if (adj?.applied) {
      // автоматичне застосування скоригованого плану (перемикач on):
      // зсув тригера назад + піднята ціль (set_target) + mode
      if (!prev?.adjustedApplied) det.shiftedFrom = edits[i].time
      if (adj.start_shift_min) setEdit(i, { time: addTime(edits[i].time, -adj.start_shift_min) })
      det.editTarget = adj.target_c
      det.adjustedApplied = true
      det.adjustedMode = adj.mode
    } else if (prev?.adjustedApplied && prev?.shiftedFrom) {
      setEdit(i, { time: prev.shiftedFrom })       // перемикач off: час назад
    }
    setDetails((d) => ({ ...d, [i]: det }))
  }

  const flipDraws = () => {
    const next = !considerDraws
    setConsiderDraws(next)
    // перекреслити відкриті деталі з новим прапорцем
    ops.forEach((_op, i) => {
      if (details[i]) {
        const heatAct = heatActionOf(i)
        if (heatAct) fetchPreview(i, heatAct, details[i].editTarget ?? null, next)
      }
    })
  }

  const toggleDetails = async (i: number, heatAct: any, base: any) => {
    if (details[i]) {
      setDetails((d) => { const n = { ...d }; delete n[i]; return n })
      return
    }
    // ціль із самого правила (set_target) — якщо ШІ її запропонував
    await fetchPreview(i, heatAct, opTarget(base))
  }

  const changeTarget = (i: number, heatAct: any, v: string) => {
    const t = Number(v)
    if (!Number.isFinite(t)) return
    setDetails((d) => d[i] ? { ...d, [i]: { ...d[i], editTarget: t } } : d)
    fetchPreview(i, heatAct, Math.min(85, Math.max(30, t)))
  }

  const reject = async () => {
    setBusy(true)
    try {
      await api.post(`/proposals/${proposal.id}/reject`)
      onDone(`Cancelled: “${englishText(proposal.name)}” — no changes made`)
    } catch (e: any) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const accept = async (editedOps?: Op[]) => {
    setBusy(true); setErr(null)
    try {
      let body: any = {}
      if (editedOps) {
        body = { operations: editedOps }
      } else {
        // редаговану в деталях цільову t°C запікаємо в правило як set_target —
        // режим лишається самодостатнім (не залежить від цілі девайса «на зараз»)
        // #46: перемикач on + скоригований план — час тригера вже зсунутий в edits
        // (rebuildOp), mode замінюється в наявному set_mode, ціль — set_target
        const baked = ops.map((op, i) => {
          const det = details[i]
          let cur = op
          if (considerDraws && det?.adjustedApplied) cur = rebuildOp(cur, edits[i])
          if (!det) return cur
          let acts: any[] = (cur.op === 'update'
            ? (cur.merged?.actions ?? []) : (cur.rule?.actions ?? []))
          const extra: any[] = []
          if (det.editTarget && det.editTarget !== det.target_c) {
            extra.push({ device: det.device, action: 'set_target',
                         params: { target_c: det.editTarget } })
          }
          if (considerDraws && det.adjustedApplied && det.adjustedMode) {
            const hit = acts.find((a: any) => a.action === 'set_mode' && a.device === det.device)
            if (hit && hit.params?.mode !== det.adjustedMode) {
              acts = acts.map((a: any) => a === hit
                ? { ...a, params: { ...a.params, mode: det.adjustedMode } } : a)
            } else if (!hit) {
              extra.push({ device: det.device, action: 'set_mode',
                           params: { mode: det.adjustedMode } })
            }
          }
          if (extra.length || acts !== (cur.op === 'update'
              ? (cur.merged?.actions ?? []) : (cur.rule?.actions ?? []))) {
            cur = cur.op === 'create'
              ? { ...cur, rule: { ...cur.rule, actions: [...acts, ...extra] } }
              : { ...cur, changes: { ...(cur.changes ?? {}), actions: [...acts, ...extra] } }
          }
          return cur
        })
        if (baked.some((o, i) => o !== ops[i])) {
          body = { operations: baked }
        }
      }
      if (isCal) {
        // R7: чернетка події йдеть у meta — CalendarEvent(source='user')
        // створюється на accept з цієї meta
        const event: EventDraft = {
          title: ev.title || proposal.name,
          date: ev.date || null,
          date_from: ev.dateFrom || null,
          date_to: ev.dateTo || null,
          time: ev.time || null,
        }
        body = { ...body, meta: { event } }
      }
      const res = await api.post(`/proposals/${proposal.id}/accept`, body)
      const parts = [
        res.created?.length ? `${res.created.length} rules created` : '',
        res.updated?.length ? `${res.updated.length} updated` : '',
        res.event ? `event “${englishText(res.event.title)}” added to calendar` : '',
      ].filter(Boolean).join(', ')
      onDone(`✅ “${englishText(proposal.name)}” activated: ${parts || 'no changes'}`)
    } catch (e: any) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const setEdit = (i: number, patch: Partial<EditState>) =>
    setEdits((es) => es.map((e, j) => (j === i ? { ...e, ...patch } : e)))

  const editReady = (i: number): boolean => {
    const e = edits[i]
    const hasActions = ((ops[i].op === 'create' ? ops[i].rule?.actions : ops[i].merged?.actions) ?? []).length > 0
    if (!hasActions) return false
    if (e.range) return !!(e.dateFrom && e.dateTo)
    return e.days.size > 0 || !!e.date
  }

  return (
    <div className="modal-backdrop">
      <div className="modal">
        <div className="modal-head">
          <div className="row" style={{ marginBottom: 4 }}>
            <Pix name={isCal ? 'calendar' : proposal.kind === 'update' ? 'rule' : 'mood'} state="blue" size={18} />
            <b>{isCal ? 'EVENT PROPOSAL' : proposal.kind === 'update' ? 'CHANGE PROPOSAL' : 'MODE PROPOSAL'}: {englishText(proposal.name)}</b>
          </div>
          {proposal.explanation && <div className="dim">
            {englishError(proposal.explanation, 'AI-generated proposal.')}
          </div>}
          {hasBoilerHeat && (
            <div className="row" style={{ marginTop: 6 }}>
              <button className={`chip${considerDraws ? ' on' : ''}`}
                      title="#46: future water draws (demo + scheduled) affect the heat forecast"
                      onClick={flipDraws}>
                ⚖️ Consider draws: {considerDraws ? 'ON' : 'OFF'}
              </button>
              <span className="dim" style={{ fontSize: 11 }}>
                heat forecast accounts for future water draws (demo + scheduled)
              </span>
            </div>
          )}
        </div>

        {/* R7: чернетка події (meta.event) — CalendarEvent(source='user') на accept */}
        {isCal && (
          <div className="rp-block" style={{ padding: 10, marginBottom: 8 }}>
            <div className="sub-h" style={{ marginBottom: 6 }}>EVENT</div>
            {editing ? (
              <>
                <label style={{ display: 'block', marginBottom: 6 }}>
                  Title{' '}
                  <input value={ev.title} style={{ width: '70%' }}
                    onChange={(e) => setEv((v) => ({ ...v, title: e.target.value }))} />
                </label>
                <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <label>
                    From{' '}
                    <input type="date" value={ev.dateFrom}
                      onChange={(e) => setEv((v) => ({ ...v, dateFrom: e.target.value, date: '' }))} />
                  </label>
                  <label>
                    To{' '}
                    <input type="date" value={ev.dateTo}
                      onChange={(e) => setEv((v) => ({ ...v, dateTo: e.target.value, date: '' }))} />
                  </label>
                  <label>
                    Time{' '}
                    <input type="time" value={ev.time}
                      onChange={(e) => setEv((v) => ({ ...v, time: e.target.value }))} />
                  </label>
                </div>
                <div className="dim" style={{ fontSize: 11.5, marginTop: 4 }}>
                  Range with no time = all-day event. Leave both dates empty if
                  this is a recurring-only plan.
                </div>
              </>
            ) : (
              <div className="dim" style={{ fontSize: 12.5 }}>
                {ev.date ? `${ev.date}${ev.time ? ` ${ev.time}` : ''}` :
                  (ev.dateFrom && ev.dateTo) ? `${ev.dateFrom} → ${ev.dateTo}${ev.time ? ` ${ev.time}` : ''}` :
                  'no event dates yet — press Edit to set them'}
              </div>
            )}
          </div>
        )}

        <div className="ops">
          {ops.map((op, i) => {
            const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
            const { time, dow } = parseCron(base.trigger?.cron ?? '')
            const heatAct = (base.actions ?? []).find(
              (a: any) => a.action === 'set_mode' && ['boost', 'eco'].includes(a.params?.mode))
            const targetAct = (base.actions ?? []).find((a: any) => a.action === 'set_target')
            return (
              <div key={i} className="op">
                {op.outcome ? (
                  <>
                    <div className="op-outcome">
                      ✅ {englishText(op.outcome.goal || 'Ready')} — <b>at {op.outcome.ready_at}</b>
                    </div>
                    <div className="dim op-note">
                      Triggers at {time} · {dowLabel(dow, base.validity)}
                      {op.outcome?.saved_pln != null &&
                        ` · 💰 plan: ${op.outcome.cost_pln} PLN (saves ~${op.outcome.saved_pln} PLN)`}
                      {base.explanation
                        ? ` — ${englishError(base.explanation, 'Rule explanation')}` : ''}
                    </div>
                  </>
                ) : (
                  <>
                    <div className="op-title">{describeOp(op, devices)}</div>
                    {base.explanation && (
                      <div className="dim op-note">
                        {englishError(base.explanation, 'Rule explanation')}
                      </div>
                    )}
                  </>
                )}

                {targetAct && !editing && (
                  <div className="row" style={{ marginTop: 4 }}>
                    <span className="chip on">
                      🔥 Heat to {targetAct.params?.target_c}°C
                    </span>
                  </div>
                )}

                {heatAct && !editing && (
                  <button className="btn ghost tiny" style={{ marginTop: 8 }}
                    onClick={() => toggleDetails(i, heatAct, base)}>
                    {details[i] ? 'Hide details' : 'Details 📈'}
                  </button>
                )}
                {details[i] && (
                  <div className="op-details">
                    <HeatChart p={details[i]} startLabel={time}
                      readyMin={readyMinutes(op.outcome, time)}
                      readyAt={op.outcome?.ready_at ?? ''} />
                    <div className="dim" style={{ fontSize: 12, marginTop: 4 }}>
                      {details[i].from_temp != null
                         ? <>Starts at ~{details[i].from_temp}°C (after the
                            previous mode action); hot water at{' '}</>
                         : <>With current conditions: now {details[i].current_temp_c}°C; hot water at{' '}</>}
                      <input className="target-in" type="number" min={30} max={85}
                        value={details[i].editTarget}
                        onChange={(e) => changeTarget(i, heatAct, e.target.value)} /> °C
                      {details[i].reaches_target_min
                        ? `, ready in ~${details[i].reaches_target_min} min` : ''}
                      {' '}· forecast through {addTime(time, details[i].points?.[details[i].points.length - 1]?.min ?? 180)}
                      {details[i].editTarget !== details[i].target_c &&
                        ' — this temperature will be baked into the rule'}
                    </div>
                    {details[i].adjusted && (
                      <div className="dim" style={{ fontSize: 12, marginTop: 2,
                        color: details[i].adjusted.applied ? 'var(--ok)' : 'var(--warn)' }}>
                        ⚖️ {details[i].adjusted.note}
                      </div>
                    )}
                  </div>
                )}

                {editing && (
                  <div className="op-edit">
                    <label>
                      Time{' '}
                      <input type="time" value={edits[i].time}
                        onChange={(e) => setEdit(i, { time: e.target.value })} />
                    </label>
                    {!edits[i].range && (
                      <div className="days">
                        {DAYS.map(([label, n]) => (
                          <button key={n}
                            className={`chip${edits[i].days.has(n) ? ' on' : ''}`}
                            onClick={() => {
                              const days = new Set(edits[i].days)
                              days.has(n) ? days.delete(n) : days.add(n)
                              setEdit(i, { days, date: '' })
                            }}>{label}</button>
                        ))}
                      </div>
                    )}
                    <label>
                      Specific date only{' '}
                      <input type="date" value={edits[i].date}
                        onChange={(e) => setEdit(i, { date: e.target.value, dateFrom: '', dateTo: '', range: false })} />
                    </label>
                    <label className="row" style={{ gap: 6 }}>
                      <input type="checkbox" checked={edits[i].range}
                        onChange={(e) => setEdit(i, { range: e.target.checked, date: '' })} />
                      Date range (vacation / trip — one rule for the whole span)
                    </label>
                    {edits[i].range && (
                      <div className="row" style={{ gap: 8 }}>
                        <label>
                          From{' '}
                          <input type="date" value={edits[i].dateFrom}
                            onChange={(e) => setEdit(i, { dateFrom: e.target.value })} />
                        </label>
                        <label>
                          To{' '}
                          <input type="date" value={edits[i].dateTo}
                            onChange={(e) => setEdit(i, { dateTo: e.target.value })} />
                        </label>
                      </div>
                    )}
                    {isCal && op.op === 'create' && (
                      <div style={{ marginTop: 6 }}>
                        <div className="sub-h" style={{ marginBottom: 2 }}>WHAT SHOULD HAPPEN</div>
                        {((op.rule?.actions ?? []) as any[]).map((a, j) => (
                          <ActionRow key={j} act={a} devices={devices}
                            onChange={(next) => {
                              const rule = { ...op.rule, actions: (op.rule?.actions ?? []).map((x: any, q: number) => q === j ? next : x) }
                              setOps((os) => os.map((o, q) => q === i ? { ...o, rule } : o))
                            }}
                            onRemove={() => {
                              const rule = { ...op.rule, actions: (op.rule?.actions ?? []).filter((_: any, q: number) => q !== j) }
                              setOps((os) => os.map((o, q) => q === i ? { ...o, rule } : o))
                            }} />
                        ))}
                        <button className="btn ghost tiny" style={{ marginTop: 4 }}
                          onClick={() => {
                            const rule = { ...op.rule, actions: [...(op.rule?.actions ?? []), { device: '', action: '', params: {} }] }
                            setOps((os) => os.map((o, q) => q === i ? { ...o, rule } : o))
                          }}>+ add action</button>
                      </div>
                    )}
                    {!editReady(i) && (
                      <div className="op-warn">
                        {((ops[i].op === 'create' ? ops[i].rule?.actions : ops[i].merged?.actions) ?? []).length === 0
                          ? 'Add at least one action.'
                          : edits[i].range
                            ? 'Set the date range (from and to).'
                            : 'Select at least one weekday or date.'}
                      </div>
                    )}
                    <div className="dim" style={{ fontSize: 12 }}>
                      (Actions are locked by validator safeguards: {englishText(base.name)})
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>

        {err && <div className="pg-error">{err}</div>}

        <div className="modal-actions">
          {editing ? (
            <>
              <button className="btn" disabled={busy}
                onClick={() => {
                  if (!edits.every((_, i) => editReady(i))) {
                    setErr('VALIDATION_FAILED: one of the operations is missing a schedule, actions, or a date range.')
                    return
                  }
                  accept(ops.map((op, i) => rebuildOp(op, edits[i])))
                }}>Apply changes</button>
              <button className="btn ghost" disabled={busy} onClick={() => setEditing(false)}>
                Back</button>
            </>
          ) : (
            <>
              <button className="btn" disabled={busy} onClick={() => accept()}>Accept</button>
              <button className="btn ghost" disabled={busy} onClick={() => setEditing(true)}>
                Edit</button>
              <button className="btn ghost" disabled={busy} onClick={reject}>Cancel</button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

/* ---------- Details: heating/cooling curve (mirrors backend tick) ---------- */

export function addTime(t: string, mins: number): string {
  const [h, m] = t.split(':').map(Number)
  const total = (((h * 60 + m + mins) % 1440) + 1440) % 1440
  return `${pad(Math.floor(total / 60))}:${pad(total % 60)}`
}

export function HeatChart({ p, startLabel, readyMin, readyAt }: {
  p: any; startLabel: string; readyMin: number | null; readyAt: string
}) {
  const [hover, setHover] = useState<{ min: number; temp_c: number } | null>(null)
  const W = 560, H = 190, PL = 48, PR = 20, PT = 26, PB = 30
  const pts: { min: number; temp_c: number }[] = p.points ?? []
  // #46: скоригований план (з урахуванням заборів) — пунктирна крива поруч
  const adj: any = p.adjusted?.applied ? p.adjusted : null
  const adjPts: { min: number; temp_c: number }[] = adj?.points ?? []
  const xMax = Math.max(pts[pts.length - 1]?.min ?? 180,
                        adjPts[adjPts.length - 1]?.min ?? 0)
  const temps = [...pts, ...adjPts].map((q) => q.temp_c)
  const yMin = Math.min(...temps, 50) - 4
  const yMax = Math.max(...temps, 50) + 4
  const x = (m: number) => PL + (m / xMax) * (W - PL - PR)
  const y = (t: number) => H - PB - ((t - yMin) / (yMax - yMin)) * (H - PT - PB)
  const path = pts.map((q, j) => `${j ? 'L' : 'M'} ${x(q.min)} ${y(q.temp_c)}`).join(' ')
  const readyPoint = readyMin != null
    ? pts.reduce((a, q) => (Math.abs(q.min - readyMin) < Math.abs(a.min - readyMin) ? q : a), pts[0])
    : null
  // часова сітка: поділки з АБСОЛЮТНИМИ годинниками
  const step = xMax > 240 ? 60 : 30
  const ticks: { min: number; label: string }[] = []
  for (let m = 0; m <= xMax; m += step) ticks.push({ min: m, label: addTime(startLabel, m) })
  // вісь температур зліва
  const tstep = (yMax - yMin) > 50 ? 20 : 10
  const yticks: number[] = []
  for (let t = Math.ceil(yMin / tstep) * tstep; t <= yMax; t += tstep) yticks.push(t)

  const onMove = (e: any) => {
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width || !pts.length) return
    const vx = (e.clientX - rect.left) * (W / rect.width)
    if (vx < PL || vx > W - PR) { setHover(null); return }
    const m = ((vx - PL) / (W - PL - PR)) * xMax
    setHover(pts.reduce((a, q) => (Math.abs(q.min - m) < Math.abs(a.min - m) ? q : a), pts[0]))
  }

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve" style={{ marginTop: 8 }}
      onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      {/* вертикальна часова сітка */}
      {ticks.map((tk) => (
        <g key={tk.min}>
          <line x1={x(tk.min)} x2={x(tk.min)} y1={PT - 6} y2={H - PB + 4}
                stroke="var(--line)" strokeDasharray="3 4" strokeWidth={1} />
          <text x={x(tk.min)} y={H - 8} fontSize={10.5} fill="var(--dim)"
                textAnchor="middle">{tk.label}</text>
        </g>
      ))}
      {/* горизонтальна сітка температур + підписи зліва */}
      {yticks.map((t) => (
        <g key={t}>
          <line x1={PL} x2={W - PR} y1={y(t)} y2={y(t)} stroke="var(--line)"
                strokeDasharray="3 4" strokeWidth={1} />
          <text x={PL - 6} y={y(t) + 3.5} fontSize={10.5} fill="var(--dim)"
                textAnchor="end">{t}°</text>
        </g>
      ))}
      <text x={PL - 6} y={PT - 10} fontSize={11} fill="var(--dim)" textAnchor="end">t°C</text>
      <line x1={PL} x2={W - PR} y1={y(50)} y2={y(50)} stroke="#c34f4f"
            strokeDasharray="6 4" strokeWidth={1.2} />
      <text x={PL + 4} y={y(50) - 4} fontSize={11} fill="#c34f4f">
        Comfort threshold: 50°C
      </text>
      <path d={path} fill="none" stroke="var(--accent)" strokeWidth={2.5} />
      {adj && adjPts.length > 1 && (
        <>
          <path d={adjPts.map((q, j) => `${j ? 'L' : 'M'} ${x(q.min)} ${y(q.temp_c)}`).join(' ')}
                fill="none" stroke="var(--ok)" strokeWidth={2} strokeDasharray="6 3" />
          <text x={x(adjPts[adjPts.length - 1].min) - 6}
                y={y(adjPts[adjPts.length - 1].temp_c) - 6} fontSize={11}
                fill="var(--ok)" textAnchor="end">⚖️ adjusted plan</text>
        </>
      )}
      {/* #46: хвилини заборів води (провали кривої) */}
      {(p.draws ?? []).map((d: any, k: number) => (
        <g key={`draw${k}`}>
          <circle cx={x(d.min)} cy={y(d.temp_after_c)} r={4} fill="var(--blue)" />
          <text x={x(d.min)} y={y(d.temp_after_c) - 9} fontSize={11}
                textAnchor="middle" fill="var(--blue)">
            💧{Math.round(d.liters)}L
          </text>
        </g>
      ))}
      <circle cx={x(0)} cy={y(pts[0]?.temp_c ?? 40)} r={3.5} fill="var(--accent)" />
      {p.reaches_target_min != null && (
        <text x={x(p.reaches_target_min)} y={y(p.target_c) + 18} fontSize={11}
              fill="var(--dim)" textAnchor="middle">
          to {p.target_c}°C in ~{p.reaches_target_min} min
        </text>
      )}
      {readyPoint && (
        <>
          <line x1={x(readyPoint.min)} x2={x(readyPoint.min)} y1={PT - 6}
                y2={y(readyPoint.temp_c)} stroke="var(--warn)" strokeDasharray="4 4" />
          <circle cx={x(readyPoint.min)} cy={y(readyPoint.temp_c)} r={4.5}
                  fill={readyPoint.temp_c >= 50 ? 'var(--ok)' : 'var(--warn)'} />
          <text x={Math.min(Math.max(x(readyPoint.min), PL + 56), W - PR - 56)}
                y={y(readyPoint.temp_c) - 8} fontSize={12}
                textAnchor="middle" fill="var(--text)">
            🚿 {readyAt} · {readyPoint.temp_c.toFixed(1)}°C
          </text>
        </>
      )}
      {hover && (
        <g>
          <line x1={x(hover.min)} x2={x(hover.min)} y1={PT - 6} y2={H - PB}
                stroke="var(--accent)" strokeWidth={1} />
          <circle cx={x(hover.min)} cy={y(hover.temp_c)} r={3.5} fill="var(--accent)" />
          <rect x={Math.min(Math.max(x(hover.min) - 52, PL), W - PR - 108)} y={PT - 22}
                width={104} height={17} rx={4} fill="var(--panel, #12161e)"
                stroke="var(--line)" />
          <text x={Math.min(Math.max(x(hover.min), PL + 52), W - PR - 56)} y={PT - 10}
                fontSize={11} textAnchor="middle" fill="var(--text)">
            {addTime(startLabel, hover.min)} · {hover.temp_c.toFixed(1)}°C
          </text>
        </g>
      )}
    </svg>
  )
}
