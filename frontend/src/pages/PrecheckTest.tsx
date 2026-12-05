import { useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { api, MeDto } from '../api/client'
import { useHomeWs } from '../api/ws'
import { englishError, englishPrompt, englishText } from '../i18n'

/* =====================================================================
   Dynamic-rule pre-check demo (A1b, docs/FEATURES.md).

   Scenario 1 (“Pre-check T−5”): create a dynamic rule (lights at HH:MM,
   presence=home guard), run leave_early, advance to T−6 in fast mode, then let
   the clock run naturally until the prompt arrives at T−5. The answer is applied
   at T. The page shows WS events, rule executions, sensor state, and LLM calls.

   Scenario 2 (“Memory”): create a dynamic rule without a guard, generate 3 days
   of history, then learn the expected presence context.
   ===================================================================== */

/* ---------- Time helpers (Date is only used for minute arithmetic) ---------- */
const parseSrv = (s: unknown) => new Date(String(s).replace(' ', 'T'))
const hm = (d: Date) =>
  `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
const dateStr = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const addMin = (d: Date, m: number) => new Date(d.getTime() + m * 60000)

async function getNow(): Promise<Date> {
  const t = await api.get('/sim/time')
  return parseSrv(t.now)
}

async function waitUntil(pred: () => Promise<boolean>, timeoutMs: number,
                         everyMs = 400): Promise<boolean> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await pred()) return true
    await new Promise((r) => setTimeout(r, everyMs))
  }
  return false
}

function errText(e: any): string {
  const d = e?.data?.detail
  if (typeof d === 'string') return englishError(d, 'The request could not be completed.')
  if (d?.errors)
    return englishError(`${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`,
      'Validation failed. Review the rule and try again.')
  return e?.message ?? 'Unknown error'
}

type StepStatus = 'idle' | 'run' | 'done' | 'err'
type Step = { status: StepStatus; note: string }

type Plan = {
  fire: Date; leave: Date; precheck: Date
  ruleId: string; hhmm: string
}

export default function PrecheckTest() {
  // issue #50: демо-сторінка симуляції — без права module:sim недоступна
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const [hhmm, setHhmm] = useState('19:00')
  const [plan, setPlan] = useState<Plan | null>(null)
  const planRef = useRef<Plan | null>(null)   // для послідовних кроків без stale-closure
  const [steps, setSteps] = useState<Record<string, Step>>(initSteps())
  const [prompt, setPrompt] = useState<any | null>(null)
  const promptRef = useRef<any | null>(null)  // промпт саме НАШОГО правила (з WS)
  const [answered, setAnswered] = useState<string | null>(null)
  const [execs, setExecs] = useState<any[]>([])
  const [feed, setFeed] = useState<{ ts: string; text: string }[]>([])
  const [sensors, setSensors] = useState<{ presence: string; light: string } | null>(null)
  const [learnRule, setLearnRule] = useState<any | null>(null)
  const [busy, setBusy] = useState(false)

  const { data: sim } = useQuery({
    queryKey: ['sim-pre'],
    queryFn: () => api.get('/sim/time'),
    refetchInterval: 1000,
  })
  const now: Date | null = sim ? parseSrv(sim.now) : null

  const refSensors = async () => {
    const d = await api.get('/rooms')
    const devs = (d as any).rooms.flatMap((r: any) => r.devices)
    setSensors({
      presence: devs.find((x: any) => x.id === 'presence_hall')?.state?.presence ?? '—',
      light: devs.find((x: any) => x.id === 'light_living')?.state?.power ?? '—',
    })
    return d   // react-query вимагає не-undefined від queryFn
  }
  useQuery({ queryKey: ['sensors-pre'], queryFn: refSensors })

  const refExecs = async () => {
    const p = planRef.current
    if (!p) return
    try { setExecs(await api.get(`/rules/${p.ruleId}/executions?limit=10`)) } catch { /* ignore */ }
  }

  const logFeed = (text: string) =>
    setFeed((f) => [{ ts: new Date().toLocaleTimeString(), text }, ...f].slice(0, 60))

  useHomeWs((m) => {
    if (m.type === 'quick_prompt') {
      logFeed(`📨 quick_prompt: “${englishPrompt(m.data.question)}” fire_at=${m.data.fire_at}`)
      // картка показує лише промпт НАШОГО тест-правила (інші правила теж пре-чекаються)
      if (m.data.rule_id && m.data.rule_id === planRef.current?.ruleId) {
        promptRef.current = m.data
        setPrompt(m.data)
      }
    }
    if (m.type === 'precheck_resolved') {
      logFeed(`✅ precheck_resolved: ${m.data.decision} (by ${englishText(m.data.decided_by)})`)
      refExecs()
      setPrompt(null)
    }
    if (m.type === 'rule_fired') {
      logFeed(`⚡ rule_fired: ${englishText(m.data.name)} [${m.data.type}/${m.data.origin}]`)
      refExecs()
    }
    if (m.type === 'arbitration')
      logFeed(`⚖ arbitration: ${m.data.decision} — ${englishError(m.data.reason, 'Context differs from the expected pattern.')}`)
    if (m.type === 'history_ready')
      logFeed(`📚 history_ready: through ${m.data.until}`)
    if (m.type === 'device_state' &&
        (m.data.id === 'presence_hall' || m.data.id === 'light_living')) {
      const st = m.data.state as any
      logFeed(`🔄 ${m.data.id}: ${JSON.stringify(st?.presence ?? st?.power)}`)
      refSensors()
    }
  })

  // issue #50: guard ПІСЛЯ всіх хуків — демо-сторінка симуляції без права недоступна
  if (me && !me.permissions.sim) {
    return (
      <div>
        <div className="sec-title">══════ <b>PRE-CHECK DEMO</b> ══════</div>
        <div className="card dim">
          This demo page controls the simulated clock and is not available for
          your profile (issue #50: a profile with all rights, without
          simulation features).
        </div>
      </div>
    )
  }

  const setS = (k: string, patch: Partial<Step>) =>
    setSteps((p) => ({ ...p, [k]: { ...p[k], ...patch } }))

  const run = async (key: string, fn: () => Promise<string>) => {
    setS(key, { status: 'run', note: 'Running…' })
    try {
      setS(key, { status: 'done', note: await fn() })
    } catch (e: any) {
      setS(key, { status: 'err', note: errText(e) })
      throw e
    }
  }

  /* ---------- Сценарій 1: кроки ---------- */

  // 1. dynamic-правило «світло о HH:MM», guard presence=home, пре-чек 5 хв
  const sCreate = async (): Promise<string> => {
    const now = await getNow()
    const [h, m] = hhmm.split(':').map(Number)
    let fire = new Date(now.getTime())
    fire.setHours(h, m, 0, 0)
    if (fire.getTime() < now.getTime() + 25 * 60000) fire = addMin(fire, 24 * 60)
    const res = await api.post('/rules', {
      name: `Pre-check test: lights at ${hm(fire)}`,
      type: 'dynamic',
      trigger: { kind: 'time', cron: `${fire.getMinutes()} ${fire.getHours()} * * *` },
      actions: [{ device: 'light_living', action: 'turn_on', params: {} }],
      context_guard: {
        expect: [{ device: 'presence_hall', field: 'presence', op: 'eq', value: 'home' }],
        source: 'manual',
        pre_check_min: 5,          // пре-чек за 5 хв
        on_no_answer: 'execute',  // без відповіді — виконати (узгоджено)
      },
    })
    const p: Plan = { fire, leave: addMin(fire, -10), precheck: addMin(fire, -5),
                     ruleId: res.id, hhmm: hm(fire) }
    planRef.current = p
    setPlan(p)
    return `Rule “${res.id}” created; scheduled for ${dateStr(fire)} ${hm(fire)}`
  }

  // 2. мешканець нестандартно виходить о T−10
  const sScenario = async () => {
    const p = planRef.current
    if (!p) throw new Error('Complete step 1 first.')
    const res = await api.post('/sim/scenario/leave_early',
                               { date: dateStr(p.fire), at: hm(p.leave) })
    return `At ${res.at}, presence → away (date ${res.date})`
  }

  // 3. fast-промотування до T−6 (у fast пре-чеки не створюються — це теж тест)
  const sSkip = async () => {
    const p = planRef.current
    if (!p) throw new Error('Complete step 1 first.')
    const target = addMin(p.fire, -6)
    const minutes = Math.max(1, Math.round((target.getTime() - (await getNow()).getTime()) / 60000))
    await api.post('/sim/skip', { minutes })
    const ok = await waitUntil(async () => (await getNow()).getTime() >= target.getTime(), 180000)
    if (!ok) throw new Error('Time skip did not finish in time.')
    return `Advanced to ${hm(target)} (T−6); fast mode: 0 prompts ✓`
  }

  // 4. природний хід до T−5: пре-чек звіряє guard → запитання.
  // Далі час сповільнюється до 6x («режим роздумів»): у людини ~50 реальних
  // секунд на відповідь, замість ~4 с при 60x.
  const sRoll = async () => {
    const p = planRef.current
    if (!p) throw new Error('Complete step 1 first.')
    await api.post('/sim/speed', { speed: 60 })
    setPrompt(null)
    const got = await waitUntil(async () => {
      const list = await api.get('/chat/prompts')
      return Array.isArray(list) && list.length > 0
    }, 30000, 500)
    if (!got) throw new Error('No prompt appeared. Check that the rule is dynamic and has a guard.')
    // наш промпт уже міг прилетіти по WS (з rule_id); фолбек — список промптів
    if (!promptRef.current) {
      const list = await api.get('/chat/prompts')
      setPrompt(list[0])
    }
    await api.post('/sim/speed', { speed: 6 })
    return `At ${hm(p.precheck)}, the pre-check detected a mismatch; clock slowed to 6x`
  }

  /* ---------- відповідь на пре-чек ---------- */
  const answer = async (value: string) => {
    if (!prompt) return
    setS('answer', { status: 'run', note: 'Submitting…' })
    try {
      const res: any = await api.post(`/chat/prompts/${prompt.id}/answer`, { answer: value })
      setAnswered(value)
      setPrompt(null)
      setS('answer', { status: 'done', note: `“${englishText(value)}” accepted; applies at ${String(res.applied_at).slice(11, 16)} (not immediately).` })
    } catch (e: any) {
      setS('answer', { status: 'err', note: errText(e) })
    }
  }

  const noAnswer = () => {
    setAnswered('(no answer)')
    setS('answer', { status: 'done', note: 'No answer — the default “execute” decision applies at T.' })
  }

  /* ---------- дочекатись T і побачити вердикт ---------- */
  const sFire = async () => {
    const p = planRef.current
    if (!p) throw new Error('Complete step 1 first.')
    await api.post('/sim/speed', { speed: 60 })   // назад у «нормальний» час
    const ok = await waitUntil(async () => (await getNow()).getTime() >= p.fire.getTime(), 60000)
    if (!ok) throw new Error('The clock did not reach T.')
    await new Promise((r) => setTimeout(r, 1500)) // хвилинний крок рушія
    const rows = await api.get(`/rules/${p.ruleId}/executions?limit=10`)
    setExecs(rows)
    refSensors()
    const last = rows[0]
    return last
      ? `At ${hm(p.fire)}: status=${last.status} · ${englishError(JSON.stringify(last.detail).slice(0, 90), 'Execution details available.')}`
      : 'The log is empty. Refresh and try again.'
  }

  const prepare = async () => {
    setBusy(true)
    setAnswered(null)
    setPrompt(null)
    promptRef.current = null
    setSteps(initSteps())
    try {
      await run('create', sCreate)
      await run('scenario', sScenario)
      await run('skip', sSkip)
      await run('roll', sRoll)
    } catch { /* помилка вже у нотатці кроку */ }
    setBusy(false)
  }

  const waitFire = async () => {
    setBusy(true)
    try { await run('fire', sFire) } catch { /* у нотатці */ }
    setBusy(false)
  }

  /* ---------- Сценарій 2: пам'ять / автонавчання ---------- */
  const lCreate = async () => {
    const res = await api.post('/rules', {
      name: 'Memory test (no guard)', type: 'dynamic',
      trigger: { kind: 'time', cron: '0 21 * * *' },
      actions: [{ device: 'light_living', action: 'turn_on', params: {} }],
      // context_guard НЕ задаємо — сервер має навчити сам
    })
    const rules = await api.get('/rules')
    setLearnRule(rules.find((x: any) => x.id === res.id) ?? null)
    return `Rule “${res.id}”; inspect the guard below (source should be “learning”).`
  }

  const lHist = async () => {
    const t0 = await getNow()
    await api.post('/sim/generate_history', { days: 3 })
    const ok = await waitUntil(async () =>
      (await getNow()).getTime() >= addMin(t0, 3 * 1440 - 2).getTime(), 300000, 1000)
    if (!ok) throw new Error('History generation did not finish.')
    return 'Generated 3 days of presence history (Time Machine advanced the clock).'
  }

  const lLearn = async () => {
    if (!learnRule) throw new Error('Create a rule first.')
    const res = await api.post(`/rules/${learnRule.id}/learn-guard`)
    setLearnRule((r: any) => ({ ...r, context_guard: res.context_guard }))
    const g = res.context_guard
    if (g.source !== 'learned')
      throw new Error(`Not enough data yet: source=${g.source}, ${g.samples} samples.`)
    return `Learned automatically: presence=${g.expect[0]?.value} (${g.samples} samples).`
  }

  const runL = async (key: 'l_create' | 'l_hist' | 'l_learn', fn: () => Promise<string>) => {
    setBusy(true)
    try { await run(key, fn) } catch { /* у нотатці */ }
    setBusy(false)
  }

  /* ---------- рендер ---------- */
  const Dot = ({ s }: { s: StepStatus }) =>
    <span className={`dot dot-${s}`}>{s === 'done' ? '✓' : s === 'err' ? '✗' : s === 'run' ? '…' : '•'}</span>

  const StepRow = ({ k, label }: { k: string; label: string }) => (
    <div className="step">
      <Dot s={steps[k].status} />
      <span className="dim">{label}</span>
      {steps[k].note && <span className="step-note">{steps[k].note}</span>}
    </div>
  )

  return (
    <div>
      <div className="card" style={{ marginBottom: 12 }}>
        <b>🧪 Demo: Dynamic Rules with Pre-checks (A1b)</b>
        <div className="dim" style={{ marginTop: 4 }}>
          Mandatory rules always execute. Dynamic rules “remember” the usual context
          and compare it with sensor readings 5 minutes before execution. If behavior
          changes, the system asks before acting. The answer applies at T, not on click.
          The entire demo uses 0 LLM calls.
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <span className="dim">Status:</span>
          <span className="badge">presence: {sensors?.presence ?? '—'}</span>
          <span className="badge">Living room light: {sensors?.light ?? '—'}</span>
          <span className="badge">Virtual time: {sim ? String(sim.now).slice(11, 16) : '…'}</span>
          <span className="badge">LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}</span>
        </div>
      </div>

      <div className="grid2">
        {/* ---------- Сценарій 1 ---------- */}
        <div className="card">
          <b>Scenario 1: “Someone left early — should the lights turn on?”</b>
          <div className="row" style={{ marginTop: 8, marginBottom: 8 }}>
            <span className="dim">Rule triggers at</span>
            <input type="time" value={hhmm} onChange={(e) => setHhmm(e.target.value)} />
            <button className="btn" disabled={busy} onClick={prepare}>▶ Prepare</button>
          </div>

          {plan && (
            <div className="row chips" style={{ marginBottom: 10 }}>
              <span className="chip">🚪 {hm(plan.leave)} — Leave (presence → away)</span>
              <span className="chip">🔍 {hm(plan.precheck)} — Pre-check prompt</span>
              <span className="chip">⏰ {hm(plan.fire)} — Engine decision</span>
            </div>
          )}

          <div className="steps">
            <StepRow k="create" label="1. Create a dynamic rule (presence=home guard)" />
            <StepRow k="scenario" label="2. leave_early: leave at T−10" />
            <StepRow k="skip" label="3. Advance to T−6 (fast mode = no prompts)" />
            <StepRow k="roll" label="4. Run naturally to T−5 → pre-check" />
            <StepRow k="answer" label="5. Your answer (user decides)" />
            <StepRow k="fire" label="6. At T: engine applies the answer or default" />
          </div>

          {prompt && steps.answer.status !== 'done' && (
            <div className="prompt" style={{ marginTop: 10 }}>
              <b>🤖 Pre-check:</b> {englishPrompt(prompt.question)}
              <div className="row" style={{ marginTop: 8 }}>
                {(prompt.options ?? []).map((o: any) => (
                  <button key={o.value} className="btn ghost" disabled={busy}
                          onClick={() => answer(o.value)}>{englishText(o.label)}</button>
                ))}
                <button className="btn ghost" disabled={busy} onClick={noAnswer}>
                  No answer (default: execute)
                </button>
              </div>
              <div className="dim" style={{ marginTop: 6 }}>
                Your answer will be SAVED and applied at {String(prompt.fire_at ?? '').slice(11, 16)}.
              </div>
            </div>
          )}

          {plan && steps.roll.status === 'done' && steps.answer.status === 'done' && (
            <button className="btn" style={{ marginTop: 10 }} disabled={busy} onClick={waitFire}>
              ⏩ Wait until {hm(plan.fire)} to see the decision
            </button>
          )}

          {execs.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <b className="dim">Execution log for “{plan?.ruleId}”:</b>
              {execs.map((e: any, i: number) => (
                <div className="logline" key={i}>
                  <span className={`st-${e.status}`}>{e.status}</span>{' '}
                  <span className="dim">{String(e.ts).slice(11, 16)}</span>{' '}
                  {englishError(JSON.stringify(e.detail).slice(0, 110), 'Execution details available.')}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ---------- Сценарій 2 + лог ---------- */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card">
            <b>Scenario 2: “Memory” — automatic guard learning</b>
            <div className="steps" style={{ marginTop: 8 }}>
              <div className="step">
                <Dot s={steps.l_create.status} />
                <button className="btn ghost" disabled={busy} onClick={() => runL('l_create', lCreate)}>
                  1. Create a dynamic rule WITHOUT a guard
                </button>
              </div>
              <div className="step">
                <Dot s={steps.l_hist.status} />
                <button className="btn ghost" disabled={busy} onClick={() => runL('l_hist', lHist)}>
                  2. Generate 3 days of history
                </button>
                {steps.l_hist.note && <span className="step-note">{steps.l_hist.note}</span>}
              </div>
              <div className="step">
                <Dot s={steps.l_learn.status} />
                <button className="btn ghost" disabled={busy} onClick={() => runL('l_learn', lLearn)}>
                  3. POST /rules/{learnRule?.id ?? '…'}/learn-guard
                </button>
                {steps.l_learn.note && <span className="step-note">{steps.l_learn.note}</span>}
              </div>
            </div>
            {learnRule && (
              <>
                <div className="dim" style={{ marginTop: 8 }}>Current context_guard:</div>
                <pre className="guard">{JSON.stringify(learnRule.context_guard, null, 2)}</pre>
              </>
            )}
          </div>

          <div className="card">
            <b>Event log (live WS)</b>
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
    </div>
  )
}

function initSteps(): Record<string, Step> {
  const mk = (): Step => ({ status: 'idle', note: '' })
  return { create: mk(), scenario: mk(), skip: mk(), roll: mk(), answer: mk(), fire: mk(),
           l_create: mk(), l_hist: mk(), l_learn: mk() }
}
