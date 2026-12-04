import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, attachUser, currentToken, logout } from './api/client'
import Dashboard from './pages/Dashboard'
import Moods from './pages/Moods'
import PlannerPlayground from './pages/PlannerPlayground'
import PrecheckTest from './pages/PrecheckTest'
import Login from './pages/Login'
import Chat from './pages/Chat'
import Stub from './pages/Stub'

type Tab = 'dashboard' | 'moods' | 'chat' | 'habits' | 'rules' | 'reports' | 'access' | 'playground' | 'precheck'

// Оболонка фундаменту: E3-login (admin) -> перемикач акаунтів (attach) + таби.
// Реальні сторінки — задачі Аліси (front-end), див. docs/FEATURES.md.
const OWNERS: Record<Tab, string> = {
  dashboard: 'фундамент',
  moods: 'Аліса (A6 — тест настроїв)',
  chat: 'Олег (Mode Builder) + Аліса (UI)',
  habits: 'Аліса',
  rules: 'Аліса',
  reports: 'Олег',
  access: 'Олег',
  playground: 'Олег (E1 пісочниця)',
  precheck: 'Аліса (A1b — тест пре-чеку)',
}

const LABELS: Record<Tab, string> = {
  dashboard: 'dashboard', moods: 'настрої (тест)', chat: 'chat', habits: 'habits',
  rules: 'rules', reports: 'reports', access: 'access', precheck: 'pre-check (тест)',
  playground: '⚙️ sandbox',
}

export default function App() {
  const [authed, setAuthed] = useState<boolean>(!!currentToken())
  const [tab, setTab] = useState<Tab>('dashboard')
  const { data: users } = useQuery({ queryKey: ['users'], queryFn: () => api.get('/auth/users'), enabled: authed })
  const { data: me } = useQuery({ queryKey: ['me'], queryFn: () => api.get('/auth/me'), enabled: authed })
  const { data: sim } = useQuery({ queryKey: ['sim'], queryFn: () => api.get('/sim/time'), refetchInterval: 5000, enabled: authed })

  if (!authed) return <Login onLogin={() => setAuthed(true)} />

  return (
    <div className="app">
      <div className="topbar">
        <h1>🏠 Ambient Smart Home</h1>
        <span className="clock dim">{sim ? String(sim.now) : '…'}</span>
        <span className="badge">
          LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}
        </span>
        <div className="spacer" />
        <span className="dim">
          {me ? `акаунт: ${me.display_name} (${me.role})` : '…'}
        </span>
        <select value={me?.id ?? ''} onChange={(e) => attachUser(Number(e.target.value))}>
          {(users ?? []).map((u: any) => (
            <option key={u.id} value={u.id}>{u.display_name}</option>
          ))}
        </select>
        <button className="logout" onClick={logout}>Вийти</button>
      </div>

      <div className="tabs">
        {(['dashboard', 'moods', 'chat', 'habits', 'rules', 'reports', 'access', 'playground', 'precheck'] as Tab[]).map((t) => (
          <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>
            {LABELS[t]}
          </button>
        ))}
      </div>

      {tab === 'dashboard' ? <Dashboard /> :
        tab === 'moods' ? <Moods /> :
        tab === 'chat' ? <Chat /> :
        tab === 'playground' ? <PlannerPlayground /> :
        tab === 'precheck' ? <PrecheckTest /> :
        <Stub tab={tab} owner={OWNERS[tab]} />}
    </div>
  )
}
