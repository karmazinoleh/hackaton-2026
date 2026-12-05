import { Component as ReactComponent, useState } from 'react'
import { NavLink, Route, Routes, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, attachUser, currentToken, logout, MeDto } from './api/client'
import { LiveProvider, useLive, useSim } from './api/live'
import { Pix } from './pix'
import { applyTheme, currentTheme, type Theme } from './theme'
import { englishError, englishOptimizerText, englishPrompt, englishRole, englishText } from './i18n'
import Home from './pages/Home'
import Plan from './pages/Plan'
import Room from './pages/Room'
import Devices from './pages/Devices'
import DevicePage from './pages/DevicePage'
import Sim from './pages/Sim'
import Rules from './pages/Rules'
import Habits from './pages/Habits'
import Reports from './pages/Reports'
import Access from './pages/Access'
import Calendar from './pages/Calendar'
import Moods from './pages/Moods'
import Chat from './pages/Chat'
import FridgeTest from './pages/FridgeTest'
import DevDevices from './pages/DevDevices'
import PlannerPlayground from './pages/PlannerPlayground'
import PrecheckTest from './pages/PrecheckTest'
import Login from './pages/Login'
import Stub from './pages/Stub'

// FE0 app shell: router, pixel-terminal navigation, and global notices.
// + device detail page route (/devices/:id): logged events + planned work chart.

// Error boundary навколо сторінок: падіння рендера однієї сторінки більше
// не прибирає топбар/навігацію (раніше креш роуту = порожній екран).
class RouteBoundary extends ReactComponent<
  { children: React.ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  render() {
    if (this.state.error) {
      return (
        <div className="card" style={{ borderColor: 'var(--red)' }}>
          <b style={{ color: 'var(--red)' }}>✗ This page failed to render.</b>
          <div className="dim" style={{ marginTop: 6 }}>
            {String(this.state.error?.message ?? this.state.error)}
          </div>
          <button className="btn ghost" style={{ marginTop: 10 }}
                  onClick={() => this.setState({ error: null })}>Try again</button>
        </div>
      )
    }
    return this.props.children
  }
}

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
  // R5: на вузьких екранах nav (11 табів) ховається за бургером.
  const [menuOpen, setMenuOpen] = useState(false)

  const flipTheme = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }

  const nav = useNavigate()

  const tabs: { to: string; label: string; icon: string; if?: boolean }[] = [
    { to: '/', label: 'Home', icon: 'home' },
    { to: '/plan', label: 'Floor plan', icon: 'plan' },
    { to: '/devices', label: 'Devices', icon: 'grid' },
    { to: '/rules', label: 'Rules', icon: 'rule' },
    { to: '/habits', label: 'Habits', icon: 'habit' },
    { to: '/moods', label: 'Moods', icon: 'mood' },
    { to: '/chat', label: 'Chat', icon: 'chat' },
    { to: '/calendar', label: 'Calendar', icon: 'calendar' },
    { to: '/reports', label: 'Reports', icon: 'wallet', if: me?.permissions.finance },
    { to: '/access', label: 'Access', icon: 'user', if: me?.role === 'owner' },
    { to: '/sim', label: 'Time', icon: 'clock', if: me?.permissions.sim },
  ]

  return (
    <div className="app">
      <div className="topbar">
        <h1>
          <Pix name="home" state="on" size={18} />
          AMBIENT <span className="logo-ext">// SMART HOME</span>
        </h1>
        <span className="clock dim">{sim ? String(sim.now).slice(5, 16) : '…'}</span>
        {me?.permissions.sim && <span className="badge hide-sm">×{sim?.speed ?? '—'}</span>}
        <span className={`badge${totalW ? ' watts' : ''}`}
          title="Current net power draw of the whole home: the sum of all device loads minus any battery discharge.">
          <span className="form-text">load</span> {totalW != null ? Math.round(totalW) + ' W' : '— W'}
        </span>
        {me?.permissions.sim && (
          <span className="badge hide-sm">
            LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}
          </span>
        )}
        <button className="logout" title="Toggle theme"
          onClick={flipTheme}>
          {theme === 'dark'
            ? <><Pix name="sun" state="warn" size={13} /> Light</>
            : <><Pix name="mood" state="blue" size={13} /> Dark</>}
        </button>
        <button className="burger" title="Menu"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((v) => !v)}>☰</button>
        <div className="spacer" />
        <span className="dim">
          {me ? `${englishText(me.display_name)} (${englishRole(me.role)})` : '…'}
        </span>
        {/* R12: key-сесія прив'язана до профілю — селектор користувачів приховано,
            а спроба attach на боці API все одно повертає 403 */}
        {me?.session_kind !== 'key' && (
          <select value={me?.id ?? ''} onChange={(e) => attachUser(Number(e.target.value))}>
            {(users ?? []).map((u: any) => (
              <option key={u.id} value={u.id}>{englishText(u.display_name)}</option>
            ))}
          </select>
        )}
        <button className="logout" onClick={() => { logout(); nav('/') }}>Log out</button>
      </div>

      <div className={`nav${menuOpen ? ' open' : ''}`}>
        {tabs.filter((t) => t.if !== false).map((t) => (
          <NavLink key={t.to} to={t.to} end={t.to === '/'}
            onClick={() => setMenuOpen(false)}
            className={({ isActive }) => (isActive ? 'active' : '')}>
            <Pix name={t.icon} state="text" size={14} className="pix" />
            {t.label}
          </NavLink>
        ))}
      </div>

      <GlobalBanners />

      <RouteBoundary>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/plan" element={<Plan />} />
          <Route path="/rooms/:id" element={<Room />} />
          <Route path="/devices" element={<Devices />} />
          <Route path="/devices/:id" element={<DevicePage />} />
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
          <Route path="/fridge-test" element={<FridgeTest />} />
          <Route path="/dev-devices" element={<DevDevices />} />
          <Route path="*" element={<Stub tab="?" owner="—" />} />
        </Routes>
      </RouteBoundary>

      <div className="dev-tools">
        dev:{' '}
        {me?.permissions.sim && <>
          <a href="/playground">Planner sandbox</a> ·{' '}
          <a href="/precheck">Pre-check demo</a> ·{' '}
          <a href="/fridge-test">Fridge test</a> ·{' '}
          <a href="/dev-devices">Devices console</a> ·{' '}
        </>}
        <span>Session: {me ? englishText(me.display_name) : '…'}</span>
      </div>
    </div>
  )
}

// Global notices: arbitrator quick prompts and live savings updates.
function GlobalBanners() {
  const { prompt, answerPrompt, dismissPrompt, saved, dismissSaved } = useLive()
  return (
    <>
      {prompt && (
        <div className="px-banner arb">
          <b>ARBITRATOR:</b> {englishPrompt(prompt.question)}
          <span className="grow" />
          {(prompt.options ?? []).map((o) => (
            <button key={o.value} className="btn ghost"
              onClick={() => answerPrompt(o.value)}>
              {englishText(o.label)}
            </button>
          ))}
          <button className="btn ghost" onClick={dismissPrompt}>Later</button>
        </div>
      )}
      {saved && (
        <div className="px-banner save">
          <span>💰 {englishError(englishOptimizerText(saved.explanation), 'Energy savings recorded.')}
            {saved.saved_pln != null && ` (−${saved.saved_pln} PLN)`}</span>
          <span className="grow" />
          <button className="btn ghost" onClick={dismissSaved}>✕</button>
        </div>
      )}
    </>
  )
}
