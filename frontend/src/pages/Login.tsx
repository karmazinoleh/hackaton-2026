import { useState } from 'react'
import { api, setToken } from '../api/client'
import { englishError } from '../i18n'

// E3: вхід демо-оператора (без реєстрації). Успіх -> токен у localStorage,
// App перемальовується у застосунок, підключений до демо-дому.
export default function Login({ onLogin }: { onLogin: () => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const d = await api.post('/auth/login', { username, password })
      setToken(d.token)
      onLogin()
    } catch (err: any) {
      const detail = err?.data?.detail
      setError(typeof detail === 'string'
        ? englishError(detail.replace(/^ACCESS_DENIED:\s*/, ''), 'Invalid username or password.')
        : 'Unable to log in. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <form className="login" onSubmit={submit}>
        <h1>🏠 Ambient Smart Home</h1>
        <p className="dim">Operator sign-in. Demo accounts are available after login.</p>
        <input
          autoFocus
          placeholder="Username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
        />
        <input
          type="password"
          placeholder="Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
        />
        {error && <div className="login-error">{error}</div>}
        <button type="submit" disabled={busy || !username || !password}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
