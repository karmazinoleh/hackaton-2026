import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, MeDto } from '../api/client'
import { useRooms } from '../api/live'
import { deviceEntries, deviceName, actionsHuman, valueLabel } from '../api/labels'
import { actionLabel } from '../api/labels'
import { describeOp, parseCron, dowLabel } from '../components/ProposalModal'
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
  // R15: журнал рішень ШІ — окремий perm module:ai (не finance): Аліса бачить блок,
  // фінансові — 403. Це прозорість «Invisible AI», а не гроші.
  const aiDec = useQuery<any>({ queryKey: ['ai-decisions'],
    queryFn: () => api.get('/reports/ai-decisions?days=7'), retry: false })

  // E4-порт: мульті-періодне overview (день/тиждень/місяць) + профіль доби.
  // habits/analytics — НЕ фінанси: 200 для всіх (детерміновано, 0 токенів).
  const [range, setRange] = useState<1 | 7 | 30>(7)
  const overview = useQuery<any>({ queryKey: ['reports-overview', range],
    queryFn: () => api.get(`/reports/overview?days=${range}`), retry: false })
  const profile = useQuery<any>({ queryKey: ['reports-profile'],
    queryFn: () => api.get('/reports/profile'), retry: false })
  const habits = useQuery<any>({ queryKey: ['habits-analytics'],
    queryFn: () => api.get('/habits/analytics'), retry: false })

  const denied = savings.error || weekly.error || bench.error

  if (denied) return (
    <div>
      <div className="sec-title">══════ <b>ECONOMY</b> ══════</div>
      {/* R15: журнал рішень ШІ доступний і без фінансів (module:ai ≠ module:finance) */}
      <AiDecisionsBlock data={aiDec.data} error={!!aiDec.error} />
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
  const o = overview.data
  const p = profile.data

  return (
    <div>
      <div className="sec-title">══════ <b>HOME ECONOMY</b> ══════</div>

      {/* R15: лічильник + журнал рішень ШІ (видимий за окремим perm module:ai) */}
      <AiDecisionsBlock data={aiDec.data} error={!!aiDec.error} />

      {/* мульті-періодне overview: День/Тиждень/Місяць + піки + зсув (AC E4) */}
      <div className="rp-block">
        <h3>OVERVIEW · LAST {o?.period?.days ?? range} DAYS</h3>
        <div className="rp-row" style={{ gap: 6 }}>
          {([1, 7, 30] as const).map((d) => (
            <button key={d} className={`btn ghost tiny ${range === d ? 'is-active' : ''}`}
                    onClick={() => setRange(d)}>
              {d === 1 ? 'DAY' : d === 7 ? 'WEEK' : 'MONTH'}
            </button>
          ))}
        </div>
        <div className="rp-row" style={{ marginTop: 10 }}>
          <span><b>{o?.actual?.kwh ?? '—'} kWh</b>
            <span className="dim"> · prev {o?.prev?.kwh ?? '—'}</span></span>
          <span><b>{o?.actual?.cost_pln ?? '—'} PLN</b></span>
          <span style={{ color: 'var(--green)' }}>system saved {o?.savings?.total_pln ?? 0} PLN
            ({o?.savings?.total_kwh ?? 0} kWh)</span>
          <span className="dim">baseline without optimization: {o?.baseline_cost_pln ?? '—'} PLN</span>
        </div>
        <div className="rp-row">
          <span className="dim">Peak consumption:</span>
          <span>{o?.peak?.this_period_h != null ? `${o.peak.this_period_h}:00` : '—'}</span>
          <span className="dim">vs prev {o?.peak?.prev_period_h != null ? `${o.peak.prev_period_h}:00` : '—'}</span>
          <span style={{ color: 'var(--accent)' }}>shift {fmtShift(o?.peak?.shift_h)}</span>
        </div>
        {(o?.per_day ?? []).length > 0 && <DayBars days={o.per_day} />}
        {(o?.forgotten_devices ?? []).length > 0 && (<>
          <div className="sub-h" style={{ margin: '12px 0 4px' }}>FORGOTTEN DEVICES</div>
          {(o.forgotten_devices ?? []).map((f: any, i: number) => (
            <div key={i} className="rp-row">
              <span className="dim">{f.date}</span>
              <span>{f.device_id ?? f.device ?? '?'}</span>
              <span className="grow dim">{englishError(f.note ?? f.reason, 'Device left on.')}</span>
            </div>))}
        </>)}
      </div>

      {/* профіль доби: 24 годинні кроки, дешевий тариф — зелений (E4) */}
      {p && (
        <div className="rp-block">
          <h3>DAILY PROFILE · {p.date}</h3>
          <ProfileBars hours={p.hours ?? []} bands={p.price_bands ?? []}
                       peakHour={p.peak_hour} />
          <div className="rp-row" style={{ marginTop: 8 }}>
            <span className="dim">Tariff bands (cheapest = green):</span>
            {(p.price_bands ?? []).map((bd: any, i: number) => {
              const cheapest = Math.min(...(p.price_bands ?? []).map((x: any) => x.price))
              return (
                <span key={i} style={{ color: bd.price === cheapest ? 'var(--green)' : undefined }}>
                  {fmtMin(bd.starts_min)}–{fmtMin(bd.ends_min)} · {bd.price} PLN
                </span>
              )
            })}
          </div>
        </div>
      )}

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
        {w?.peak && (
          <div className="rp-row">
            <span className="dim">Peak hour:</span>
            <span>{w.peak.this_week_h != null ? `${w.peak.this_week_h}:00` : '—'}</span>
            <span className="dim">last week {w.peak.prev_week_h != null ? `${w.peak.prev_week_h}:00` : '—'}</span>
            <span style={{ color: 'var(--accent)' }}>shift {fmtShift(w.peak.shift_h)}</span>
          </div>
        )}
        {(w?.days ?? []).length > 0 && (
          <DayBars days={w.days} />
        )}
        {(w?.behavior ?? []).length > 0 && (<>
          <div className="sub-h" style={{ margin: '12px 0 4px' }}>DEVICE USAGE</div>
          <DevBars rows={w.behavior} />
          <div className="tbl"><div className="tbl"><table className="rp-table">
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
          </table></div></div>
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

      {/* поведінка мешканців: детермінована аналітика звич (200 для всіх, 0 токенів) */}
      {habits.data && (
        <div className="rp-block">
          <h3>HOUSEHOLD HABITS · LAST {habits.data.window_days} DAYS
            <span className="dim"> · deterministic, no LLM</span></h3>
          {(habits.data.top_actions ?? []).length > 0 ? (
            <div className="tbl"><table className="rp-table">
              <thead><tr>
                <th>Device</th><th>Action</th><th>Count</th><th>Days</th>
                <th>Weekday</th><th>Weekend</th>
              </tr></thead>
              <tbody>
                {habits.data.top_actions.map((r: any, i: number) => (
                  <tr key={i}>
                    <td>{englishText(r.device)}</td>
                    <td>{r.action}</td>
                    <td>{r.count}</td>
                    <td className="dim">{r.days}</td>
                    <td>{r.weekday}</td>
                    <td>{r.weekend}</td>
                  </tr>))}
              </tbody>
            </table></div>
          ) : <div className="dim">No actions logged in this window.</div>}
          <div className="rp-row" style={{ marginTop: 10 }}>
            <span className="dim">Water draws:</span>
            <span>{habits.data.water_draws?.count ?? 0}
              <span className="dim"> ({habits.data.water_draws?.liters ?? 0} L)</span></span>
            <span className="dim">Presence:</span>
            {Object.entries(habits.data.presence ?? {}).map(([k, v]) => (
              <span key={k}>{k}: <b>{v as number}</b></span>))}
          </div>
          <div className="rp-row">
            <span className="dim">Habit proposals:</span>
            <span style={{ color: 'var(--accent)' }}>
              {habits.data.proposals?.pending ?? 0} pending</span>
            <span style={{ color: 'var(--green)' }}>
              {habits.data.proposals?.accepted ?? 0} accepted</span>
            <span className="dim">{habits.data.proposals?.rejected ?? 0} rejected</span>
          </div>
          {(habits.data.habit_rules ?? []).length > 0 && (<>
            <div className="sub-h" style={{ margin: '12px 0 4px' }}>RULES BORN FROM HABITS</div>
            <div className="tbl"><table className="rp-table">
              <thead><tr><th>Rule</th><th>Type</th><th>Active</th>
                <th>Executed</th><th>Skipped</th></tr></thead>
              <tbody>
                {habits.data.habit_rules.map((r: any) => (
                  <tr key={r.id}>
                    <td>{englishText(r.name)}</td>
                    <td className="dim">{r.type}</td>
                    <td>{r.is_active ? '●' : '○'}</td>
                    <td style={{ color: 'var(--green)' }}>{r.executed}</td>
                    <td className="dim">{r.skipped}</td>
                  </tr>))}
              </tbody>
            </table></div>
          </>)}
        </div>
      )}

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
        <div className="tbl"><div className="tbl"><table className="rp-table">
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
        </table></div></div>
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

// ── N2 DECISION TRACE INSPECTOR ────────────────────────────────────
// Прозорий Explainable AI: клік по arbitrator-рядку журналу R15 → картка
// «Чому AI так вирішив?» — сигнали → міркування → дія → ціна.
// Токени в картці сходяться з дельтою ai.tokens_est виклику арбітра.

const DECISION_LABELS: Record<string, string> = {
  execute: 'Executed anyway', skip: 'Skipped today',
  delay: 'Delayed 20 min', ask_user: 'Asked the owner',
}
const DECIDER_LABELS: Record<string, string> = {
  ai: 'AI decision', user: 'Owner decided', fallback: 'Deterministic fallback',
  default: 'Pre-check default',
}

function TraceModal({ id, onClose }: { id: number; onClose: () => void }) {
  const q = useQuery<any>({ queryKey: ['arbitration', id],
    queryFn: () => api.get(`/arbitrations/${id}`) })
  const rooms = useRooms()
  const devices = deviceEntries(rooms.data)
  const d = q.data
  const inp = d?.inputs ?? {}
  const signals: any[] = inp.signals ?? []
  const calendar: any[] = inp.calendar ?? []
  const tokens = d?.tokens ?? 0
  const isAi = d?.decided_by === 'ai'
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>WHY DID THE AI DECIDE THAT?</b>
          <div className="dim">
            {d ? `${String(d.ts).slice(0, 16).replace('T', ' ')} · Decision trace #${d.id}` : '…'}
          </div>
        </div>

        {/* 1. Вхідні сигнали */}
        <div className="sub-h" style={{ marginTop: 12 }}>INPUT SIGNALS</div>
        <div className="op">
          <div className="op-note">
            <b>Rule:</b> {d?.rule ? englishText(d.rule.name) : '—'}
            {' '}{d?.rule && <span className="dim">({d.rule.type === 'dynamic'
              ? 'Dynamic' : 'Mandatory'}{d?.rule?.origin ? `, origin: ${d.rule.origin}`
              : ''})</span>}
          </div>
          {signals.map((s: any, i: number) => (
            <div className="op-note" key={i}>
              <b>{deviceName(devices, s.device)}</b> = {valueLabel(s.observed)}{' '}
              <span className="dim">(expected {valueLabel(s.expected)}
                {s.age_min != null ? `, changed ${s.age_min} min ago` : ''})</span>
            </div>
          ))}
          <div className="op-note dim">
            {calendar.length === 0 ? 'Calendar: empty (no events today)'
              : `Calendar: ${calendar.map((e: any) => englishText(e.title)).join('; ')}`}
          </div>
        </div>

        {/* 2. Міркування AI (reasoning пишеться навіть при fallback) */}
        <div className="sub-h" style={{ marginTop: 12 }}>AI REASONING</div>
        <div className="op">
          {!isAi && d && (
            <div className="op-warn">DETERMINISTIC FALLBACK · no LLM call
              ({DECIDER_LABELS[d.decided_by] ?? d.decided_by})</div>
          )}
          <div className="op-note">{d?.reasoning || d?.reason || '—'}</div>
        </div>

        {/* 3. Дія */}
        <div className="sub-h" style={{ marginTop: 12 }}>ACTION TAKEN</div>
        <div className="op">
          <div className="op-outcome">
            <b style={{ color: 'var(--amber)' }}>
              {DECISION_LABELS[d?.decision] ?? d?.decision ?? 'Pending'}
            </b>
            {d?.quick_prompt?.answer && (
              <span className="dim"> → owner answered:
                “{DECISION_LABELS[d.quick_prompt.answer] ?? d.quick_prompt.answer}”</span>
            )}
          </div>
          {d?.rule?.actions?.length > 0 && (
            <div className="op-note dim">{actionsHuman(devices, d.rule.actions)}</div>
          )}
        </div>

        {/* 4. Ціна рішення */}
        <div className="sub-h" style={{ marginTop: 12 }}>DECISION COST</div>
        <div className="op">
          {tokens > 0
            ? <div className="op-outcome">
                <b>{tokens} tokens ≈ ${Number(d.cost_usd).toFixed(4)}</b>
                <span className="dim"> vs 0 tokens for a regular (deterministic)
                  rule</span>
              </div>
            : <div className="op-outcome dim">
                <b>0 tokens</b> — decided without an LLM call
              </div>}
        </div>

        <div className="modal-actions" style={{ justifyContent: 'flex-end' }}>
          <button className="btn ghost" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}

// ── Proposal Trace Inspector ────────────────────────────────────────
// Клік по PROPOSAL-рядку журналу R15 → картка «Чому AI так запропонував?»:
// пояснення → операції/чернетка правила людською → статус → ціна.
// Три джерела (subtype у журналі): chat:{kind} · habit · calendar.

function ProposalTraceModal({ subtype, refId, onClose }:
                  { subtype: string; refId: number; onClose: () => void }) {
  const q = useQuery<any>({
    queryKey: ['proposal-detail', subtype, refId],
    queryFn: () => api.get(`/reports/proposal-detail?subtype=${encodeURIComponent(subtype)}&ref_id=${refId}`),
  })
  const rooms = useRooms()
  const devices = deviceEntries(rooms.data)
  const d = q.data
  const statusColor: Record<string, string> = {
    pending: 'var(--amber)', accepted: 'var(--green)', rejected: 'var(--dim)' }
  const seq: any[] = d?.pattern?.sequence ?? []
  const draft = d?.suggested_rule ?? d?.proposed_rule ?? null
  const draftCron = draft ? parseCron(draft.trigger?.cron ?? '') : null
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>WHY DID THE AI PROPOSE THAT?</b>
          <div className="dim">
            {d ? `${String(d.ts).slice(0, 16).replace('T', ' ')} · Proposal #${d.id} · ${d.source}` : '…'}
          </div>
        </div>

        {/* chat-пропозиція (Mode Builder): пояснення + пакет операцій */}
        {d?.source === 'chat' && (<>
          <div className="sub-h" style={{ marginTop: 12 }}>PROPOSAL</div>
          <div className="op">
            <div className="op-title">{englishText(d.name)}</div>
            {d.explanation && <div className="op-note">
              {englishError(d.explanation, 'AI-generated proposal.')}
            </div>}
          </div>
          <div className="sub-h" style={{ marginTop: 12 }}>
            OPERATIONS ({(d.operations ?? []).length})
          </div>
          {(d.operations ?? []).map((op: any, i: number) => (
            <div className="op" key={i}>
              <div className="op-outcome">{describeOp(op, devices)}</div>
              {op.outcome?.ready_at && (
                <div className="op-note dim">ready at {op.outcome.ready_at}</div>
              )}
            </div>
          ))}
        </>)}

        {/* звичка (майнер): що помічено → чернетка правила */}
        {d?.source === 'habit' && (<>
          <div className="sub-h" style={{ marginTop: 12 }}>WHAT THE MINER NOTICED</div>
          <div className="op">
            <div className="op-note">{englishError(d.explanation, 'Habit proposal.')}</div>
            <div className="op-note dim">
              Streak: {d.streak} day(s){d.day_class && d.day_class !== 'mixed'
                ? ` · ${d.day_class}` : ''}
              {d.confidence > 0 ? ` · confidence ${Math.round(d.confidence * 100)}%` : ''}
            </div>
            {seq.length > 0 && (
              <div className="op-note">
                {seq.map((s: any, i: number) => (
                  <div key={i}>· {deviceName(devices, s.device)} → {actionLabel(s.action)}</div>
                ))}
              </div>
            )}
          </div>
        </>)}

        {/* чернетка правила (звичка або .ics-оверайд) */}
        {draft && (
          <div className="sub-h" style={{ marginTop: 12 }}>DRAFT RULE</div>
        )}
        {draft && (
          <div className="op">
            <div className="op-outcome">
              <b>{englishText(draft.name ?? '—')}</b>
            </div>
            {draftCron && <div className="op-note dim">
              Trigger: {draftCron.time} · {dowLabel(draftCron.dow, draft.validity)}
            </div>}
            {(draft.actions ?? []).length > 0 && (
              <div className="op-note">{actionsHuman(devices, draft.actions)}</div>
            )}
          </div>
        )}

        {/* статус і ціна рішення */}
        <div className="sub-h" style={{ marginTop: 12 }}>STATUS & COST</div>
        <div className="op">
          {d && <div className="op-outcome">
            <b style={{ color: statusColor[d.status] ?? 'var(--text)' }}>
              {(d.status ?? '—').toUpperCase()}
            </b>
            {d.accepted_as && <span className="dim"> → added as {d.accepted_as}</span>}
          </div>}
          {d && (d.tokens > 0
            ? <div className="op-note dim">{d.tokens} tokens spent on composing this proposal</div>
            : <div className="op-note dim">0 tokens — composed deterministically</div>)}
        </div>

        <div className="modal-actions" style={{ justifyContent: 'flex-end' }}>
          <button className="btn ghost" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}

// ── E4-порт: форматери + профіль доби ──────────────────────────────

/** Людською про зсув піку: «+2h later» / «−3h earlier» / «unchanged» / «—». */
function fmtShift(s: number | null | undefined): string {
  if (s == null) return '—'
  if (s === 0) return 'unchanged'
  return s > 0 ? `+${s}h later` : `${s}h earlier`
}

/** Хвилини доби → «HH:MM» (для підписів смуг тарифу). */
function fmtMin(min: number): string {
  return `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`
}

type BandDto = { starts_min: number; ends_min: number; price: number }
type HourDto = { hour: number; kwh: number; cost_pln: number }

/** Профіль доби (E4): бар = kWh години. Години найдешевшої смуги тарифу —
 * зелені (туди оптимізатор і зсунув навантаження), пікова година —
 * червона обводка. Y-вісь з kWh + сітка + підпис «як читати» — щоб було
 * зрозуміло, що означає висота стовпчиків. Власний SVG у стилі pg-curve,
 * без залежностей. */
function ProfileBars({ hours, bands, peakHour }:
                     { hours: HourDto[]; bands: BandDto[]; peakHour: number | null }) {
  const W = 960, H = 170, PB = 30, PT = 14, LABEL = 44
  const AXIS = H - PB
  const plotH = AXIS - PT
  const BW = 26
  const gap = (W - LABEL - hours.length * BW) / (hours.length + 1)
  const max = Math.max(...hours.map((h) => h.kwh), 0.01)
  // рівна шкала kWh: крок із набору «гарних» чисел, 4–5 поділок
  const nice = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20]
  const step = nice.find((s) => s >= max / 4) ?? Math.ceil(max / 4 / 10) * 10
  const top = step * Math.ceil(max / step)
  const y = (v: number) => AXIS - (v / top) * plotH
  const cheapest = bands.length ? Math.min(...bands.map((b) => b.price)) : null
  const inCheapest = (hour: number) => cheapest != null && bands.some(
    (b) => b.price === cheapest && b.starts_min <= hour * 60 && hour * 60 < b.ends_min)
  const ticks: number[] = []
  for (let v = 0; v <= top + 0.001; v += step) ticks.push(Math.round(v * 10) / 10)
  return (
    <div style={{ marginTop: 10 }}>
      <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve">
        {/* Y-вісь (kWh) + сітка */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={LABEL} x2={W - 4} y1={y(t)} y2={y(t)} stroke="var(--line)"
                  strokeDasharray={t === 0 ? undefined : '3 4'} strokeWidth={1} />
            <text x={LABEL - 6} y={y(t) + 3.5} fontSize={9.5} textAnchor="end"
                  fill="var(--dim)">{t}</text>
          </g>
        ))}
        <text x={LABEL - 6} y={PT - 4} fontSize={9.5} textAnchor="end"
              fill="var(--dim)">kWh</text>
        {hours.map((h) => {
          const x = LABEL + gap + h.hour * (BW + gap)
          const bh = Math.max((h.kwh / top) * plotH, 0)
          const cheap = inCheapest(h.hour)
          return (
            <g key={h.hour}>
              <title>{`${String(h.hour).padStart(2, '0')}:00 — ${h.kwh.toFixed(2)} kWh · ${h.cost_pln.toFixed(2)} PLN${cheap ? ' · cheapest band' : ''}${h.hour === peakHour ? ' · peak hour' : ''}`}</title>
              <rect x={x} y={AXIS - bh} width={BW} height={Math.max(bh, 0.5)}
                    fill={cheap ? 'var(--green)' : 'var(--accent)'}
                    opacity={h.kwh > 0 ? 0.85 : 0.3}
                    stroke={h.hour === peakHour ? 'var(--red)' : 'none'} strokeWidth={1.5} />
              {h.hour % 3 === 0 && (
                <text x={x + BW / 2} y={AXIS + 14} fontSize={9} textAnchor="middle"
                      fill="var(--dim)">{String(h.hour).padStart(2, '0')}</text>
              )}
            </g>
          )
        })}
        <line x1={LABEL} x2={W} y1={AXIS} y2={AXIS} stroke="var(--line)" strokeWidth={1} />
      </svg>
      <div className="rp-row dim" style={{ fontSize: 11.5, marginTop: 2 }}>
        Column height — electricity used in that hour (kWh, left axis).
        <span style={{ color: 'var(--green)' }}>Green</span> — hour falls in the
        cheapest price band: the optimizer shifts flexible loads (boiler,
        battery, washer) there. <span style={{ color: 'var(--red)' }}>Red
        outline</span> — peak hour of the day.
      </div>
    </div>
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

/** Денні бари: акцентний низ = факт, зелений верх = заощадження оптимізатора
 * (повна бара = baseline «без системи»). Y-вісь з цінами (PLN) + сітка —
 * щоб висота бар читалась; лейбл над барою дворядковий (ціна /
 * заощадження), кожен рядок короткий і не залазить на сусідні стовпчики.
 * Ширина бари адаптивна: на 30 днів (MONTH) фіксовані 64px не влазять
 * у viewBox 960 — щільний режим (вузькі бари, лейбли коротші). */
function DayBars({ days }: { days: DayDto[] }) {
  const W = 960, H = 160, PB = 30, PT = 38, LABEL = 48
  const AXIS = H - PB
  const plotH = AXIS - PT
  const maxVal = Math.max(...days.map((d) => d.cost_pln + d.saved_pln), 0.01)
  // гарна рівна шкала: крок кратний 5, зверху рівна сітка
  const step = Math.max(5, Math.ceil(maxVal / 4 / 5) * 5)
  const top = step * Math.ceil(maxVal / step)
  const y = (v: number) => AXIS - (v / top) * plotH
  const gap = 8
  const bw = Math.min(64, (W - LABEL - gap * (days.length + 1)) / Math.max(days.length, 1))
  const narrow = bw < 48          // 30 днів: лейбли без деталей, шрифт менший
  const total = days.length * bw + (days.length + 1) * gap
  const x0 = LABEL + (W - LABEL - total) / 2 + gap
  const x = (i: number) => x0 + i * (bw + gap)
  const fs = narrow ? 8.5 : 10
  const ticks: number[] = []
  for (let v = 0; v <= top + 0.01; v += step) ticks.push(v)
  return (
    <div style={{ marginTop: 10 }}>
      <div className="rp-row dim" style={{ fontSize: 11 }}>
        <span><span style={{ color: 'var(--accent)' }}>■</span> actual cost</span>
        <span><span style={{ color: 'var(--green)' }}>■</span> saved by optimizer
          (full bar = baseline without the system)</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve">
        {/* Y-вісь (PLN) + сітка */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={LABEL} x2={W - 4} y1={y(t)} y2={y(t)} stroke="var(--line)"
                  strokeDasharray={t === 0 ? undefined : '3 4'} strokeWidth={1} />
            <text x={LABEL - 6} y={y(t) + 3.5} fontSize={9.5} textAnchor="end"
                  fill="var(--dim)">{t}</text>
          </g>
        ))}
        <text x={LABEL - 6} y={PT - 10} fontSize={9.5} textAnchor="end"
              fill="var(--dim)">PLN</text>
        {days.map((d, i) => {
          // заощадження оптимізатора — переносення навантаження на дешеві
          // години (0.2–0.5 PLN/день проти витрат 36–115 PLN): у масштабі
          // графіка це частка пікселя, тож непорожньому saved — мін. 3px
          const hAct = y(0) - y(d.cost_pln)
          const hSav = d.saved_pln > 0 ? Math.max(y(0) - y(d.cost_pln + d.saved_pln), 3) : 0
          const barTop = AXIS - hAct - hSav
          const noData = d.kwh === 0 && d.cost_pln === 0 && d.saved_pln === 0
          return (
            <g key={d.date}>
              <title>{`${d.date}: ${d.cost_pln.toFixed(2)} PLN, saved ${d.saved_pln.toFixed(2)} PLN, ${d.kwh.toFixed(1)} kWh`}</title>
              <rect x={x(i)} y={barTop} width={bw} height={hSav}
                    fill="var(--green)" opacity={0.85} />
              <rect x={x(i)} y={AXIS - hAct} width={bw} height={hAct}
                    fill="var(--accent)" opacity={0.8} />
              <line x1={x(i)} x2={x(i) + bw} y1={AXIS} y2={AXIS}
                    stroke="var(--line)" strokeWidth={1} />
              {/* дворядковий лейбл над своєю барою: кожен рядок ≤ 11
                  символів — не залазить на сусідні стовпчики */}
              {noData
                ? <text x={x(i) + bw / 2} y={AXIS - 4} fontSize={fs} textAnchor="middle"
                        fill="var(--dim)">—</text>
                : narrow
                  ? <text x={x(i) + bw / 2} y={barTop - 5} fontSize={fs}
                          textAnchor="middle" fill="var(--text)">
                      {d.cost_pln.toFixed(0)}
                    </text>
                  : <>
                      <text x={x(i) + bw / 2} y={barTop - 15} fontSize={fs}
                            textAnchor="middle" fill="var(--text)">
                        {d.cost_pln.toFixed(0)} PLN
                      </text>
                      {d.saved_pln > 0 && (
                        <text x={x(i) + bw / 2} y={barTop - 4} fontSize={fs}
                              textAnchor="middle" fill="var(--green)">
                          +{d.saved_pln.toFixed(2)} saved
                        </text>
                      )}
                    </>}
              <text x={x(i) + bw / 2} y={AXIS + 14} fontSize={fs} textAnchor="middle"
                    fill="var(--dim)">{d.date.slice(5)}</text>
              {!narrow && (
                <text x={x(i) + bw / 2} y={AXIS + 25} fontSize={fs} textAnchor="middle"
                      fill="var(--dim)">{d.kwh.toFixed(1)} kWh</text>
              )}
            </g>
          )
        })}
      </svg>
      <div className="rp-row dim" style={{ fontSize: 11.5, marginTop: 2 }}>
        Column height — cost of the day (PLN, left axis). The green cap is what
        the optimizer saved by shifting loads to cheaper hours; the full bar is
        what the day would have cost without the system.
      </div>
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

// ── R15: AI DECISIONS — лічильник + журнал рішень ШІ ────────────────

type AiDecisionDto = {
  ts: string; type: 'arbitrator' | 'proposal' | 'generation' | 'system'; subtype: string
  title: string; input: any; outcome: string; tokens: number
  decided_by: string; ref_id: number
}

const TYPE_LABEL: Record<string, string> = {
  arbitrator: 'ARBITRATOR', proposal: 'PROPOSAL', generation: 'GENERATION',
  system: 'SYSTEM' }
const TYPE_COLOR: Record<string, string> = {
  arbitrator: 'var(--accent)', proposal: 'var(--green)', generation: 'var(--dim)',
  system: 'var(--warn, var(--accent))' }

function AiDecisionsBlock({ data, error }: { data: any; error: boolean }) {
  const [filter, setFilter] = useState<string>('all')
  const [openRef, setOpenRef] = useState<string | null>(null)
  const [traceId, setTraceId] = useState<number | null>(null)
  const [propRef, setPropRef] = useState<{ subtype: string; id: number } | null>(null)
  const [page, setPage] = useState(0)

  if (error) return (
    <div className="rp-block">
      <h3>AI DECISIONS</h3>
      <div className="rp-row dim" style={{ color: 'var(--dim)' }}>
        ACCESS_DENIED: module:ai — the AI decision journal is not available for this
        profile (RBAC demo, not an error).
      </div>
    </div>
  )
  if (!data) return null

  const c = data.counter
  // журнал із бекенда обмежений LIMIT=200 — сторінкуємо клієнтськи
  // (усі рядки вже в пам'яті; лічильник зверху — весь період)
  const allRows: AiDecisionDto[] = (data.decisions ?? [])
    .filter((d: AiDecisionDto) => filter === 'all' || d.type === filter)
  const PAGE = 20
  const pageCount = Math.max(1, Math.ceil(allRows.length / PAGE))
  const curPage = Math.min(page, pageCount - 1)     // після зміни фільтра
  const rows = allRows.slice(curPage * PAGE, curPage * PAGE + PAGE)
  const chips = [
    { key: 'all', label: `ALL ${c.total}` },
    { key: 'arbitrator', label: `ARBITRATOR ${c.by_type.arbitrator}` },
    { key: 'proposal', label: `PROPOSALS ${c.by_type.proposal}` },
    { key: 'generation', label: `GENERATIONS ${c.by_type.generation}` },
    { key: 'system', label: `SYSTEM ${c.by_type.system ?? 0}` },
  ]

  return (
    <div className="rp-block">
      <h3>AI DECISIONS · LAST {data.period.days} DAYS</h3>
      {/* лічильник: «дім ухвалив N рішень, з них M — з AI, за X токенів» */}
      <div className="rp-row" style={{ alignItems: 'baseline' }}>
        <span className="big-money">{c.total}</span>
        <span className="dim">decisions made</span>
        <span>· <b style={{ color: 'var(--accent)' }}>{c.ai}</b> <span className="dim">by AI</span></span>
        <span>· <b>{c.tokens}</b> <span className="dim">tokens est.</span></span>
        <span className="dim">fallback/default: {(c.by_decider.fallback ?? 0)
          + (c.by_decider.default ?? 0)}</span>
      </div>
      <div className="rp-row" style={{ gap: 8, marginTop: 4 }}>
        {chips.map((ch) => (
          <button key={ch.key} onClick={() => { setFilter(ch.key); setPage(0) }}
            className={filter === ch.key ? 'btn' : 'btn ghost'}
            style={{ fontSize: 12, padding: '2px 10px' }}>
            {ch.label}
          </button>
        ))}
      </div>

      {rows.length === 0 && <div className="dim">No AI decisions yet — generate history
        on the Time page, use the chat, or wait for a dynamic rule arbitration.</div>}

      {rows.map((d) => {
        const key = `${d.type}-${d.ref_id}`
        const open = openRef === key
        return (
          <div key={key} onClick={() => {
            // N2: arbitrator-рядки відкривають повний трейс «Чому AI так
            // вирішив?»; proposal — картку пропозиції; інші типи —
            // інлайн-JSON (журнал R15 як був)
            if (d.type === 'arbitrator') setTraceId(d.ref_id)
            else if (d.type === 'proposal') setPropRef({ subtype: d.subtype, id: d.ref_id })
            else setOpenRef(open ? null : key)
          }}
            style={{ cursor: 'pointer', borderBottom: '1px solid var(--line)',
                     padding: '6px 0' }}>
            <div className="rp-row">
              <span className="dim" style={{ minWidth: 108 }}>
                {String(d.ts).slice(5, 16).replace('T', ' ')}
              </span>
              <span style={{ color: TYPE_COLOR[d.type], fontSize: 11, minWidth: 96 }}>
                {TYPE_LABEL[d.type]}
              </span>
              <span className="grow">{d.title}</span>
              <span className="dim">{d.outcome}</span>
              <span className="dim" style={{ minWidth: 64, textAlign: 'right' }}>
                {d.tokens > 0 ? `${d.tokens} tok` : '—'}
              </span>
            </div>
            {open && (
              <div style={{ margin: '6px 0 4px 116px', fontSize: 12 }}>
                <div className="sub-h" style={{ margin: '4px 0' }}>
                  INPUT SIGNALS · OUTCOME: {d.outcome.toUpperCase()} · BY: {d.decided_by.toUpperCase()}
                </div>
                <pre className="pg-curve" style={{ whiteSpace: 'pre-wrap',
                  background: 'var(--bg-2)', padding: '6px 8px', fontSize: 11 }}>
                  {JSON.stringify(d.input, null, 2)}
                </pre>
              </div>
            )}
          </div>
        )
      })}

      {/* пагінація: PAGE рядків на сторінку, клієнтська (журнал ≤200) */}
      {allRows.length > PAGE && (
        <div className="rp-row" style={{ marginTop: 10, alignItems: 'baseline' }}>
          <button className="btn ghost tiny" disabled={curPage === 0}
            onClick={() => setPage(curPage - 1)}>◀ PREV</button>
          <span className="dim">
            page {curPage + 1} / {pageCount} · {allRows.length} entries ·
            showing {curPage * PAGE + 1}–{Math.min(allRows.length, (curPage + 1) * PAGE)}
          </span>
          <button className="btn ghost tiny" disabled={curPage >= pageCount - 1}
            onClick={() => setPage(curPage + 1)}>NEXT ▶</button>
        </div>
      )}

      {traceId != null && <TraceModal id={traceId} onClose={() => setTraceId(null)} />}
      {propRef && <ProposalTraceModal subtype={propRef.subtype} refId={propRef.id}
        onClose={() => setPropRef(null)} />}
    </div>
  )
}
