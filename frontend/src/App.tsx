import { useState } from 'react'
import { NavLink, Route, Routes, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, attachUser, currentToken, logout, MeDto } from './api/client'
import { LiveProvider, useLive, useSim } from './api/live'
import { Pix } from './pix'
import { applyTheme, currentTheme, type Theme } from './theme'
import Home from './pages/Home'
import Plan from './pages/Plan'
import Room from './pages/Room'
import Devices from './pages/Devices'
import Sim from './pages/Sim'
import Rules from './pages/Rules'
import Habits from './pages/Habits'
import Reports from './pages/Reports'
import Access from './pages/Access'
import Calendar from './pages/Calendar'
import Moods from './pages/Moods'
import Chat from './pages/Chat'
import PlannerPlayground from './pages/PlannerPlayground'
import PrecheckTest from './pages/PrecheckTest'
import Login from './pages/Login'
import Stub from './pages/Stub'

// Оболонка FE0: router + pixel-terminal topbar/nav + глобальні банери
// (арбітр «в один клік», тости економії). Таби RBAC-видимі: «звіти» —
// лише з module:finance, «доступ» — лише Owner.

export default function App() {
  const [authed, setAuthed] = useState<boolean>(!!currentToken())
  if (!authed) return <Login onLogin={() => setAuthed(true)} />
  return (
    <LiveProvider>
      <Shell />
    </LiveProvider>
  )
}

function Shell() {
  const { data: users } = useQuery<any[]>({ queryKey: ['users'], queryFn: () => api.get('/auth/users') })
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: sim } = useSim()
  const { totalW } = useLive()
  const [theme, setTheme] = useState<Theme>(currentTheme())

  const flipTheme = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }

  const nav = useNavigate()

  const tabs: { to: string; label: string; icon: string; if?: boolean }[] = [
    { to: '/', label: 'дім', icon: 'home' },
    { to: '/plan', label: 'план', icon: 'plan' },
    { to: '/devices', label: 'девайси', icon: 'grid' },
    { to: '/rules', label: 'правила', icon: 'rule' },
    { to: '/habits', label: 'звича', icon: 'habit' },
    { to: '/moods', label: 'настрої', icon: 'mood' },
    { to: '/chat', label: 'чат', icon: 'chat' },
    { to: '/calendar', label: 'календар', icon: 'calendar' },
    { to: '/reports', label: 'звіти', icon: 'wallet', if: me?.permissions.finance },
    { to: '/access', label: 'доступ', icon: 'user', if: me?.role === 'owner' },
    { to: '/sim', label: 'час', icon: 'clock' },
  ]

  return (
    <div className="app">
      <div className="topbar">
        <h1>
          <Pix name="home" state="on" size={18} />
          AMBIENT <span className="logo-sub">//</span> SMART HOME
        </h1>
        <span className="clock dim">{sim ? String(sim.now).slice(5, 16) : '…'}</span>
        <span className="badge">×{sim?.speed ?? '—'}</span>
        <span className={`badge${totalW ? ' watts' : ''}`}>
          {totalW != null ? Math.round(totalW) + ' Вт' : '— Вт'}
        </span>
        <span className="badge">
          LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}
        </span>
        <button className="logout" title="перемкнути тему"
          onClick={flipTheme}>
          {theme === 'dark'
            ? <><Pix name="sun" state="warn" size={13} /> світла</>
            : <><Pix name="mood" state="blue" size={13} /> темна</>}
        </button>
        <div className="spacer" />
        <span className="dim">
          {me ? `${me.display_name} (${me.role})` : '…'}
        </span>
        <select value={me?.id ?? ''} onChange={(e) => attachUser(Number(e.target.value))}>
          {(users ?? []).map((u: any) => (
            <option key={u.id} value={u.id}>{u.display_name}</option>
          ))}
        </select>
        <button className="logout" onClick={() => { logout(); nav('/') }}>Вийти</button>
      </div>

      <div className="nav">
        {tabs.filter((t) => t.if !== false).map((t) => (
          <NavLink key={t.to} to={t.to} end={t.to === '/'}
            className={({ isActive }) => (isActive ? 'active' : '')}>
            <Pix name={t.icon} state="text" size={14} className="pix" />
            {t.label}
          </NavLink>
        ))}
      </div>

      <GlobalBanners />

      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/plan" element={<Plan />} />
        <Route path="/rooms/:id" element={<Room />} />
        <Route path="/devices" element={<Devices />} />
        <Route path="/rules" element={<Rules />} />
        <Route path="/habits" element={<Habits />} />
        <Route path="/moods" element={<Moods />} />
        <Route path="/chat" element={<Chat />} />
        <Route path="/sim" element={<Sim />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/access" element={<Access />} />
        <Route path="/calendar" element={<Calendar />} />
        <Route path="/playground" element={<PlannerPlayground />} />
        <Route path="/precheck" element={<PrecheckTest />} />
        <Route path="*" element={<Stub tab="?" owner="—" />} />
      </Routes>

      <div className="dev-tools">
        dev: <a href="/playground">пісочниця планувальника</a> ·{' '}
        <a href="/precheck">тест пре-чеку</a> ·{' '}
        <span>сесія: {me ? me.display_name : '…'}</span>
      </div>
    </div>
  )
}

// глобальні банери: sticky-арбітр (quick_prompts «в один клік») і
// тости економії (savings_log через WS)
function GlobalBanners() {
  const { prompt, answerPrompt, dismissPrompt, saved, dismissSaved } = useLive()
  return (
    <>
      {prompt && (
        <div className="px-banner arb">
          <b>АРБІТР:</b> {String(prompt.question)}
          <span className="grow" />
          {(prompt.options ?? []).map((o) => (
            <button key={o.value} className="btn ghost"
              onClick={() => answerPrompt(o.value)}>
              {o.label}
            </button>
          ))}
          <button className="btn ghost" onClick={dismissPrompt}>пізніше</button>
        </div>
      )}
      {saved && (
        <div className="px-banner save">
          <span>💰 {saved.explanation}
            {saved.saved_pln != null && ` (−${saved.saved_pln} PLN)`}</span>
          <span className="grow" />
          <button className="btn ghost" onClick={dismissSaved}>✕</button>
        </div>
      )}
    </>
  )
}
