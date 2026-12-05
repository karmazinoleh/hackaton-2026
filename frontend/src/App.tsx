import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, currentUserId, setUser } from './api/client'
import Dashboard from './pages/Dashboard'
import DevicePage from './pages/DevicePage'
import PlannerPlayground from './pages/PlannerPlayground'
import PrecheckTest from './pages/PrecheckTest'
import Stub from './pages/Stub'

type Tab = 'dashboard' | 'chat' | 'habits' | 'rules' | 'reports' | 'access' | 'playground' | 'precheck'

// Оболонка фундаменту: перемикач користувача (RBAC-демо) + таби.
// Реальні сторінки — задачі Аліси (front-end), див. docs/FEATURES.md.
const OWNERS: Record<Tab, string> = {
  dashboard: 'фундамент',
  chat: 'Олег (Mode Builder) + Аліса (UI)',
  habits: 'Аліса',
  rules: 'Аліса',
  reports: 'Олег',
  access: 'Олег',
  playground: 'Олег (E1 пісочниця)',
  precheck: 'Аліса (A1b — тест пре-чеку)',
}

const LABELS: Record<Tab, string> = {
  dashboard: 'dashboard', chat: 'chat', habits: 'habits', rules: 'rules',
  reports: 'reports', access: 'access', precheck: 'pre-check (тест)',
  playground: '⚙️ sandbox',
}

export default function App() {
  const [tab, setTab] = useState<Tab>('dashboard')
  const [deviceId, setDeviceId] = useState<string | null>(null)
  const { data: users } = useQuery({ queryKey: ['users'], queryFn: () => api.get('/auth/users') })
  const { data: me } = useQuery({ queryKey: ['me', currentUserId()], queryFn: () => api.get('/auth/me') })
  const { data: sim } = useQuery({ queryKey: ['sim'], queryFn: () => api.get('/sim/time'), refetchInterval: 5000 })

  return (
    <div className="app">
      <div className="topbar">
        <h1>🏠 Ambient Smart Home</h1>
        <span className="clock dim">{sim ? String(sim.now) : '…'}</span>
        <span className="badge">
          LLM: {sim?.ai ? `${sim.ai.calls} calls` : '—'}
        </span>
        <div className="spacer" />
        <span className="dim">{me ? `${me.display_name} (${me.role})` : ''}</span>
        <select value={currentUserId()} onChange={(e) => setUser(Number(e.target.value))}>
          {(users ?? []).map((u: any) => (
            <option key={u.id} value={u.id}>{u.display_name}</option>
          ))}
        </select>
      </div>

      <div className="tabs">
        {(['dashboard', 'chat', 'habits', 'rules', 'reports', 'access', 'playground', 'precheck'] as Tab[]).map((t) => (
          <button key={t} className={tab === t ? 'active' : ''} onClick={() => { setDeviceId(null); setTab(t) }}>
            {LABELS[t]}
          </button>
        ))}
      </div>

      {deviceId ? <DevicePage deviceId={deviceId} onBack={() => setDeviceId(null)} /> :
        tab === 'dashboard' ? <Dashboard onOpen={setDeviceId} /> :
        tab === 'playground' ? <PlannerPlayground /> :
        tab === 'precheck' ? <PrecheckTest /> :
        <Stub tab={tab} owner={OWNERS[tab]} />}
    </div>
  )
}
