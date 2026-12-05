import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { QRCodeSVG } from 'qrcode.react'
import { api, MeDto, roomEn } from '../api/client'
import { useSim } from '../api/live'
import { Pix } from '../pix'
import { englishError, englishRole, englishText, apiErrorText } from '../i18n'

// ── ДОСТУП (E3 + R12 + N3) ────────────────────────────────────────
// Матриця прав для Owner: чекбокси grantів (PATCH /auth/permissions)
// і пресети ролей (POST /auth/preset) — дія без рестарту, перевіряється
// одразу в API і чаті. Default deny; '*'-рядок Owner — недоторканний.
// R12: створення ПРОФІЛІВ (імʼя + пресет, опційний пароль) — разом із
// профілем генерується унікальний КЛЮЧ доступу, який показується ОДИН
// РАЗ (потім у БД лише хеш) + список ключів із ревокацією одним кліком.
// N3 (#32): ключ може мати ВІКНО ДІЇ у віртуальному часі («дійсний лише
// сьогодні з 14:00 до 17:00») — QR + одноразова картка, після вікна ключ
// самознищується (сесія вмирає), власник бачить каундаун і може відкликати.

type MatrixUser = {
  id: number; display_name: string; role: string
  grants: { resource: string; actions: string[] }[]
}

type KeyRow = {
  id: number; user_id: number; user: string; role: string
  key_hint: string; created_at: string | null; revoked_at: string | null
  active_sessions: number
  // N3: вікно дії (віртуальний час) + статус для UI
  valid_from: string | null; valid_until: string | null
  expired_at: string | null; status?: string; seconds_left?: number | null
}

// Каундаун до самознищення/старту вікна: база — віртуальний час дому
// (sim.now, WS tick щохвилини), між тіками інтерполяція реальними секундами.
function CountLeft({ until, simNowMs, prefix }: { until: string; simNowMs: number; prefix: string }) {
  const [, force] = useState(0)
  const anchorRef = useRef<{ ms: number; at: number }>({ ms: simNowMs, at: Date.now() })
  if (anchorRef.current.ms !== simNowMs) anchorRef.current = { ms: simNowMs, at: Date.now() }
  useEffect(() => {
    const t = setInterval(() => force((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [])
  const left = Date.parse(until) - (anchorRef.current.ms + (Date.now() - anchorRef.current.at))
  if (left <= 0) return <span className="dim">—</span>
  const h = Math.floor(left / 3600000)
  const m = Math.floor((left % 3600000) / 60000)
  const s = Math.floor((left % 60000) / 1000)
  return <span>{prefix} {h}:{String(m).padStart(2, '0')}:{String(s).padStart(2, '0')}</span>
}

export default function Access() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: mx, refetch } = useQuery<any>({ queryKey: ['matrix'], queryFn: () => api.get('/auth/matrix') })
  const { data: keyList, refetch: refetchKeys } = useQuery<any>({ queryKey: ['keys'], queryFn: () => api.get('/auth/keys') })
  const { data: sim } = useSim()   // віртуальний час для каундаунів (WS tick)
  const [note, setNote] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // помилка валідації форми створення — показуємо ПРЯМО в картці CREATE PROFILE
  const [formErr, setFormErr] = useState<string | null>(null)

  // R12: форма створення профілю
  const [createOpen, setCreateOpen] = useState(false)
  const [pName, setPName] = useState('')
  const [pRole, setPRole] = useState('guest')
  const [pPassword, setPPassword] = useState('')
  // N3: вікно дії ключа (віртуальний час) — окремі дати початку й кінця
  // (можна через північ: сьогодні 22:00 → завтра 06:00)
  const [pWindow, setPWindow] = useState(false)
  const [pDate, setPDate] = useState('')
  const [pFrom, setPFrom] = useState('')
  const [pDate2, setPDate2] = useState('')
  const [pUntil, setPUntil] = useState('')
  const [issuedKey, setIssuedKey] = useState<{ name: string; key: string; window?: string } | null>(null)
  const [copied, setCopied] = useState(false)

  const simNowMs = sim?.now ? Date.parse(sim.now) : null

  if (me && me.role !== 'owner') return (
    <div>
      <div className="sec-title">══════ <b>ACCESS</b> ══════</div>
      <div className="deny-screen">
        <Pix name="warning" state="red" size={22} />
        <div>
          <b>OWNER ONLY</b>
          <div className="dim" style={{ color: 'var(--dim)' }}>
            The permissions matrix is available to the home owner only. Current account: {englishText(me.display_name)}.
          </div>
        </div>
      </div>
    </div>
  )

  const resources: { resource: string; label: string; kind: string }[] = mx?.resources ?? []
  const actions: string[] = mx?.actions ?? []

  const toggle = async (u: MatrixUser, resource: string, action: string) => {
    setBusy(true); setNote(null); setErr(null)
    const row = u.grants.find((g) => g.resource === resource)
    const has = row?.actions?.includes(action)
    const next = has ? (row?.actions ?? []).filter((a) => a !== action)
      : [...(row?.actions ?? []), action]
    try {
      const r = await api.patch('/auth/permissions',
        { user_id: u.id, resource, actions: next })
      setNote(`✓ ${englishText(u.display_name)}: ${resource} = [${next.join(', ') || '—'}] —
effective immediately (finance access: ${(r as any).permissions?.finance})`)
      refetch()
    } catch (e: any) {
      setErr('✗ ' + apiErrorText(e, 'Unable to update permissions.'))
    } finally { setBusy(false) }
  }

  const applyPreset = async (u: MatrixUser, role: string) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      await api.post('/auth/preset', { user_id: u.id, role })
      setNote(`✓ ${englishText(u.display_name)} → ${englishRole(role)} preset applied (all grants replaced).`)
      refetch()
    } catch (e: any) {
      setErr('✗ ' + apiErrorText(e, 'Unable to apply this role preset.'))
    } finally { setBusy(false) }
  }

  const deleteProfile = async (u: MatrixUser) => {
    if (!window.confirm(`Delete profile “${englishText(u.display_name)}”? Its sessions and access keys die with it.`)) return
    setBusy(true); setNote(null); setErr(null)
    try {
      await api.del(`/auth/users/${u.id}`)
      setNote(`✓ Profile “${englishText(u.display_name)}” deleted (sessions closed).`)
      refetch(); refetchKeys()
    } catch (e: any) {
      setErr('✗ ' + englishError(e?.data?.detail ?? e?.message, 'Unable to delete this profile.'))
    } finally { setBusy(false) }
  }

  const createProfile = async () => {
    setBusy(true); setNote(null); setErr(null); setFormErr(null); setCopied(false)
    try {
      const dateTo = pDate2 || pDate
      const body: Record<string, unknown> = {
        display_name: pName.trim(),
        role: pRole,
        ...(pPassword ? { password: pPassword } : {}),
      }
      if (pWindow && pDate && pFrom && pUntil) {
        body.valid_from = `${pDate}T${pFrom}`
        body.valid_until = `${dateTo}T${pUntil}`
      }
      const d: any = await api.post('/auth/users', body)
      // Ключ видно ОДИН РАЗ — далі в БД лише хеш (ревокація з Access).
      const windowTxt = pWindow && pDate && pFrom && pUntil
        ? `${pDate} ${pFrom} → ${dateTo} ${pUntil} (home time)` : undefined
      setIssuedKey({ name: d.user.display_name, key: d.access_key, window: windowTxt })
      setPName(''); setPRole('guest'); setPPassword(''); setCreateOpen(false)
      setPWindow(false); setPDate(''); setPFrom(''); setPDate2(''); setPUntil('')
      refetch(); refetchKeys()
    } catch (e: any) {
      setFormErr('✗ ' + apiErrorText(e, 'Unable to create this profile.'))
    } finally { setBusy(false) }
  }

  const revokeKey = async (k: KeyRow) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      const r: any = await api.post('/auth/keys/revoke', { key_id: k.id })
      setNote(`✓ Access key of “${englishText(k.user)}” revoked (${r.sessions_closed} session${r.sessions_closed === 1 ? '' : 's'} closed).`)
      refetchKeys()
    } catch (e: any) {
      setErr('✗ ' + englishError(e?.data?.detail ?? e?.message, 'Unable to revoke this key.'))
    } finally { setBusy(false) }
  }

  const grantOf = (u: MatrixUser, resource: string): string[] =>
    u.grants.find((g) => g.resource === resource)?.actions ?? []
  const starRow = (u: MatrixUser) => u.grants.find((g) => g.resource === '*')

  return (
    <div>
      <div className="sec-title">══════ <b>CREATE PROFILE</b> ══════
        <span style={{ float: 'right' }}>
          {!createOpen && (
            <button className="btn tiny" disabled={busy}
              onClick={() => { setCreateOpen(true); setNote(null); setErr(null); setFormErr(null) }}>
              + New profile
            </button>)}
        </span>
      </div>

      {createOpen && (
        <div className="card" style={{ margin: '10px 0', padding: 12 }}>
          <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input placeholder="Profile name (e.g. “Flower waterer”)"
              value={pName} onChange={(e) => setPName(e.target.value)}
              style={{ minWidth: 220 }} />
            <select value={pRole} onChange={(e) => setPRole(e.target.value)}>
              {(mx?.presets ?? []).map((p: string) => (
                <option key={p} value={p}>{englishRole(p)}</option>))}
            </select>
            <input placeholder="Password (optional)" type="password"
              value={pPassword} onChange={(e) => setPPassword(e.target.value)}
              autoComplete="new-password" style={{ minWidth: 180 }} />
            <button className="btn tiny" disabled={busy || !pName.trim()}
              onClick={createProfile}>
              {busy ? 'Creating…' : 'Create'}
            </button>
            <button className="btn ghost tiny" disabled={busy} onClick={() => setCreateOpen(false)}>
              Cancel
            </button>
          </div>
          <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center', marginTop: 8 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input type="checkbox" checked={pWindow}
                onChange={(e) => {
                  setPWindow(e.target.checked)
                  if (e.target.checked && sim?.now) {
                    const today = String(sim.now).slice(0, 10)
                    if (!pDate) setPDate(today)
                    if (!pDate2) setPDate2(today)
                  }
                }} />
              <span className="dim">Time-limited key (self-destructs)</span>
            </label>
            {pWindow && (
              <>
                <input type="date" value={pDate} title="Start date (home time)"
                  onChange={(e) => setPDate(e.target.value)} />
                <input type="time" value={pFrom} title="Start time (home time)"
                  onChange={(e) => setPFrom(e.target.value)} />
                <span className="dim">→</span>
                <input type="date" value={pDate2} title="End date (home time)"
                  onChange={(e) => setPDate2(e.target.value)} />
                <input type="time" value={pUntil} title="End time (home time)"
                  onChange={(e) => setPUntil(e.target.value)} />
              </>
            )}
          </div>
          <div className="dim" style={{ fontSize: 12, marginTop: 8 }}>
            A unique access key is generated with the profile and shown once (QR + text) — share it
            instead of the password, or use both. Grants start from the preset and can be
            fine-tuned in the matrix below.
            {pWindow && <> A <b>time-limited</b> key works only inside its window in home
            (virtual) time — e.g. “cleaning Tuesday 14:00–17:00” or overnight
            “22:00 → next day 06:00” (pick a separate end date): before it is “not
            active yet”, after it self-destructs and its session dies.</>}
          </div>
          {formErr && <div className="err-list" style={{ marginTop: 8 }}>{formErr}</div>}
        </div>
      )}

      {/* Ключ ОДИН РАЗ: поки модалку не закрито — скопіювати й передати людині */}
      {issuedKey && (
        <div className="card" style={{ margin: '10px 0', padding: 12, borderColor: 'var(--ok, var(--txt))' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Pix name="user" state="on" size={16} />
            <b>KEY ISSUED — {englishText(issuedKey.name)}</b>
          </div>
          {issuedKey.window && (
            <div className="tag mandatory" style={{ display: 'inline-block', margin: '8px 0 0' }}>
              ⏳ Valid only: {issuedKey.window} — then it self-destructs
            </div>
          )}
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
            <div style={{ background: '#fff', padding: 6, borderRadius: 4, flexShrink: 0 }}>
              <QRCodeSVG value={issuedKey.key} size={96} marginSize={0} />
            </div>
            <div style={{ minWidth: 0 }}>
              <div className="dim" style={{ fontSize: 12, margin: '6px 0' }}>
                This key is shown only once. Scan the QR (or copy) and share it with this person —
                they paste it on the login page to enter their own profile directly.
              </div>
              <code className="tag origin" style={{ fontSize: 14, wordBreak: 'break-all' }}>
                {issuedKey.key}
              </code>
              <div className="row" style={{ gap: 8, marginTop: 8 }}>
                <button className="btn tiny" onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(issuedKey.key)
                    setCopied(true)
                  } catch { setCopied(false) }
                }}>
                  {copied ? '✓ Copied' : 'Copy key'}
                </button>
                <button className="btn ghost tiny" onClick={() => setIssuedKey(null)}>
                  I saved it — close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Список ключів доступу: вікно дії/самознищення (N3) + ревокація одним кліком */}
      <div className="sec-title" style={{ marginTop: 6 }}>══════ <b>ACCESS KEYS</b> ══════</div>
      <div className="tbl"><table className="mx-table">
        <thead>
          <tr><th>Profile</th><th>Role</th><th>Key</th><th>Created</th><th>Validity</th><th>Status</th><th></th></tr>
        </thead>
        <tbody>
          {(keyList?.keys ?? []).map((k: KeyRow) => (
            <tr key={k.id}>
              <td>{englishText(k.user)}</td>
              <td><span className="tag">{englishRole(k.role)}</span></td>
              <td><code>…{k.key_hint}</code></td>
              <td className="dim">{(k.created_at ?? '').slice(0, 16).replace('T', ' ')}</td>
              <td className="dim">
                {k.valid_from && k.valid_until
                  ? (() => {
                      const sameDay = k.valid_from.slice(0, 10) === k.valid_until.slice(0, 10)
                      return (
                        <span style={{ whiteSpace: 'nowrap' }}>
                          {k.valid_from.slice(0, 16).replace('T', ' ')}
                          {' → '}
                          {sameDay ? k.valid_until.slice(11, 16)
                            : k.valid_until.slice(0, 16).replace('T', ' ')}
                          {k.status === 'active' && k.valid_until && simNowMs != null && (
                            <CountLeft until={k.valid_until} simNowMs={simNowMs} prefix="· ⏳" />
                          )}
                          {k.status === 'scheduled' && k.valid_from && simNowMs != null && (
                            <CountLeft until={k.valid_from} simNowMs={simNowMs} prefix="· starts in" />
                          )}
                        </span>
                      )
                    })()
                  : <span>—</span>}
              </td>
              <td>
                {k.status === 'revoked' || (!k.status && k.revoked_at)
                  ? <span className="tag" style={{ color: 'var(--dim)' }}>REVOKED</span>
                  : k.status === 'expired'
                    ? <span className="tag" style={{ color: 'var(--dim)' }}>EXPIRED · self-destructed</span>
                    : k.status === 'scheduled'
                      ? <span className="tag">SCHEDULED</span>
                      : <span className="tag mandatory">ACTIVE{k.active_sessions > 0 ? ` · ${k.active_sessions} live` : ''}</span>}
              </td>
              <td>
                {(k.status ? k.status !== 'revoked' && k.status !== 'expired' : !k.revoked_at) && (
                  <button className="btn ghost tiny" disabled={busy} onClick={() => revokeKey(k)}>
                    Revoke
                  </button>)}
              </td>
            </tr>
          ))}
          {(keyList?.keys ?? []).length === 0 && (
            <tr><td colSpan={7} className="dim">No access keys yet — create a profile above.</td></tr>)}
        </tbody>
      </table></div>

      <div className="sec-title" style={{ marginTop: 14 }}>══════ <b>PERMISSIONS MATRIX</b> ══════
        <span style={{ float: 'right' }}>default deny · three checks (API/validator/chat)</span>
      </div>

      <div className="dim" style={{ marginBottom: 10 }}>
        Changes take effect immediately without a restart. Granular unlock is used
        for sensitive actions (doors); room grants cover all devices in that room.
      </div>
      {note && <div className="ok-note" style={{ marginBottom: 10 }}>{note}</div>}
      {err && <div className="err-list" style={{ marginBottom: 10 }}>{err}</div>}

      {(mx?.users ?? []).map((u: MatrixUser) => (
        <div key={u.id} className="mx-user">
          <div className="mx-head">
            <Pix name="user" state={u.role === 'owner' ? 'on' : u.role === 'member' ? 'blue' : 'warn'}
              size={18} />
            <b>{englishText(u.display_name)}</b>
            <span className={`tag ${u.role === 'owner' ? 'mandatory' : u.role === 'member' ? 'origin' : ''}`}>
              {englishRole(u.role)}
            </span>
            {u.role !== 'owner' && (
              <button className="btn ghost tiny" disabled={busy}
                title="Delete this profile (sessions and keys die with it)"
                onClick={() => deleteProfile(u)}>
                ✕ delete
              </button>)}
            <span className="spacer" />
            <span className="dim" style={{ fontSize: 12 }}>Presets:</span>
            {(mx?.presets ?? []).filter((p: string) => p !== u.role).map((p: string) => (
              <button key={p} className="btn ghost tiny" disabled={busy}
                onClick={() => applyPreset(u, p)}>
                → {englishRole(p)}
              </button>))}
          </div>

          {starRow(u) ? (
            <div className="row" style={{ marginTop: 10 }}>
              <span className="mx-star">★ {starRow(u)?.actions?.join(',') || '*'} —
                Full access to everything (Owner)</span>
            </div>
          ) : (
            <div className="tbl"><table className="mx-table">
              <thead>
                <tr>
                  <th>Resource</th>
                  {actions.map((a) => <th key={a}>{a}</th>)}
                </tr>
              </thead>
              <tbody>
                {resources.map((r) => (
                  <tr key={r.resource}>
                    <td>
                      {r.kind === 'room'
                         ? <>🏠 {roomEn(r.label)} <span className="dim">{r.resource}</span></>
                        : <>{r.resource}</>}
                    </td>
                    {actions.map((a) => {
                      const granted = grantOf(u, r.resource).includes(a) ||
                        grantOf(u, r.resource).includes('*')
                      return (
                        <td key={a}>
                          <input type="checkbox" checked={granted} disabled={busy}
                            onChange={() => toggle(u, r.resource, a)} />
                        </td>)
                    })}
                  </tr>))}
              </tbody>
            </table></div>
          )}
        </div>
      ))}

      <div className="rp-block" style={{ marginTop: 14 }}>
        <h3>R12 + N3 DEMO SCENARIO</h3>
        <div className="dim" style={{ fontSize: 13, lineHeight: 1.7 }}>
          1) Create a Guest profile (e.g. “Flower waterer”) → copy the access key from the one-time card.<br />
          2) Sign out → login page → “Access key” → paste the key → you are in that profile directly,
          the account selector is hidden and /auth/attach returns 403.<br />
          3) In this profile: /savings → 403, other people&apos;s devices → 403 (parity with Mark).<br />
          4) Back as Owner → ACCESS KEYS → “Revoke” → that session dies on the spot; the key can no longer log in.<br />
          <b>N3 — self-destructing guest key:</b> create a profile with the “Time-limited key”
          window set to today <i>now+30 min → now+90 min</i> (home time) → scan/copy the QR key →
          sign in with it → back as Owner: the ACCESS KEYS row shows a live countdown →
          on the /sim page skip 2 h of home time → the key self-destructs: the guest session
          dies on its next request (back at login), the row shows “EXPIRED · self-destructed”,
          and the event appears in /reports → AI decisions → SYSTEM.
        </div>
      </div>
    </div>
  )
}
