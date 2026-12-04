// Пісочниця планувальника (E1 + E5). Див. docs/FEATURES.md.
// Рахує РЕАЛЬНИМ кодом бекенду (POST /api/economy/planner/simulate):
//   🔥 бойлер  — компенсація остигання (бісекція до стелі 85°C)
//   🔋 батарея  — арбітраж вечірнього піку (η round-trip, сталі втрати)
//   🧺 пральна  — зсуваємий вантаж (deadline-scheduling, нуль втрат)
// Кожен режим показує ГРОШІ: база (що зробив би дім без системи) → план → економія.
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/client'

type Slot = { starts_min: number; ends_min: number; price_pln_kwh: number }
type Breakdown = { price: number; kwh: number }
type Candidate = {
  start_min: number
  hhmm: string
  start_rel: number
  price: number | null
  heat_end_c?: number | null
  kwh: number
  cost_pln: number | null
  temp_at_demand?: number | null
  wait_h?: number
  tau_min?: number
  feasible: boolean
  reject_reason: string | null
  price_breakdown?: Breakdown[]
}
type SimResult = {
  kind: 'boiler' | 'battery' | 'washer'
  candidates: Candidate[]
  best: (Candidate & { why: string[] }) | null
  why: string[]
  inputs_trace: Record<string, string>
  kwh: number
  tau_min: number
  explanation: string
  baseline: { label: string; cost_pln: number } | null
  saved_pln: number | null
}
type PlanDto = {
  id: number
  name: string
  provider: string
  monthly_fee_pln: number
  slots: Slot[]
  is_current: boolean
}
type Kind = 'boiler' | 'battery' | 'washer'

const COMFORT = 50
const KINDS: Record<Kind, string> = {
  boiler: '🔥 Бойлер', battery: '🔋 Батарея', washer: '🧺 Пральна',
}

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
const bd = (c: Candidate) =>
  (c.price_breakdown ?? []).map((b) => b.price.toFixed(2)).join(' + ')

export default function PlannerPlayground() {
  const [kind, setKind] = useState<Kind>('boiler')
  // ---------- бойлер ----------
  const [tempC, setTempC] = useState(32)
  const [targetC, setTargetC] = useState(62)
  const [volumeL, setVolumeL] = useState(80)
  const [watts, setWatts] = useState(2000)
  const [demand, setDemand] = useState('07:20')
  // ---------- батарея ----------
  const [forecastKwh, setForecastKwh] = useState(0.8)
  const [eta, setEta] = useState(0.92)
  const [chargeW, setChargeW] = useState(2500)
  const [capacity, setCapacity] = useState(5)
  const [peak, setPeak] = useState('18:00')
  // ---------- пральна ----------
  const [washMin, setWashMin] = useState(90)
  const [deadline, setDeadline] = useState('12:00')
  const [habit, setHabit] = useState('10:30')
  // ---------- спільне ----------
  const [planId, setPlanId] = useState<number | 'custom' | null>(null)
  const [customSlots, setCustomSlots] = useState<Slot[]>([])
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

  // debounce-перерахунок: кожна зміна входу -> POST simulate (реальний код бекенду)
  useEffect(() => {
    if (!slots.length) return
    const t = setTimeout(async () => {
      try {
        const body: Record<string, unknown> = {
          kind,
          slots: slots.map((s) => ({
            starts_min: s.starts_min, ends_min: s.ends_min,
            price_pln_kwh: s.price_pln_kwh,
          })),
        }
        if (kind === 'boiler') Object.assign(body, {
          temp_c: tempC, target_c: targetC, volume_l: volumeL,
          watts, demand_min: hhmmToMin(demand),
        })
        if (kind === 'battery') Object.assign(body, {
          forecast_kwh: forecastKwh, eta_round: eta, charge_w: chargeW,
          capacity_kwh: capacity, peak_min: hhmmToMin(peak),
        })
        if (kind === 'washer') Object.assign(body, {
          wash_minutes: washMin, wash_watts: 500,
          deadline_min: hhmmToMin(deadline), habit_min: hhmmToMin(habit),
        })
        const res = (await api.post('/economy/planner/simulate', body)) as SimResult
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
  }, [kind, tempC, targetC, volumeL, watts, demand, forecastKwh, eta, chargeW,
       capacity, peak, washMin, deadline, habit, slots])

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
  const selected = sim?.candidates.find((c) => c.start_rel === selRel) ?? sim?.best ?? null
  const isBoiler = sim?.kind === 'boiler'

  // маркери/вікна для стрічки цін за типом навантаження
  const markers = sim?.kind === 'boiler'
    ? [{ min: hhmmToMin(demand), label: `🚿 ${demand}`, color: 'var(--warn)' }]
    : sim?.kind === 'battery'
    ? [{ min: hhmmToMin(peak), label: `🔋 пік ${peak}`, color: 'var(--warn)' }]
    : [{ min: hhmmToMin(deadline), label: `⏰ до ${deadline}`, color: 'var(--warn)' },
       { min: hhmmToMin(habit), label: `🧺 звичка ${habit}`, color: 'var(--dim)' }]
  const windows = sim?.kind === 'battery' && sim.best
    ? [{ from: sim.best.start_min, to: (sim.best.start_min + sim.tau_min) % 1440,
        color: 'var(--accent)', label: 'заряд' },
       { from: hhmmToMin(peak), to: hhmmToMin(peak) + 180,
        color: 'var(--ok)', label: 'розряд' }]
    : sim?.kind === 'washer' && sim.best
    ? [{ from: sim.best.start_min, to: (sim.best.start_min + sim.tau_min) % 1440,
        color: 'var(--accent)', label: 'прання' }]
    : []

  return (
    <div className="pg">
      {/* ---------- тип навантаження ---------- */}
      <div className="row">
        {(Object.keys(KINDS) as Kind[]).map((k) => (
          <button key={k} className={`btn ${kind === k ? '' : 'ghost'}`}
                  onClick={() => setKind(k)}>{KINDS[k]}</button>
        ))}
        <span className="dim">тип навантаження — різна фізика, одне ядро рішення</span>
      </div>

      {/* ---------- входи ---------- */}
      <div className="card">
        <b>⚙️ Умови — {KINDS[kind]}</b>
        <div className="pg-controls">
          {kind === 'boiler' && (<>
            <label>Бойлер зараз: <b>{tempC}°C</b>
              <input type="range" min={20} max={85} value={tempC}
                     onChange={(e) => setTempC(+e.target.value)} /></label>
            <label>Ціль на момент попиту: <b>{targetC}°C</b>
              <input type="range" min={40} max={85} value={targetC}
                     onChange={(e) => setTargetC(+e.target.value)} /></label>
            <label>Об'єм: <b>{volumeL} л</b>
              <input type="range" min={30} max={200} step={10} value={volumeL}
                     onChange={(e) => setVolumeL(+e.target.value)} /></label>
            <label>Потужність:
              <select value={watts} onChange={(e) => setWatts(+e.target.value)}>
                <option value={800}>eco · 800 Вт</option>
                <option value={2000}>boost · 2000 Вт</option>
              </select></label>
            <label>Попит (душ):
              <input type="time" value={demand} onChange={(e) => setDemand(e.target.value)} /></label>
          </>)}
          {kind === 'battery' && (<>
            <label>Прогноз вечора: <b>{forecastKwh.toFixed(1)} кВт·год</b>
              <input type="range" min={0.2} max={5} step={0.1} value={forecastKwh}
                     onChange={(e) => setForecastKwh(+e.target.value)} /></label>
            <label>Round-trip η: <b>{eta.toFixed(2)}</b>
              <input type="range" min={0.85} max={0.98} step={0.01} value={eta}
                     onChange={(e) => setEta(+e.target.value)} /></label>
            <label>Зарядна потужність:
              <select value={chargeW} onChange={(e) => setChargeW(+e.target.value)}>
                <option value={1500}>1.5 кВт</option>
                <option value={2500}>2.5 кВт</option>
                <option value={3500}>3.5 кВт</option>
              </select></label>
            <label>Ємність: <b>{capacity.toFixed(1)} кВт·год</b>
              <input type="range" min={2} max={10} step={0.5} value={capacity}
                     onChange={(e) => setCapacity(+e.target.value)} /></label>
            <label>Вечірній пік:
              <input type="time" value={peak} onChange={(e) => setPeak(e.target.value)} /></label>
          </>)}
          {kind === 'washer' && (<>
            <label>Програма:
              <select value={washMin} onChange={(e) => setWashMin(+e.target.value)}>
                <option value={60}>60 хв</option>
                <option value={90}>90 хв</option>
                <option value={120}>120 хв</option>
              </select></label>
            <label>Дедлайн:
              <input type="time" value={deadline} onChange={(e) => setDeadline(e.target.value)} /></label>
            <label>Звичка мешканців:
              <input type="time" value={habit} onChange={(e) => setHabit(e.target.value)} /></label>
            <span className="dim" style={{ alignSelf: 'end' }}>500 Вт · зсуваємий вантаж, нуль втрат</span>
          </>)}
          <label>План:
            <select
              value={planId === 'custom' ? 'custom' : planId ?? ''}
              onChange={(e) => {
                if (e.target.value === 'custom') {
                  if (!customSlots.length && slots.length) setCustomSlots(slots)
                  setPlanId('custom')
                } else setPlanId(+e.target.value)
              }}>
              {(plansQ.data?.plans ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}{p.is_current ? ' ·поточний' : ''}
                </option>
              ))}
              <option value="custom">✏️ власні смуги</option>
            </select></label>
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

      {/* ---------- стрічка цін 24h + вікна/маркери ---------- */}
      {slots.length > 0 && (
        <div className="card">
          <b>💸 Ціни за добою</b> <span className="dim">
            {planId === 'custom' ? 'власні смуги' :
              plansQ.data?.plans.find((p) => p.id === planId)?.name}
          </span>
          <svg viewBox="0 0 960 84" className="pg-timeline">
            {slots.map((s, i) => (
              <rect key={i} x={(s.starts_min / 1440) * 960}
                    y={10} width={((s.ends_min - s.starts_min) / 1440) * 960} height={36}
                    fill={priceColor(s.price_pln_kwh, pMin, pMax)} />
            ))}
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
              <text key={`t${i}`}
                    x={((s.starts_min + (s.ends_min - s.starts_min) / 2) / 1440) * 960}
                    y={32} fontSize={11} textAnchor="middle" fill="#fff">
                {s.price_pln_kwh.toFixed(2)}
              </text>
            ))}
            {/* вікна плану (заряд/розряд/прання) */}
            {windows.map((w, i) => {
              const x = (w.from / 1440) * 960
              const wdt = (Math.max(w.to - w.from, 0) / 1440) * 960
              return (
                <g key={`w${i}`}>
                  <rect x={x} y={12} width={wdt} height={32} fill={w.color} opacity={0.45}
                        stroke={w.color} strokeWidth={1} />
                  <text x={x + 3} y={78} fontSize={10} fill={w.color}>{w.label}</text>
                </g>
              )
            })}
            {markers.map((mk, i) => (
              <g key={`m${i}`}>
                <line x1={(mk.min / 1440) * 960} x2={(mk.min / 1440) * 960} y1={4} y2={78}
                      stroke={mk.color} strokeWidth={2} />
                <text x={(mk.min / 1440) * 960 + 4} y={i === 0 ? 80 : 78} fontSize={11}
                      fill={mk.color}>{mk.label}</text>
              </g>
            ))}
          </svg>
        </div>
      )}

      {/* ---------- рішення ---------- */}
      {sim && (<>
        <div className={sim.best ? 'pg-best' : 'pg-error'}>
          {sim.best ? (<>
            <b>✅ {sim.explanation}</b>
            {sim.baseline && sim.saved_pln !== null && (
              <div className="pg-money">
                База ({sim.baseline.label}): <b>~{sim.baseline.cost_pln.toFixed(2)} PLN</b>
                {' → '}план: <b>{sim.best.cost_pln?.toFixed(2)} PLN</b>
                {' → '}<span className="pg-ok">економія ~{sim.saved_pln.toFixed(2)} PLN/день</span>
                {isBoiler && (
                  <span className="dim">
                    {' '}· план купує {sim.kwh} кВт·год — виграємо ЦІНОЮ, не кількістю
                  </span>
                )}
              </div>
            )}
            <div className="dim" style={{ marginTop: 4 }}>
              {sim.candidates.filter((c) => c.feasible).length} придатних з {sim.candidates.length} кандидатів
            </div>
          </>) : (
            <b>⛔ {sim.explanation}</b>
          )}
        </div>

        {/* крива долі тепла — тільки бойлер (термічна компенсація) */}
        {isBoiler && selected && (
          <div className="card">
            <b>🌡️ Доля тепла {selected.hhmm} → {demand}</b>
            <CoolingCurve sim={sim} cand={selected} tempC={tempC} targetC={targetC} />
          </div>
        )}

        <div className="card">
          <b>🎯 Кандидати (крок 15 хв)</b> — клік по рядку: деталь
          <table className="pg-table">
            <thead><tr>
              <th></th><th>старт</th>
              {isBoiler && <th>нагрів до</th>}
              {isBoiler && <th>ціна</th>}
              {!isBoiler && <th>тривалість</th>}
              <th>кВт·год</th><th>вартість</th>
              {!isBoiler && <th>ціни вікна</th>}
              {isBoiler && <th>t°C на попит</th>}
              {isBoiler && <th>чекання</th>}
              <th>чому відсіяний</th>
            </tr></thead>
            <tbody>
              {sim.candidates.map((c) => (
                <tr key={c.start_rel}
                    className={c === sim.best ? 'pg-best-row' : selRel === c.start_rel ? 'pg-sel-row' : ''}
                    onClick={() => setSelRel(c.start_rel)}>
                  <td>{c.feasible ? (c === sim.best ? '🏆' : '✓') : '✗'}</td>
                  <td><b>{c.hhmm}</b></td>
                  {isBoiler && <td>{c.heat_end_c == null ? '—' : `${c.heat_end_c.toFixed(1)}°C`}</td>}
                  {isBoiler && <td>{c.price === null ? '—' : c.price.toFixed(2)}</td>}
                  {!isBoiler && <td>{Math.round(c.tau_min ?? sim.tau_min)} хв</td>}
                  <td>{c.kwh.toFixed(2)}</td>
                  <td>{c.cost_pln === null ? '—' : c.cost_pln.toFixed(2)}</td>
                  {!isBoiler && <td className="dim">{bd(c)}</td>}
                  {isBoiler && (
                    <td className={c.temp_at_demand != null && c.temp_at_demand >= COMFORT ? 'pg-ok' : 'pg-no'}>
                      {c.temp_at_demand == null ? '—' : c.temp_at_demand.toFixed(1)}
                    </td>)}
                  {isBoiler && <td>{c.wait_h?.toFixed(1)} год</td>}
                  <td className="dim">{c.reject_reason ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* прозорість: чому саме цей слот + звідки входи + гроші */}
        {sim.best && (
          <div className="pg-why">
            <div className="card">
              <b>🧾 Що вплинуло на рішення</b>
              <ul>{sim.best.why.map((w, i) => <li key={i}>{w}</li>)}</ul>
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
      </>)}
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
      <line x1={PAD} x2={W - PAD} y1={y(COMFORT)} y2={y(COMFORT)} stroke="#c34f4f"
            strokeDasharray="6 4" strokeWidth={1.2} />
      <text x={PAD + 4} y={y(COMFORT) - 4} fontSize={11} fill="#c34f4f">
        поріг комфорту {COMFORT}°C
      </text>
      <text x={x(0)} y={H - 6} fontSize={11} fill="var(--dim)" textAnchor="middle">{cand.hhmm} старт</text>
      <text x={x(tau)} y={H - 6} fontSize={11} fill="var(--dim)" textAnchor="middle">нагрів ~{Math.round(tau)}хв</text>
      <text x={x(total)} y={H - 6} fontSize={11} fill="var(--warn)" textAnchor="end">🚿 попит</text>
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
