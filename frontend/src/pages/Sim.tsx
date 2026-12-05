import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, MeDto } from '../api/client'
import { useSim } from '../api/live'
import { useHomeWs } from '../api/ws'

// ── TIME MACHINE (FE0: переїхала з Dashboard у окрему сторінку) ──
// Speed/skip/generate_history + демо-сценарії арбітра (stay_home,
// leave_early). R13 (#28): генерація історії — миттєвий офлайн-прогін
// 3/7/30 днів (без очікування реального часу), прогрес — WS history_progress.

export default function Sim() {
  const { data: me } = useQuery<MeDto>({
    queryKey: ['me'], queryFn: () => api.get('/auth/me'),
  })
  const { data: sim, refetch } = useSim()
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [days, setDays] = useState(7)
  const [genDays, setGenDays] = useState<number | null>(null)
  const [genPct, setGenPct] = useState<number | null>(null)

  useHomeWs((m) => {
    if (m.type === 'history_progress')
      setGenPct(typeof m.data.pct === 'number' ? m.data.pct : null)
    if (m.type === 'history_ready') { setGenDays(null); setGenPct(null); refetch() }
  })

  // issue #50: симуляція — фіча демо, без права module:sim сторінка недоступна
  // (бекенд і так відповідає 403 на кожну мутацію часу).
  if (me && !me.permissions.sim) {
    return (
      <div>
        <div className="sec-title">══════ <b>TIME MACHINE</b> ══════</div>
        <div className="card dim">
          Time Machine is a demo/simulation feature and is not available for
          your profile. Ask the home Owner to grant the “Simulation &amp; demo
          controls” module on the Access page.
        </div>
      </div>
    )
  }

  const post = async (path: string, body: unknown = {}) => {
    setBusy(true)
    setNote(null)
    try {
      const res: any = await api.post(path, body)
      if (res?.note) setNote(res.note)
    } catch (e: any) {
      setNote(`Error: ${e?.data?.errors?.join('; ') ?? e?.message ?? 'failed'}`)
    } finally { setBusy(false); refetch() }
  }

  const generating = genDays !== null || !!sim?.generating
  const pct = genPct != null ? Math.round(genPct * 100) : null

  const generate = async (d: number) => {
    setGenDays(d); setGenPct(0)
    try { await api.post('/sim/generate_history', { days: d }) }
    catch { setGenDays(null) }
    finally { refetch() }
  }

  // ДЕМО-важливо: кнопки сценаріїв йдуть самодостатнім шляхом (без date) —
  // бекенд сам обирає найближчий будній ранок і промотує туди. Раніше тут
  // надсилали today з Date.now() (РЕАЛЬНА дата замість віртуальної) —
  // сценарій «в минуле» мовчки нічого не робив.

  return (
    <div>
      <div className="sec-title">══════ <b>TIME MACHINE</b> ══════</div>

      <div className="sim-block">
        <h3>Virtual time</h3>
        <div className="sim-controls">
          <span className="clock" style={{ fontSize: 20 }}>
            {sim ? String(sim.now) : '…'}
          </span>
          <span className="badge">×{sim?.speed ?? '—'}</span>
          <span className="badge">LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}</span>
        </div>
      </div>

      <div className="sim-block">
        <h3>Speed</h3>
        <div className="sim-controls">
          {[1, 6, 60, 300, 600].map((v) => (
            <button key={v} className={sim?.speed === v ? 'act-btn is-active' : 'act-btn'}
              disabled={busy} onClick={() => post('/sim/speed', { speed: v })}>
              ×{v}
            </button>
          ))}
        </div>
      </div>

      <div className="sim-block">
        <h3>Time skip</h3>
        <div className="sim-controls">
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 5 })}>+5 min</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 60 })}>+1 hour</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 360 })}>+6 hours</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 1440 })}>+1 day</button>
        </div>
      </div>

      <div className="sim-block">
        <h3>Generate history</h3>
        <div className="sim-controls">
          {[3, 7, 30].map((d) => (
            <button key={d} disabled={generating}
              className={days === d ? 'act-btn is-active' : 'act-btn'}
              onClick={() => setDays(d)}>
              {d} days
            </button>
          ))}
          <button className="btn" disabled={generating || busy}
            onClick={() => generate(days)}>
            {generating
              ? `Generating ${genDays ?? ''} days…${pct != null ? ` ${pct}%` : ''}`
              : `Generate ${days} days of history`}
          </button>
        </div>
        <div className="dim" style={{ marginTop: 8, fontSize: 12 }}>
          Runs minute ticks offline — the target day arrives in seconds. LLM jobs
          are skipped during the run (fast=True); physics, rules and the optimizer
          continue for every simulated minute.
        </div>
      </div>

      <div className="sim-block">
        <h3>Arbitrator demo scenarios</h3>
        <div className="sim-controls">
          <button disabled={busy}
            onClick={() => post('/sim/scenario/arbiter_demo')}>
            “Why did the AI decide that?” — full LLM demo (one click)
          </button>
          <button disabled={busy}
            onClick={() => post('/sim/scenario/stay_home')}>
            “Home today” (pre-check prompt in Chat)
          </button>
          <button disabled={busy}
            onClick={() => post('/sim/scenario/leave_early')}>
            “Leaving early” (5-minute pre-check)
          </button>
        </div>
        {note && (
          <div className="dim" style={{ marginTop: 10, fontSize: 12.5,
            border: '1px solid var(--line)', padding: '8px 10px', whiteSpace: 'pre-wrap' }}>
            {note}
          </div>
        )}
        <div className="dim" style={{ marginTop: 8, fontSize: 12 }}>
          Scenarios pick the next weekday morning automatically, fast-forward
          there and run at ×300 — the prompt appears within seconds. After the
          banner shows up, open Reports → AI DECISIONS and click the row for
          the “Why did the AI decide that?” trace.
        </div>
      </div>
    </div>
  )
}
