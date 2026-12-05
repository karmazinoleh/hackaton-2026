import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, MeDto } from '../api/client'
import { Pix } from '../pix'
import { englishError, englishOptimizerText, englishText } from '../i18n'

// ── ЕКОНОМІКА / ЗВІТИ (E1/E4) ─────────────────────────────────────
// Ізольований фінансовий модуль: без права module:finance — чесний
// екран відмови (це фіча демо RBAC, не помилка). Все детерміноване:
// savings_log · тижневий звіт факт-vs-база · бенчмарк планів постачання.

export default function Reports() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })

  const savings = useQuery<any>({ queryKey: ['savings'], queryFn: () => api.get('/savings'),
    retry: false })
  const weekly = useQuery<any>({ queryKey: ['weekly'], queryFn: () => api.get('/reports/weekly'),
    retry: false })
  const bench = useQuery<any>({ queryKey: ['benchmark'], queryFn: () => api.get('/economy/benchmark'),
    retry: false })

  const denied = savings.error || weekly.error || bench.error

  if (denied) return (
    <div>
      <div className="sec-title">══════ <b>ECONOMY</b> ══════</div>
      <div className="deny-screen">
        <Pix name="warning" state="red" size={22} />
        <div>
          <b>ACCESS_DENIED: module:finance</b>
          <div className="dim" style={{ color: 'var(--dim)' }}>
            {me ? `${englishText(me.display_name)} cannot access financial data — this is an RBAC demo,
              not an error. Ask the Owner (Oleg) for access or switch to their account.` : '—'}
          </div>
        </div>
      </div>
    </div>
  )

  const w = weekly.data
  const b = bench.data
  const s = savings.data

  return (
    <div>
      <div className="sec-title">══════ <b>HOME ECONOMY</b> ══════</div>

      {/* заощаджене оптимізатором (live: WS savings тости теж прилітають) */}
      <div className="rp-block">
        <h3>OPTIMIZER SAVINGS</h3>
        <div className="rp-row">
          <span className="big-money">−{s?.total_pln ?? 0} PLN</span>
          <span className="dim">Accumulated by saving rules (off-peak boiler, battery
            arbitrage, and scheduled washer)</span>
        </div>
        {(s?.events ?? []).slice(0, 8).map((e: any, i: number) => (
          <div key={i} className="rp-row">
            <span className="dim">{String(e.ts).slice(5, 16)}</span>
            <span>{englishText(e.what)}</span>
            <span className="grow dim">{englishError(englishOptimizerText(e.explanation), 'Savings recorded by the optimizer.')}</span>
            <span style={{ color: 'var(--green)' }}>−{e.saved_pln} PLN</span>
          </div>
        ))}
        {(s?.events ?? []).length === 0 && <div className="dim">No events yet — generate
          history on the Time page or wait for virtual nighttime.</div>}
      </div>

      {/* тижневий звіт: факт vs база «без системи» */}
      <div className="rp-block">
        <h3>WEEKLY REPORT · {w?.period?.from} → {w?.period?.to}</h3>
        <div className="rp-row">
          <span>Actual: <b>{w?.actual?.kwh ?? '—'} kWh</b></span>
          <span>= <b>{w?.actual?.cost_pln ?? '—'} PLN</b></span>
          <span className="dim">Baseline without optimization: {w?.baseline_cost_pln ?? '—'} PLN</span>
          <span style={{ color: 'var(--green)' }}>→ system saved {w?.saved_pln ?? 0} PLN
            ({w?.saved_kwh ?? 0} kWh)</span>
        </div>
        <div className="rp-row">
          <span className="dim">Week over week:</span>
          <PxBar v={w?.week_over_week?.kwh_prev} v2={w?.week_over_week?.kwh_now} />
          <span className="dim">
            {w?.week_over_week?.kwh_prev ?? 0} → {w?.week_over_week?.kwh_now ?? 0} kWh
          </span>
        </div>
        {(w?.behavior ?? []).length > 0 && (<>
          <div className="sub-h" style={{ margin: '12px 0 4px' }}>DEVICE USAGE</div>
          <table className="rp-table">
            <thead><tr><th>Device</th><th>This week</th><th>Last week</th><th>Δ</th></tr></thead>
            <tbody>
              {w.behavior.map((r: any) => (
                <tr key={r.device}>
                  <td>{englishText(r.device)}</td>
                  <td>{r.this_week_kwh} kWh</td>
                  <td>{r.prev_week_kwh || '—'}</td>
                  <td style={{ color: r.delta_pct > 0 ? 'var(--red)' : 'var(--green)' }}>
                    {r.delta_pct > 0 ? '▲' : '▼'} {Math.abs(r.delta_pct)}%
                  </td>
                </tr>))}
            </tbody>
          </table>
        </>)}
        {(w?.forgotten_devices ?? []).length > 0 && (<>
          <div className="sub-h" style={{ margin: '12px 0 4px' }}>FORGOTTEN DEVICES</div>
          {(w.forgotten_devices ?? []).map((f: any, i: number) => (
            <div key={i} className="rp-row">
              <span className="dim">{f.date}</span>
              <span>{f.device_id ?? f.device ?? '?'}</span>
              <span className="grow dim">{englishError(f.note ?? f.reason, 'Device left on.')}</span>
            </div>))}
        </>)}
      </div>

      {/* бенчмарк тарифних планів: перерахунок факту за кожен план */}
      <div className="rp-block">
        <h3>ENERGY PLAN BENCHMARK · {b?.kwh_total ?? '—'} kWh over {b?.period?.days} days</h3>
        {b?.sanity && (
          <div className="rp-row dim" style={{ fontSize: 12 }}>
            Sanity check: meter cost {b.sanity.actual_cost_pln} PLN ≈ current plan
            {b.sanity.current_plan_energy_cost_pln} PLN (Δ {b.sanity.diff_pln})
          </div>
        )}
        <table className="rp-table">
          <thead><tr>
            <th>Plan</th><th>Provider</th><th>Energy</th><th>Monthly fee</th>
            <th>Total</th><th>Δ vs current</th><th>Monthly estimate</th><th></th>
          </tr></thead>
          <tbody>
            {(b?.ranking ?? []).map((e: any) => (
              <tr key={e.plan_id} className={e.is_current ? 'cur' : ''}>
                <td>{englishText(e.name)}{e.is_current && ' ●'}</td>
                <td>{e.provider}</td>
                <td>{e.energy_cost_pln} PLN</td>
                <td>{e.fee_pln} PLN</td>
                <td><b>{e.cost_pln} PLN</b></td>
                <td style={{ color: e.delta_vs_current_pln < 0 ? 'var(--green)'
                  : e.delta_vs_current_pln > 0 ? 'var(--red)' : 'var(--dim)' }}>
                  {e.delta_vs_current_pln > 0 ? '+' : ''}{e.delta_vs_current_pln} PLN
                </td>
                <td className="dim">{e.projected_monthly_pln} PLN</td>
                <td>{!e.is_current && <SwitchBtn planId={e.plan_id} name={e.name} />}</td>
              </tr>))}
          </tbody>
        </table>
        <div className="rp-row" style={{ marginTop: 10 }}>
          <span className="dim">Switching plans immediately recalculates optimizer
            windows (boiler/battery/washer) — POST /economy/switch</span>
          <span className="spacer" />
          <Link to="/playground" className="btn ghost" style={{ fontSize: 13 }}>
            <Pix name="energy" state="text" size={14} /> Planner sandbox →
          </Link>
        </div>
      </div>
    </div>
  )
}

function SwitchBtn({ planId, name }: { planId: number; name: string }) {
  const [busy, setBusy] = useState(false)
  return (
    <button disabled={busy} onClick={async () => {
      setBusy(true)
      try { await api.post('/economy/switch', { plan_id: planId }) } finally { setBusy(false) }
    }}>Switch to {name.split(' ')[0]}</button>
  )
}

// піксель-бар порівняння: попередній тиждень сірим, поточний зеленим/червоним
function PxBar({ v, v2 }: { v?: number; v2?: number }) {
  const max = Math.max(v ?? 0, v2 ?? 0, 0.001)
  const cells = (x?: number) => Math.round(((x ?? 0) / max) * 14)
  return (
    <span className="pxbar" title={`${v ?? 0} → ${v2 ?? 0} kWh`}>
      {Array.from({ length: cells(v) }, (_, i) => <i key={'a' + i} />)}
      <i style={{ border: 'none', width: 6 }} />
      {Array.from({ length: cells(v2) }, (_, i) =>
        <i key={'b' + i} className={((v2 ?? 0) <= (v ?? 0)) ? 'f' : 'f neg'} />)}
    </span>
  )
}
