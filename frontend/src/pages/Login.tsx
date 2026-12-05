import { useState } from 'react'
import { api, setToken } from '../api/client'
import { englishError } from '../i18n'

// E3: вхід демо-оператора (без реєстрації). Успіх -> токен у localStorage,
// App перемальовується у застосунок, підключений до демо-дому.
// R12: другий режим — вхід за УНІКАЛЬНИМ КЛЮЧЕМ доступу (AHK-…), виданим
// власником у Access: вставив ключ -> одразу у своєму профілі, без селектора.

type Mode = 'operator' | 'key'

export default function Login({ onLogin }: { onLogin: () => void }) {
  const [mode, setMode] = useState<Mode>('operator')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [accessKey, setAccessKey] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const humanError = (err: any) => {
    const detail = err?.data?.detail
    return typeof detail === 'string'
      ? englishError(detail.replace(/^ACCESS_DENIED:\s*/, ''), 'Invalid username or password.')
      : 'Unable to log in. Please try again.'
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const body = mode === 'key'
        ? { key: accessKey.trim() }
        : { username, password }
      const d = await api.post('/auth/login', body)
      setToken(d.token)
      onLogin()
    } catch (err: any) {
      setError(humanError(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <form className="login" onSubmit={submit}>
        <h1>🏠 Ambient Smart Home</h1>
        {mode === 'operator'
          ? <p className="dim">Operator sign-in. Demo accounts are available after login.</p>
          : <p className="dim">Paste the access key you were given to enter your own profile
            directly — no account switching.</p>}

        <div className="row" style={{ gap: 6, marginBottom: 10 }}>
          <button type="button" className={`btn tiny ${mode === 'operator' ? '' : 'ghost'}`}
            onClick={() => { setMode('operator'); setError(null) }}>
            Username &amp; password
          </button>
          <button type="button" className={`btn tiny ${mode === 'key' ? '' : 'ghost'}`}
            onClick={() => { setMode('key'); setError(null) }}>
            Access key
          </button>
        </div>

        {mode === 'operator' && (
          <>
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
          </>
        )}
        {mode === 'key' && (
          <input
            autoFocus
            placeholder="AHK-…"
            value={accessKey}
            onChange={(e) => setAccessKey(e.target.value)}
            autoComplete="off"
            spellCheck={false}
          />
        )}

        {error && <div className="login-error">{error}</div>}
        <button type="submit"
          disabled={busy || (mode === 'operator'
            ? !username || !password
            : !accessKey.trim())}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
