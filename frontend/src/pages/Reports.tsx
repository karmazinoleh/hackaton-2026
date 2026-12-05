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
        {(w?.days ?? []).length > 0 && (
          <DayBars days={w.days} />
        )}
        {(w?.behavior ?? []).length > 0 && (<>
          <div className="sub-h" style={{ margin: '12px 0 4px' }}>DEVICE USAGE</div>
          <DevBars rows={w.behavior} />
          <div className="tbl"><table className="rp-table">
            <thead><tr><th>Device</th><th>This week</th><th>Last week</th><th>Δ</th></tr></thead>
            <tbody>
              {w.behavior.map((r: any) => (
                <tr key={r.device}>
                  <td>{englishText(r.device)}</td>
                  <td>{r.this_week_kwh} kWh</td>
                  <td>{r.prev_week_kwh || '—'}</td>
                  <td style={r.delta_pct == null ? undefined : {
                    color: r.delta_pct > 0 ? 'var(--red)' : 'var(--green)' }}>
                    {r.delta_pct == null ? '—'
                      : `${r.delta_pct > 0 ? '▲' : '▼'} ${Math.abs(r.delta_pct)}%`}
                  </td>
                </tr>))}
            </tbody>
          </table></div>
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
        {(b?.ranking ?? []).length > 0 && <BenchBars rows={b.ranking} />}
        <div className="tbl"><table className="rp-table">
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
        </table></div>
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

// ── SVG-графіки (стиль playground: pg-curve, CSS-змінні, viewBox) ─────

type DayDto = { date: string; kwh: number; cost_pln: number; saved_pln: number }

/** 7 денних барів: сірий верх = baseline «без системи» (факт + заощадження
 * оптимізатора), акцентний низ = факт. Довжина бари — вартість, PLN. */
function DayBars({ days }: { days: DayDto[] }) {
  const W = 960, H = 130, AXIS = 96
  const max = Math.max(...days.map((d) => d.cost_pln + d.saved_pln), 0.01)
  const bw = 64, gap = (W - days.length * bw) / (days.length + 1)
  const x = (i: number) => gap + i * (bw + gap)
  const h = (v: number) => (v / max) * 72
  return (
    <div style={{ marginTop: 10 }}>
      <div className="rp-row dim" style={{ fontSize: 11 }}>
        <span><span style={{ color: 'var(--accent)' }}>■</span> actual cost</span>
        <span><span style={{ color: 'var(--green)' }}>■</span> saved by optimizer
          (bar = baseline without the system)</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve">
        {days.map((d, i) => {
          const hAct = h(d.cost_pln), hSav = h(d.saved_pln)
          const noData = d.kwh === 0 && d.cost_pln === 0 && d.saved_pln === 0
          return (
            <g key={d.date}>
              <rect x={x(i)} y={AXIS - hAct - hSav} width={bw} height={hSav}
                    fill="var(--green)" opacity={0.85} />
              <rect x={x(i)} y={AXIS - hAct} width={bw} height={hAct}
                    fill="var(--accent)" opacity={0.8} />
              <line x1={x(i)} x2={x(i) + bw} y1={AXIS} y2={AXIS}
                    stroke="var(--line)" strokeWidth={1} />
              {noData
                ? <text x={x(i) + bw / 2} y={AXIS - 4} fontSize={10} textAnchor="middle"
                        fill="var(--dim)">—</text>
                : <text x={x(i) + bw / 2} y={AXIS - hAct - hSav - 4} fontSize={10}
                        textAnchor="middle" fill="var(--text)">{d.cost_pln.toFixed(0)} PLN</text>}
              <text x={x(i) + bw / 2} y={AXIS + 14} fontSize={10} textAnchor="middle"
                    fill="var(--dim)">{d.date.slice(5)} · {d.kwh.toFixed(1)} kWh</text>
            </g>
          )
        })}
      </svg>
    </div>
  )
}

type BehDto = { device: string; this_week_kwh: number; prev_week_kwh: number; delta_pct: number | null }

/** Горизонтальні бари «цього тижня vs минулого» по девайсах.
 * Немає даних минулого тижня → без дельти (bar нейтральний). */
function DevBars({ rows }: { rows: BehDto[] }) {
  const W = 960, ROW = 34, LABEL = 190, PAD = 8
  const H = rows.length * ROW + PAD
  const max = Math.max(...rows.map((r) => Math.max(r.this_week_kwh, r.prev_week_kwh)), 0.01)
  const w = (v: number) => (v / max) * (W - LABEL - 110)
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve" style={{ marginTop: 4 }}>
      {rows.map((r, i) => {
        const y = i * ROW + 4
        const hasPrev = r.prev_week_kwh > 0
        const grows = r.this_week_kwh <= r.prev_week_kwh
        const barColor = hasPrev ? (grows ? 'var(--green)' : 'var(--red)') : 'var(--accent)'
        return (
          <g key={r.device}>
            <text x={0} y={y + 9} fontSize={11} fill="var(--text)">{englishText(r.device)}</text>
            {hasPrev && (
              <g>
                <rect x={LABEL} y={y} width={Math.max(w(r.prev_week_kwh), 1)} height={7}
                      fill="var(--bg-2)" stroke="var(--line)" strokeWidth={1} />
                <text x={LABEL + w(r.prev_week_kwh) + 6} y={y + 7} fontSize={9}
                      fill="var(--dim)">{r.prev_week_kwh.toFixed(1)}</text>
              </g>
            )}
            <rect x={LABEL} y={y + 10} width={Math.max(w(r.this_week_kwh), 1)} height={7}
                  fill={barColor} opacity={0.9} />
            <text x={LABEL + w(r.this_week_kwh) + 6} y={y + 17} fontSize={9} fill="var(--dim)">
              {r.this_week_kwh.toFixed(1)} kWh
            </text>
            {r.delta_pct != null && (
              <text x={W - 40} y={y + 14} fontSize={11} textAnchor="end"
                    fill={grows ? 'var(--green)' : 'var(--red)'}>
                {grows ? '▼' : '▲'} {Math.abs(r.delta_pct)}%
              </text>
            )}
          </g>
        )
      })}
    </svg>
  )
}

type RankDto = { plan_id: number; name: string; cost_pln: number; is_current: boolean }

/** Бенчмарк планів: горизонтальні бари загальної вартості, поточний план зелений. */
function BenchBars({ rows }: { rows: RankDto[] }) {
  const W = 960, ROW = 26, LABEL = 170
  const H = rows.length * ROW + 6
  const max = Math.max(...rows.map((r) => r.cost_pln), 0.01)
  const w = (v: number) => Math.max((v / max) * (W - LABEL - 90), 1)
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve">
      {rows.map((r, i) => {
        const y = i * ROW + 4
        return (
          <g key={r.plan_id}>
            <text x={0} y={y + 8} fontSize={11} fill={r.is_current ? 'var(--green)' : 'var(--text)'}>
              {englishText(r.name)}{r.is_current ? ' ●' : ''}
            </text>
            <rect x={LABEL} y={y} width={w(r.cost_pln)} height={12}
                  fill={r.is_current ? 'var(--green)' : 'var(--bg-2)'}
                  opacity={r.is_current ? 0.85 : 1}
                  stroke="var(--line)" strokeWidth={1} />
            <text x={LABEL + w(r.cost_pln) + 6} y={y + 10} fontSize={10}
                  fill={r.is_current ? 'var(--green)' : 'var(--dim)'}>{r.cost_pln} PLN</text>
          </g>
        )
      })}
    </svg>
  )
}
