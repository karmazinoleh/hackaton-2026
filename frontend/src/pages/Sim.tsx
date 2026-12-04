import { useState } from 'react'
import { api } from '../api/client'
import { useSim } from '../api/live'

// ── TIME MACHINE (FE0: переїхала з Dashboard у окрему сторінку) ──
// Speed/skip/generate_history + демо-сценарії арбітра (stay_home,
// leave_early). Під час fast-промотування LLM-задачі скипаються.

export default function Sim() {
  const { data: sim, refetch } = useSim()
  const [busy, setBusy] = useState(false)

  const post = async (path: string, body: unknown = {}) => {
    setBusy(true)
    try { await api.post(path, body) } finally { setBusy(false); refetch() }
  }

  const today = new Date().toISOString().slice(0, 10)

  return (
    <div>
      <div className="sec-title">══════ <b>TIME MACHINE</b> ══════</div>

      <div className="sim-block">
        <h3>віртуальний час</h3>
        <div className="sim-controls">
          <span className="clock" style={{ fontSize: 20 }}>
            {sim ? String(sim.now) : '…'}
          </span>
          <span className="badge">×{sim?.speed ?? '—'}</span>
          <span className="badge">LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}</span>
        </div>
      </div>

      <div className="sim-block">
        <h3>швидкість</h3>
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
        <h3>промотування</h3>
        <div className="sim-controls">
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 5 })}>+5 хв</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 60 })}>+1 год</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 360 })}>+6 год</button>
          <button disabled={busy} onClick={() => post('/sim/skip', { minutes: 1440 })}>+1 доба</button>
          <button className="btn" disabled={busy}
            onClick={() => post('/sim/generate_history', { days: 3 })}>
            згенерувати 3 доби історії
          </button>
          <button className="btn" disabled={busy}
            onClick={() => post('/sim/generate_history', { days: 7 })}>
            тиждень історії
          </button>
        </div>
        <div className="dim" style={{ marginTop: 8, fontSize: 12 }}>
          під час промотування LLM-задачі скипаються (fast=True) — правила
          і фізика продовжують працювати
        </div>
      </div>

      <div className="sim-block">
        <h3>демо-сценарії арбітра</h3>
        <div className="sim-controls">
          <button disabled={busy}
            onClick={() => post('/sim/scenario/stay_home', { date: today })}>
            «сьогодні вдома» (розбіжність → питання в чаті)
          </button>
          <button disabled={busy}
            onClick={() => post('/sim/scenario/leave_early', { date: today, at: '09:15' })}>
            «рання відсутність» (пре-чек за 5 хв)
          </button>
        </div>
      </div>
    </div>
  )
}
