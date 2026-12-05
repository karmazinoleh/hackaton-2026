import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, MeDto, roomEn } from '../api/client'
import { Pix } from '../pix'
import { englishError, englishRole, englishText } from '../i18n'

// ── ДОСТУП (E3) ───────────────────────────────────────────────────
// Матриця прав для Owner: чекбокси grantів (PATCH /auth/permissions)
// і пресети ролей (POST /auth/preset) — дія без рестарту, перевіряється
// одразу в API і чаті. Default deny; '*'-рядок Owner — недоторканний.

type MatrixUser = {
  id: number; display_name: string; role: string
  grants: { resource: string; actions: string[] }[]
}

export default function Access() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const { data: mx, refetch } = useQuery<any>({ queryKey: ['matrix'], queryFn: () => api.get('/auth/matrix') })
  const [note, setNote] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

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
      setErr('✗ ' + englishError(e?.data?.detail ?? JSON.stringify(e?.data) ?? e?.message,
        'Unable to update permissions.'))
    } finally { setBusy(false) }
  }

  const applyPreset = async (u: MatrixUser, role: string) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      await api.post('/auth/preset', { user_id: u.id, role })
      setNote(`✓ ${englishText(u.display_name)} → ${englishRole(role)} preset applied (all grants replaced).`)
      refetch()
    } catch (e: any) {
      setErr('✗ ' + englishError(e?.data?.errors?.join('; ')
        ?? e?.data?.detail ?? JSON.stringify(e?.data) ?? e?.message,
        'Unable to apply this role preset.'))
    } finally { setBusy(false) }
  }

  const grantOf = (u: MatrixUser, resource: string): string[] =>
    u.grants.find((g) => g.resource === resource)?.actions ?? []
  const starRow = (u: MatrixUser) => u.grants.find((g) => g.resource === '*')

  return (
    <div>
      <div className="sec-title">══════ <b>PERMISSIONS MATRIX</b> ══════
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
        <h3>RBAC DEMO SCENARIO</h3>
        <div className="dim" style={{ fontSize: 13, lineHeight: 1.7 }}>
          1) Remove “control” from Alice’s Hallway access → door and meter controls
          disappear on the Devices page and Chat correctly denies access.<br />
          2) Grant Alice “read” on module:finance → the Reports page becomes available.<br />
          3) Restore the Member preset → revert all grants with one click.<br />
          4) Mark (Guest) tries “unlock the door” in Chat → the backend rejects the request.
        </div>
      </div>
    </div>
  )
}
