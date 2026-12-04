// Пісочниця планувальника бойлера (E1). Див. docs/FEATURES.md — «Пісочниця планувальника».
// Рахує РЕАЛЬНИМ кодом бекенду (POST /api/economy/planner/simulate → simulate_slots),
// не JS-копією алгоритму — нуль розсинхрону з продакшн-планувальником.
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/client'

type Slot = { starts_min: number; ends_min: number; price_pln_kwh: number }
type Candidate = {
  start_min: number
  hhmm: string
  start_rel: number
  price: number | null
  heat_end_c: number | null
  kwh: number
  cost_pln: number | null
  temp_at_demand: number | null
  wait_h: number
  feasible: boolean
  reject_reason: string | null
  price_breakdown?: { price: number; kwh: number }[]
}
type SimResult = {
  candidates: Candidate[]
  best: (Candidate & { why: string[] }) | null
  why: string[]
  inputs_trace: Record<string, string>
  kwh: number
  tau_min: number
  explanation: string
}
type PlanDto = {
  id: number
  name: string
  provider: string
  monthly_fee_pln: number
  slots: Slot[]
  is_current: boolean
}

const COMFORT = 50

const minToHHMM = (m: number) =>
  `${String(Math.floor(((m % 1440) + 1440) % 1440 / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
const hhmmToMin = (s: string) => {
  const [h, m] = s.split(':').map(Number)
  return (h || 0) * 60 + (m || 0)
}
const priceColor = (p: number, min: number, max: number) => {
  if (max <= min) return 'hsl(120, 45%, 32%)'
  const t = (p - min) / (max - min)
  return `hsl(${Math.round(120 - 120 * t)}, 55%, ${Math.round(38 - 8 * t)}%)`
}

export default function PlannerPlayground() {
  // ---------- входи ----------
  const [tempC, setTempC] = useState(32)
  const [targetC, setTargetC] = useState(62)
  const [volumeL, setVolumeL] = useState(80)
  const [watts, setWatts] = useState(2000)
  const [demand, setDemand] = useState('07:20')
  const [planId, setPlanId] = useState<number | 'custom' | null>(null)
  const [customSlots, setCustomSlots] = useState<Slot[]>([])

  // ---------- результат ----------
  const [sim, setSim] = useState<SimResult | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [selRel, setSelRel] = useState<number | null>(null)

  const plansQ = useQuery({
    queryKey: ['economy-plans'],
    queryFn: () => api.get('/economy/plans') as Promise<{ plans: PlanDto[] }>,
  })

  useEffect(() => {
    if (planId === null && plansQ.data?.plans?.length) {
      const cur = plansQ.data.plans.find((p) => p.is_current) ?? plansQ.data.plans[0]
      setPlanId(cur.id)
    }
  }, [plansQ.data, planId])

  const slots: Slot[] = useMemo(() => {
    if (planId === 'custom') return customSlots
    const p = plansQ.data?.plans?.find((x) => x.id === planId)
    return p?.slots ?? []
  }, [planId, customSlots, plansQ.data])

  // debounce-перерахунок: кожна зміна входу -> POST simulate
  useEffect(() => {
    if (!slots.length) return
    const t = setTimeout(async () => {
      try {
        const res = (await api.post('/economy/planner/simulate', {
          temp_c: tempC,
          target_c: targetC,
          volume_l: volumeL,
          watts,
          demand_min: hhmmToMin(demand),
          slots: slots.map((s) => ({
            starts_min: s.starts_min,
            ends_min: s.ends_min,
            price_pln_kwh: s.price_pln_kwh,
          })),
        })) as SimResult
        setSim(res)
        setErr(null)
        setSelRel(res.best ? res.best.start_rel : null)
      } catch (e: unknown) {
        const st = (e as { status?: number }).status
        setErr(st === 403
          ? 'Немає прав: фінансовий модуль (module:finance). Перемкни користувача на Олега.'
          : 'Не вдалося порахувати. Бекенд доступний?')
      }
    }, 300)
    return () => clearTimeout(t)
  }, [tempC, targetC, volumeL, watts, demand, slots])

  if (plansQ.isError) {
    return (
      <div className="card">
        <b>🚫 Економіка недоступна</b>
        <div className="dim" style={{ marginTop: 6 }}>
          Потрібен дозвіл <code>module:finance</code>. Перемкни користувача на Олега (owner).
        </div>
      </div>
    )
  }

  const prices = slots.map((s) => s.price_pln_kwh)
  const pMin = Math.min(...prices, Infinity)
  const pMax = Math.max(...prices, -Infinity)
  const demandMin = hhmmToMin(demand)
  const selected = sim?.candidates.find((c) => c.start_rel === selRel) ?? sim?.best ?? null

  return (
    <div className="pg">
      {/* ---------- входи ---------- */}
      <div className="card">
        <b>⚙️ Умови</b>
        <div className="pg-controls">
          <label>
            Бойлер зараз: <b>{tempC}°C</b>
            <input type="range" min={20} max={85} value={tempC}
                   onChange={(e) => setTempC(+e.target.value)} />
          </label>
          <label>
            Ціль на момент попиту: <b>{targetC}°C</b>
            <input type="range" min={40} max={85} value={targetC}
                   onChange={(e) => setTargetC(+e.target.value)} />
          </label>
          <label>
            Об'єм: <b>{volumeL} л</b>
            <input type="range" min={30} max={200} step={10} value={volumeL}
                   onChange={(e) => setVolumeL(+e.target.value)} />
          </label>
          <label>
            Потужність:
            <select value={watts} onChange={(e) => setWatts(+e.target.value)}>
              <option value={800}>eco · 800 Вт</option>
              <option value={2000}>boost · 2000 Вт</option>
            </select>
          </label>
          <label>
            Попит (душ):
            <input type="time" value={demand} onChange={(e) => setDemand(e.target.value)} />
          </label>
          <label>
            План:
            <select
              value={planId === 'custom' ? 'custom' : planId ?? ''}
              onChange={(e) => {
                if (e.target.value === 'custom') {
                  if (!customSlots.length && slots.length) setCustomSlots(slots)
                  setPlanId('custom')
                } else setPlanId(+e.target.value)
              }}
            >
              {(plansQ.data?.plans ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}{p.is_current ? ' ·поточний' : ''}
                </option>
              ))}
              <option value="custom">✏️ власні смуги</option>
            </select>
          </label>
        </div>

        {planId === 'custom' && (
          <div style={{ marginTop: 10 }}>
            <div className="dim">Смуги мають покривати добу без перерв (1440 хв).</div>
            {customSlots.map((s, i) => (
              <div className="row" key={i} style={{ margin: '4px 0' }}>
                <input type="time" value={minToHHMM(s.starts_min)}
                       onChange={(e) => setCustomSlots(customSlots.map((x, j) =>
                         j === i ? { ...x, starts_min: hhmmToMin(e.target.value) } : x))} />
                <span className="dim">→</span>
                <input type="time" value={minToHHMM(s.ends_min)}
                       onChange={(e) => setCustomSlots(customSlots.map((x, j) =>
                         j === i ? { ...x, ends_min: hhmmToMin(e.target.value) } : x))} />
                <input type="number" step="0.01" value={s.price_pln_kwh} style={{ width: 70 }}
                       onChange={(e) => setCustomSlots(customSlots.map((x, j) =>
                         j === i ? { ...x, price_pln_kwh: +e.target.value } : x))} />
                <span className="dim">PLN/кВт·год</span>
                <button className="btn ghost" onClick={() =>
                  setCustomSlots(customSlots.filter((_, j) => j !== i))}>✕</button>
              </div>
            ))}
            <button className="btn ghost" onClick={() =>
              setCustomSlots([...customSlots, { starts_min: 0, ends_min: 360, price_pln_kwh: 0.5 }])}>
              + смугу
            </button>
          </div>
        )}
      </div>

      {err && <div className="pg-error">{err}</div>}

      {/* ---------- стрічка цін 24h + маркер попиту ---------- */}
      {slots.length > 0 && (
        <div className="card">
          <b>💸 Ціни за добою</b> <span className="dim">
            {planId === 'custom' ? 'власні смуги' :
              plansQ.data?.plans.find((p) => p.id === planId)?.name}
          </span>
          <svg viewBox="0 0 960 84" className="pg-timeline">
            {slots.map((s, i) => {
              const w = ((s.ends_min - s.starts_min) / 1440) * 960
              return (
                <rect key={i} x={(s.starts_min / 1440) * 960} y={10} width={w} height={36}
                      fill={priceColor(s.price_pln_kwh, pMin, pMax)} />
              )
            })}
            {[0, 3, 6, 9, 12, 15, 18, 21, 24].map((h) => (
              <g key={h}>
                <line x1={(h / 24) * 960} x2={(h / 24) * 960} y1={50} y2={56}
                      stroke="var(--line)" strokeWidth={1} />
                <text x={(h / 24) * 960 + 3} y={66} fontSize={10} fill="var(--dim)">
                  {String(h).padStart(2, '0')}
                </text>
              </g>
            ))}
            {slots.map((s, i) => (
              <text key={`t${i}`} x={((s.starts_min + (s.ends_min - s.starts_min) / 2) / 1440) * 960}
                    y={32} fontSize={11} textAnchor="middle" fill="#fff">
                {s.price_pln_kwh.toFixed(2)}
              </text>
            ))}
            {/* маркер попиту */}
            <line x1={(demandMin / 1440) * 960} x2={(demandMin / 1440) * 960} y1={4} y2={78}
                  stroke="var(--warn)" strokeWidth={2} />
            <text x={(demandMin / 1440) * 960 + 4} y={80} fontSize={11} fill="var(--warn)">
              🚿 {demand}
            </text>
          </svg>
        </div>
      )}

      {/* ---------- рішення ---------- */}
      {sim && (
        <>
          <div className={sim.best ? 'pg-best' : 'pg-error'}>
            {sim.best ? (
              <>
                <b>✅ {sim.explanation}</b>
                <div className="dim" style={{ marginTop: 4 }}>
                  Витрата {sim.kwh} кВт·год · нагрів ~{sim.tau_min} хв ·{' '}
                  {sim.candidates.filter((c) => c.feasible).length} придатних з {sim.candidates.length} кандидатів
                </div>
              </>
            ) : (
              <b>⛔ {sim.explanation}</b>
            )}
          </div>

          {/* крива нагрів/остигання для обраного кандидата */}
          {selected && (
            <div className="card">
              <b>🌡️ Доля тепла {selected.hhmm} → {demand}</b>
              <CoolingCurve sim={sim} cand={selected} tempC={tempC} targetC={targetC} />
            </div>
          )}

          <div className="card">
            <b>🎯 Кандидати (крок 15 хв, назад від попиту)</b> — клік по рядку: деталь
            <table className="pg-table">
              <thead>
                <tr>
                  <th></th><th>старт</th><th>нагрів до</th><th>ціна</th>
                  <th>кВт·год</th><th>вартість</th><th>t°C на попит</th>
                  <th>чекання</th><th>чому відсіяний</th>
                </tr>
              </thead>
              <tbody>
                {sim.candidates.map((c) => (
                  <tr key={c.start_rel}
                      className={c === sim.best ? 'pg-best-row' : selRel === c.start_rel ? 'pg-sel-row' : ''}
                      onClick={() => setSelRel(c.start_rel)}>
                    <td>{c.feasible ? (c === sim.best ? '🏆' : '✓') : '✗'}</td>
                    <td><b>{c.hhmm}</b></td>
                    <td>{c.heat_end_c === null ? '—' : `${c.heat_end_c.toFixed(1)}°C`}</td>
                    <td>{c.price === null ? '—' : c.price.toFixed(2)}</td>
                    <td>{c.kwh.toFixed(2)}</td>
                    <td>{c.cost_pln === null ? '—' : c.cost_pln.toFixed(2)}</td>
                    <td className={c.temp_at_demand !== null && c.temp_at_demand >= COMFORT ? 'pg-ok' : 'pg-no'}>
                      {c.temp_at_demand === null ? '—' : c.temp_at_demand.toFixed(1)}
                    </td>
                    <td>{c.wait_h.toFixed(1)} год</td>
                    <td className="dim">{c.reject_reason ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* прозорість: чому саме цей слот + звідки входи */}
          {sim.best && (
            <div className="pg-why">
              <div className="card">
                <b>🧾 Що вплинуло на рішення</b>
                <ul>
                  {sim.best.why.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              </div>
              <div className="card">
                <b>🔍 Джерела входів</b>
                <dl className="pg-trace">
                  {Object.entries(sim.inputs_trace).map(([k, v]) => (
                    <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
                  ))}
                </dl>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}

/** Крива: нагрів до heat_end_c (компенсація) + лінійне охолодження Ньютона до
 * точки попиту; поріг 50°C. t°C на попит = запитана (±0.25). */
function CoolingCurve({ sim, cand, tempC, targetC }: {
  sim: SimResult; cand: Candidate; tempC: number; targetC: number
}) {
  const W = 920, H = 170, PAD = 24
  const total = cand.start_rel
  const tau = sim.tau_min
  const heatEnd = cand.heat_end_c ?? targetC
  const yMin = Math.min(tempC, cand.temp_at_demand ?? COMFORT, COMFORT) - 4
  const yMax = Math.max(targetC, heatEnd) + 4
  const x = (m: number) => PAD + (m / total) * (W - 2 * PAD)
  const y = (t: number) => H - PAD - ((t - yMin) / (yMax - yMin)) * (H - 2 * PAD)
  const heat = `M ${x(0)} ${y(tempC)} L ${x(tau)} ${y(heatEnd)}`
  const cool = `L ${x(total)} ${y(cand.temp_at_demand ?? heatEnd)}`
  const delivers = (cand.temp_at_demand ?? 0) >= targetC - 0.3
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="pg-curve">
      {/* сітка */}
      <line x1={PAD} x2={W - PAD} y1={y(COMFORT)} y2={y(COMFORT)} stroke="#c34f4f"
            strokeDasharray="6 4" strokeWidth={1.2} />
      <text x={PAD + 4} y={y(COMFORT) - 4} fontSize={11} fill="#c34f4f">
        поріг комфорту {COMFORT}°C
      </text>
      {/* маркери часу */}
      <text x={x(0)} y={H - 6} fontSize={11} fill="var(--dim)" textAnchor="middle">{cand.hhmm} старт</text>
      <text x={x(tau)} y={H - 6} fontSize={11} fill="var(--dim)" textAnchor="middle">нагрів ~{Math.round(tau)}хв</text>
      <text x={x(total)} y={H - 6} fontSize={11} fill="var(--warn)" textAnchor="end">🚿 попит</text>
      {/* крива */}
      <path d={`${heat} ${cool}`} fill="none" stroke="var(--accent)" strokeWidth={2.5} />
      <circle cx={x(total)} cy={y(cand.temp_at_demand ?? heatEnd)} r={4}
              fill={delivers ? 'var(--ok)' : '#c34f4f'} />
      <text x={x(total) - 8} y={y(cand.temp_at_demand ?? heatEnd) - 8} fontSize={12}
            textAnchor="end" fill="var(--text)">
        {(cand.temp_at_demand ?? heatEnd).toFixed(1)}°C
      </text>
      <text x={x(tau)} y={y(heatEnd) - 8} fontSize={11} fill="var(--dim)" textAnchor="middle">
        до {heatEnd.toFixed(1)}°C
      </text>
    </svg>
  )
}
