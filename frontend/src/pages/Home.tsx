import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { useRooms, useSim, useLive } from '../api/live'
import { deviceIsOn } from '../components/DeviceCard'
import { Pix } from '../pix'
import { englishError, englishOptimizerText, englishText } from '../i18n'

// ── HOME-ХАБ (FE1) ────────────────────────────────────────────────
// Стартова сторінка у стилі buildfetch-hero: вибір «план квартири»
// або «панель девайсів» + live-стрічка дому.

export default function Home() {
  const { data: roomsSnap } = useRooms()
  const { data: sim } = useSim()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: moods } = useQuery<any[]>({ queryKey: ['moods'], queryFn: () => api.get('/moods') })
  const { data: savingsSummary } = useQuery<any>({
    queryKey: ['savings-summary'],
    queryFn: () => api.get('/savings/summary'),
    enabled: !!me?.permissions?.finance, // RBAC: як savings — тільки finance
  })
  const { totalW, saved, weekSavings } = useLive()

  // WS-подія savings несе свіжий агрегат — показуємо її, доки не прийде refetch
  const tot = weekSavings ?? savingsSummary
  // остання подія зі стрічки: свіжа з WS (якщо є) поверх кешованих
  const events = [
    ...(saved ? [{ ts: (saved as any).at, what: saved.explanation,
                   saved_pln: saved.saved_pln }] : []),
    ...(savingsSummary?.events ?? []),
  ].slice(0, 5)

  const rooms = roomsSnap?.rooms ?? []
  const devs = rooms.flatMap((r) => r.devices.map((d) => ({ dev: d, room: r })))
  const onCount = devs.filter(({ dev }) => deviceIsOn(dev)).length
  const presence = devs.find(({ dev }) => dev.type === 'presence_sensor')?.dev
  const atHome = (presence?.state as any)?.presence === 'home'
  const activeMood = (moods ?? []).find((m) => m.is_active)

  return (
    <div>
      <div className="home-hero">
        <h1>AMBIENT <span className="logo-sub">//</span> SMART HOME</h1>
        <div className="sub">
          Deterministic core · LLM at the edges · virtual time ×{sim?.speed ?? '—'}
        </div>
      </div>

      {me?.permissions?.finance && tot && (
        <Link to="/reports" className="savings-card">
          <div className="t-head" style={{ marginBottom: 6 }}>
            <Pix name="wallet" state="on" size={20} />
            <b>SAVED THIS WEEK</b>
            <span className="grow" />
            <span className="t-sub">
              {tot.data_days < 30
                ? `30-day outlook · based on ${tot.data_days} day${tot.data_days === 1 ? '' : 's'} of data`
                : '30-day outlook'}
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 16, flexWrap: 'wrap' }}>
            <span className="big">−{tot.week_pln ?? 0} PLN</span>
            <span className="t-sub">today <b style={{ color: 'var(--green)' }}>−{tot.today_pln ?? 0} PLN</b></span>
            <span className="t-sub">≈ {tot.month_projection_pln ?? 0} PLN / 30 days</span>
          </div>
          <div style={{ marginTop: 10 }}>
            {events.map((e, i) => (
              <div key={i} className="ev">
                <span>{e.ts ? String(e.ts).slice(5, 16) : 'just now'}</span>
                <span className="grow">{englishError(englishOptimizerText(String(e.what ?? '')), 'Energy savings')}</span>
                {e.saved_pln != null && <b>−{e.saved_pln} PLN</b>}
              </div>
            ))}
          </div>
        </Link>
      )}

      <div className="home-tiles">
        <Link to="/plan" className="home-tile">
          <div className="t-head">
            <Pix name="plan" state="blue" size={22} />
            <b>FLOOR PLAN</b>
          </div>
          <MiniPlan rooms={rooms} />
          <div className="t-sub" style={{ marginTop: 10 }}>
            Mapped devices · click a room to control it
          </div>
        </Link>

        <Link to="/devices" className="home-tile">
          <div className="t-head">
            <Pix name="grid" state="on" size={22} />
            <b>DEVICE DASHBOARD</b>
          </div>
          <div className="t-sub" style={{ fontSize: 20, color: 'var(--text)' }}>
            <span className="on">{onCount}</span> / {devs.length}
            <span className="dim" style={{ fontSize: 13 }}> online now</span>
          </div>
          <div className="t-sub" style={{ marginTop: 10 }}>
            All devices in one list · filter by room, type, or status
          </div>
        </Link>
      </div>

      <div className="home-strip">
        <span className="strip-item">
          <Pix name="clock" state="text" size={14} />
          {sim ? String(sim.now).slice(5, 16) : '…'}
        </span>
        <span className="strip-item"
          title="Current net power draw of the whole home: the sum of all device loads minus any battery discharge.">
          <Pix name="energy" state={totalW ? 'on' : 'off'} size={14} />
          <span className="form-text">Home load:</span>
          <span className={totalW ? 'watts' : 'dim'}>
            {totalW != null ? Math.round(totalW) + ' W' : '… W'}
          </span>
        </span>
        <span className="strip-item">
          <Pix name="presence" state={atHome ? 'on' : 'off'} size={14} />
          {atHome ? 'Someone is home' : 'Home is empty'}
        </span>
        {activeMood && (
          <span className="strip-item">
            <Pix name="mood" state="blue" size={14} />
            Mood: {activeMood.icon} {englishText(activeMood.name)}
          </span>
        )}
        {saved && (
          <span className="strip-item" style={{ borderColor: 'var(--green)' }}>
            💰 {englishError(englishOptimizerText(saved.explanation), 'Energy savings recorded.')}
          </span>
        )}
      </div>

      <div className="sec-title">══════ <b>MODULES</b> ══════</div>
      <div className="home-modules">
        <Link to="/chat" className="home-module">
          <Pix name="chat" state="text" size={18} />
          <span className="grow">Chat assistant</span>
          <span className="cnt">Voice and text control</span>
        </Link>
        <Link to="/moods" className="home-module">
          <Pix name="mood" state="text" size={18} />
          <span className="grow">Home moods</span>
          <span className="cnt">{(moods ?? []).length} presets</span>
        </Link>
        <Link to="/rules" className="home-module">
          <Pix name="rule" state="text" size={18} />
          <span className="grow">Rules</span>
          <span className="cnt">{me?.permissions?.rules ? 'Manage' : 'Read only'}</span>
        </Link>
        <Link to="/habits" className="home-module">
          <Pix name="habit" state="text" size={18} />
          <span className="grow">Habit miner</span>
          <span className="cnt">Daily summaries</span>
        </Link>
        {me?.permissions?.finance && (
          <Link to="/reports" className="home-module">
            <Pix name="wallet" state="text" size={18} />
            <span className="grow">Economy</span>
            <span className="cnt">Reports + plan benchmark</span>
          </Link>
        )}
        <Link to="/sim" className="home-module">
          <Pix name="clock" state="text" size={18} />
          <span className="grow">Time Machine</span>
          <span className="cnt">Virtual time</span>
        </Link>
      </div>
    </div>
  )
}

// міні-превʼю плану для плитки (ті самі plan_rect з БД, 3px/клітинку)
function MiniPlan({ rooms }: { rooms: { id: number; name: string;
  plan_rect?: { x: number; y: number; w: number; h: number } | null }[] }) {
  const c = 3
  return (
    <svg width={16 * c} height={12 * c} viewBox={`0 0 ${16 * c} ${12 * c}`}
      shapeRendering="crispEdges" style={{ display: 'block' }}>
      <rect width="100%" height="100%" fill="var(--bg)" />
      {rooms.filter((r) => r.plan_rect).map((r) => {
        const p = r.plan_rect!
        return <rect key={r.id} x={p.x * c} y={p.y * c} width={p.w * c} height={p.h * c}
          fill="#1a2233" stroke="var(--line)" />
      })}
    </svg>
  )
}
