import { useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { api } from '../api/client'
import { useHomeWs } from '../api/ws'

/* =====================================================================
   Тестова сторінка пре-чеку динамічних правил (A1b, docs/FEATURES.md).

   Сценарій 1 «Прец-чек T−5»: сторінка сама керує демо проти живого бекенда:
   створює dynamic-правило (світло о HH:MM, guard presence=home) -> задіє
   сценарій leave_early -> домотує час до T−6 (fast, без промптів) -> дає
   годиннику йти природно (60x) -> о T−5 прилітає quick_prompt -> людина
   відповідає (або ні) -> о T рушій застосовує рішення/замовчування.
   Усюди видно: подієвий лог WS, лог виконань правила, стан сенсорів,
   лічильник LLM (має лишатися 0).

   Сценарій 2 «Пам'ять»: dynamic-правило без guard -> learning-режим ->
   3 доби історії -> learn-guard -> вивчений presence=home.
   ===================================================================== */

/* ---------- утиліти часу (наївний Date, лише арифметика хвилин) ---------- */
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
  if (typeof d === 'string') return d
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return e?.message ?? 'невідома помилка'
}

type StepStatus = 'idle' | 'run' | 'done' | 'err'
type Step = { status: StepStatus; note: string }

type Plan = {
  fire: Date; leave: Date; precheck: Date
  ruleId: string; hhmm: string
}

export default function PrecheckTest() {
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
      logFeed(`📨 quick_prompt: «${m.data.question}» fire_at=${m.data.fire_at}`)
      // картка показує лише промпт НАШОГО тест-правила (інші правила теж пре-чекаються)
      if (m.data.rule_id && m.data.rule_id === planRef.current?.ruleId) {
        promptRef.current = m.data
        setPrompt(m.data)
      }
    }
    if (m.type === 'precheck_resolved') {
      logFeed(`✅ precheck_resolved: ${m.data.decision} (від ${m.data.decided_by})`)
      refExecs()
      setPrompt(null)
    }
    if (m.type === 'rule_fired') {
      logFeed(`⚡ rule_fired: ${m.data.name} [${m.data.type}/${m.data.origin}]`)
      refExecs()
    }
    if (m.type === 'arbitration')
      logFeed(`⚖ arbitration: ${m.data.decision} — ${m.data.reason}`)
    if (m.type === 'history_ready')
      logFeed(`📚 history_ready: до ${m.data.until}`)
    if (m.type === 'device_state' &&
        (m.data.id === 'presence_hall' || m.data.id === 'light_living')) {
      const st = m.data.state as any
      logFeed(`🔄 ${m.data.id}: ${JSON.stringify(st?.presence ?? st?.power)}`)
      refSensors()
    }
  })

  const setS = (k: string, patch: Partial<Step>) =>
    setSteps((p) => ({ ...p, [k]: { ...p[k], ...patch } }))

  const run = async (key: string, fn: () => Promise<string>) => {
    setS(key, { status: 'run', note: 'виконується…' })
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
      name: `Тест пре-чеку: світло о ${hm(fire)}`,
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
    return `правило «${res.id}» створено; спрацює ${dateStr(fire)} ${hm(fire)}`
  }

  // 2. мешканець нестандартно виходить о T−10
  const sScenario = async () => {
    const p = planRef.current
    if (!p) throw new Error('спершу крок 1')
    const res = await api.post('/sim/scenario/leave_early',
                               { date: dateStr(p.fire), at: hm(p.leave) })
    return `о ${res.at} presence → away (дата ${res.date})`
  }

  // 3. fast-промотування до T−6 (у fast пре-чеки не створюються — це теж тест)
  const sSkip = async () => {
    const p = planRef.current
    if (!p) throw new Error('спершу крок 1')
    const target = addMin(p.fire, -6)
    const minutes = Math.max(1, Math.round((target.getTime() - (await getNow()).getTime()) / 60000))
    await api.post('/sim/skip', { minutes })
    const ok = await waitUntil(async () => (await getNow()).getTime() >= target.getTime(), 180000)
    if (!ok) throw new Error('skip не завершився вчасно')
    return `домотано до ${hm(target)} (T−6), fast: 0 промптів ✓`
  }

  // 4. природний хід до T−5: пре-чек звіряє guard → запитання.
  // Далі час сповільнюється до 6x («режим роздумів»): у людини ~50 реальних
  // секунд на відповідь, замість ~4 с при 60x.
  const sRoll = async () => {
    const p = planRef.current
    if (!p) throw new Error('спершу крок 1')
    await api.post('/sim/speed', { speed: 60 })
    setPrompt(null)
    const got = await waitUntil(async () => {
      const list = await api.get('/chat/prompts')
      return Array.isArray(list) && list.length > 0
    }, 30000, 500)
    if (!got) throw new Error('промпт не з’явився: перевірте, що правило dynamic з guard')
    // наш промпт уже міг прилетіти по WS (з rule_id); фолбек — список промптів
    if (!promptRef.current) {
      const list = await api.get('/chat/prompts')
      setPrompt(list[0])
    }
    await api.post('/sim/speed', { speed: 6 })
    return `о ${hm(p.precheck)} пре-чек побачив відхилення — час сповільнено до 6x`
  }

  /* ---------- відповідь на пре-чек ---------- */
  const answer = async (value: string) => {
    if (!prompt) return
    setS('answer', { status: 'run', note: 'відправляється…' })
    try {
      const res: any = await api.post(`/chat/prompts/${prompt.id}/answer`, { answer: value })
      setAnswered(value)
      setPrompt(null)
      setS('answer', { status: 'done', note: `«${value}» прийнято; застосується о ${String(res.applied_at).slice(11, 16)} (не одразу!)` })
    } catch (e: any) {
      setS('answer', { status: 'err', note: errText(e) })
    }
  }

  const noAnswer = () => {
    setAnswered('(без відповіді)')
    setS('answer', { status: 'done', note: 'не відповідаємо — о T спрацює замовчування execute' })
  }

  /* ---------- дочекатись T і побачити вердикт ---------- */
  const sFire = async () => {
    const p = planRef.current
    if (!p) throw new Error('спершу крок 1')
    await api.post('/sim/speed', { speed: 60 })   // назад у «нормальний» час
    const ok = await waitUntil(async () => (await getNow()).getTime() >= p.fire.getTime(), 60000)
    if (!ok) throw new Error('час не дійшов до T')
    await new Promise((r) => setTimeout(r, 1500)) // хвилинний крок рушія
    const rows = await api.get(`/rules/${p.ruleId}/executions?limit=10`)
    setExecs(rows)
    refSensors()
    const last = rows[0]
    return last
      ? `о ${hm(p.fire)}: status=${last.status} · ${JSON.stringify(last.detail).slice(0, 90)}…`
      : 'лог поки порожній — оновіть'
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
      name: 'Тест пам’яті (без guard)', type: 'dynamic',
      trigger: { kind: 'time', cron: '0 21 * * *' },
      actions: [{ device: 'light_living', action: 'turn_on', params: {} }],
      // context_guard НЕ задаємо — сервер має навчити сам
    })
    const rules = await api.get('/rules')
    setLearnRule(rules.find((x: any) => x.id === res.id) ?? null)
    return `правило «${res.id}»; див. guard нижче (має бути source=learning)`
  }

  const lHist = async () => {
    const t0 = await getNow()
    await api.post('/sim/generate_history', { days: 3 })
    const ok = await waitUntil(async () =>
      (await getNow()).getTime() >= addMin(t0, 3 * 1440 - 2).getTime(), 300000, 1000)
    if (!ok) throw new Error('генерація не завершилась')
    return '3 доби присутності згенеровано (Time Machine просунула час)'
  }

  const lLearn = async () => {
    if (!learnRule) throw new Error('спершу створіть правило')
    const res = await api.post(`/rules/${learnRule.id}/learn-guard`)
    setLearnRule((r: any) => ({ ...r, context_guard: res.context_guard }))
    const g = res.context_guard
    if (g.source !== 'learned')
      throw new Error(`даних досі мало: source=${g.source}, семплів ${g.samples}`)
    return `вивчено автоматично: presence=${g.expect[0]?.value} (${g.samples} семплів)`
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
        <b>🧪 Тест: динамічні правила з пре-чеком (A1b)</b>
        <div className="dim" style={{ marginTop: 4 }}>
          Mandatory виконується завжди. Dynamic «пам'ятає» типовий контекст і за 5 хв до
          спрацювання звіряє його з сенсорами: поведінка змінилась → запитує людину ДО дії.
          Відповідь застосовується о T, не при кліку. Весь сценарій = 0 LLM-викликів.
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <span className="dim">Стан:</span>
          <span className="badge">presence: {sensors?.presence ?? '—'}</span>
          <span className="badge">світло (вітальня): {sensors?.light ?? '—'}</span>
          <span className="badge">вірт. час: {sim ? String(sim.now).slice(11, 16) : '…'}</span>
          <span className="badge">LLM: {sim?.ai ? `${sim.ai.calls} викликів` : '—'}</span>
        </div>
      </div>

      <div className="grid2">
        {/* ---------- Сценарій 1 ---------- */}
        <div className="card">
          <b>Сценарій 1: «вийшов раніше — чи вмикати світло?»</b>
          <div className="row" style={{ marginTop: 8, marginBottom: 8 }}>
            <span className="dim">правило спрацює о</span>
            <input type="time" value={hhmm} onChange={(e) => setHhmm(e.target.value)} />
            <button className="btn" disabled={busy} onClick={prepare}>▶ Підготувати</button>
          </div>

          {plan && (
            <div className="row chips" style={{ marginBottom: 10 }}>
              <span className="chip">🚪 {hm(plan.leave)} — вихід (presence→away)</span>
              <span className="chip">🔍 {hm(plan.precheck)} — пре-чек, запитання</span>
              <span className="chip">⏰ {hm(plan.fire)} — рішення рушію</span>
            </div>
          )}

          <div className="steps">
            <StepRow k="create" label="1. Створити dynamic-правило (guard presence=home)" />
            <StepRow k="scenario" label="2. leave_early: вийти о T−10" />
            <StepRow k="skip" label="3. Домотати до T−6 (fast = без промптів)" />
            <StepRow k="roll" label="4. Природний хід до T−5 → пре-чек" />
            <StepRow k="answer" label="5. Ваша відповідь (людина вирішує)" />
            <StepRow k="fire" label="6. О T: рушій застосовує відповідь/замовчування" />
          </div>

          {prompt && steps.answer.status !== 'done' && (
            <div className="prompt" style={{ marginTop: 10 }}>
              <b>🤖 Прец-чек:</b> {String(prompt.question)}
              <div className="row" style={{ marginTop: 8 }}>
                {(prompt.options ?? []).map((o: any) => (
                  <button key={o.value} className="btn ghost" disabled={busy}
                          onClick={() => answer(o.value)}>{o.label}</button>
                ))}
                <button className="btn ghost" disabled={busy} onClick={noAnswer}>
                  Не відповідати (замовчування: execute)
                </button>
              </div>
              <div className="dim" style={{ marginTop: 6 }}>
                Відповідь ЗБЕРЕЖЕТЬСЯ і застосується о {String(prompt.fire_at ?? '').slice(11, 16)}.
              </div>
            </div>
          )}

          {plan && steps.roll.status === 'done' && steps.answer.status === 'done' && (
            <button className="btn" style={{ marginTop: 10 }} disabled={busy} onClick={waitFire}>
              ⏩ Дочекатись {hm(plan.fire)} і побачити вердикт
            </button>
          )}

          {execs.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <b className="dim">Лог виконань «{plan?.ruleId}»:</b>
              {execs.map((e: any, i: number) => (
                <div className="logline" key={i}>
                  <span className={`st-${e.status}`}>{e.status}</span>{' '}
                  <span className="dim">{String(e.ts).slice(11, 16)}</span>{' '}
                  {JSON.stringify(e.detail).slice(0, 110)}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ---------- Сценарій 2 + лог ---------- */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="card">
            <b>Сценарій 2: «пам'ять» — автонавчання guard</b>
            <div className="steps" style={{ marginTop: 8 }}>
              <div className="step">
                <Dot s={steps.l_create.status} />
                <button className="btn ghost" disabled={busy} onClick={() => runL('l_create', lCreate)}>
                  1. Створити dynamic-правило БЕЗ guard
                </button>
              </div>
              <div className="step">
                <Dot s={steps.l_hist.status} />
                <button className="btn ghost" disabled={busy} onClick={() => runL('l_hist', lHist)}>
                  2. Згенерувати 3 доби історії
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
                <div className="dim" style={{ marginTop: 8 }}>context_guard зараз:</div>
                <pre className="guard">{JSON.stringify(learnRule.context_guard, null, 2)}</pre>
              </>
            )}
          </div>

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
    </div>
  )
}

function initSteps(): Record<string, Step> {
  const mk = (): Step => ({ status: 'idle', note: '' })
  return { create: mk(), scenario: mk(), skip: mk(), roll: mk(), answer: mk(), fire: mk(),
           l_create: mk(), l_hist: mk(), l_learn: mk() }
}
