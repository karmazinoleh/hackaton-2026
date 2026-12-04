import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { useRooms, useSim, useLive } from '../api/live'
import { deviceIsOn } from '../components/DeviceCard'
import { Pix } from '../pix'

// ── HOME-ХАБ (FE1) ────────────────────────────────────────────────
// Стартова сторінка у стилі buildfetch-hero: вибір «план квартири»
// або «панель девайсів» + live-стрічка дому.

export default function Home() {
  const { data: roomsSnap } = useRooms()
  const { data: sim } = useSim()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: moods } = useQuery<any[]>({ queryKey: ['moods'], queryFn: () => api.get('/moods') })
  const { totalW, saved } = useLive()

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
          детерміноване ядро · LLM на краях · віртуальний час ×{sim?.speed ?? '—'}
        </div>
      </div>

      <div className="home-tiles">
        <Link to="/plan" className="home-tile">
          <div className="t-head">
            <Pix name="plan" state="blue" size={22} />
            <b>ПЛАН КВАРТИРИ</b>
          </div>
          <MiniPlan rooms={rooms} />
          <div className="t-sub" style={{ marginTop: 10 }}>
            план з розміщеними девайсами · клікни кімнату — керуй нею
          </div>
        </Link>

        <Link to="/devices" className="home-tile">
          <div className="t-head">
            <Pix name="grid" state="on" size={22} />
            <b>ПАНЕЛЬ ДЕВАЙСІВ</b>
          </div>
          <div className="t-sub" style={{ fontSize: 20, color: 'var(--text)' }}>
            <span className="on">{onCount}</span> / {devs.length}
            <span className="dim" style={{ fontSize: 13 }}> працюють зараз</span>
          </div>
          <div className="t-sub" style={{ marginTop: 10 }}>
            всі девайси одним списком · фільтри кімната/тип/стан
          </div>
        </Link>
      </div>

      <div className="home-strip">
        <span className="strip-item">
          <Pix name="clock" state="text" size={14} />
          {sim ? String(sim.now).slice(5, 16) : '…'}
        </span>
        <span className="strip-item">
          <Pix name="energy" state={totalW ? 'on' : 'off'} size={14} />
          <span className={totalW ? 'watts' : 'dim'}>
            {totalW != null ? Math.round(totalW) + ' Вт' : '… Вт'}
          </span>
        </span>
        <span className="strip-item">
          <Pix name="presence" state={atHome ? 'on' : 'off'} size={14} />
          {atHome ? 'хтось вдома' : 'дім порожній'}
        </span>
        {activeMood && (
          <span className="strip-item">
            <Pix name="mood" state="blue" size={14} />
            настрій: {activeMood.icon} {activeMood.name}
          </span>
        )}
        {saved && (
          <span className="strip-item" style={{ borderColor: 'var(--green)' }}>
            💰 {saved.explanation}
          </span>
        )}
      </div>

      <div className="sec-title">══════ <b>МОДУЛІ</b> ══════</div>
      <div className="home-modules">
        <Link to="/chat" className="home-module">
          <Pix name="chat" state="text" size={18} />
          <span className="grow">Чат-асистент</span>
          <span className="cnt">керування голосом/текстом</span>
        </Link>
        <Link to="/moods" className="home-module">
          <Pix name="mood" state="text" size={18} />
          <span className="grow">Настрої дому</span>
          <span className="cnt">{(moods ?? []).length} пресетів</span>
        </Link>
        <Link to="/rules" className="home-module">
          <Pix name="rule" state="text" size={18} />
          <span className="grow">Правила</span>
          <span className="cnt">{me?.permissions?.rules ? 'керування' : 'лише читання'}</span>
        </Link>
        <Link to="/habits" className="home-module">
          <Pix name="habit" state="text" size={18} />
          <span className="grow">Звича-майнер</span>
          <span className="cnt">підсумки дня</span>
        </Link>
        {me?.permissions?.finance && (
          <Link to="/reports" className="home-module">
            <Pix name="wallet" state="text" size={18} />
            <span className="grow">Економіка</span>
            <span className="cnt">звіти + бенчмарк планів</span>
          </Link>
        )}
        <Link to="/sim" className="home-module">
          <Pix name="clock" state="text" size={18} />
          <span className="grow">Time Machine</span>
          <span className="cnt">віртуальний час</span>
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
