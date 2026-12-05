import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, MeDto, roomUa } from '../api/client'
import { Pix } from '../pix'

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
      <div className="sec-title">══════ <b>ДОСТУП</b> ══════</div>
      <div className="deny-screen">
        <Pix name="warning" state="red" size={22} />
        <div>
          <b>ТІЛЬКИ ДЛЯ OWNER</b>
          <div className="dim" style={{ color: 'var(--dim)' }}>
            матриця прав доступна лише власнику дому. Поточний акаунт — {me.display_name}.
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
      setNote(`✓ ${u.display_name}: ${resource} = [${next.join(', ') || '—'}] —
діє одразу (права: finance=${(r as any).permissions?.finance})`)
      refetch()
    } catch (e: any) {
      setErr('✗ ' + (e?.data?.detail ?? JSON.stringify(e?.data) ?? e?.message))
    } finally { setBusy(false) }
  }

  const applyPreset = async (u: MatrixUser, role: string) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      await api.post('/auth/preset', { user_id: u.id, role })
      setNote(`✓ ${u.display_name} → пресет «${role}» застосовано (права повністю замінено)`)
      refetch()
    } catch (e: any) {
      setErr('✗ ' + (e?.data?.errors?.join('; ')
        ?? e?.data?.detail ?? JSON.stringify(e?.data) ?? e?.message))
    } finally { setBusy(false) }
  }

  const grantOf = (u: MatrixUser, resource: string): string[] =>
    u.grants.find((g) => g.resource === resource)?.actions ?? []
  const starRow = (u: MatrixUser) => u.grants.find((g) => g.resource === '*')

  return (
    <div>
      <div className="sec-title">══════ <b>МАТРИЦЯ ПРАВ</b> ══════
        <span style={{ float: 'right' }}>default deny · три рубежі (API/валідатор/чат)</span>
      </div>

      <div className="dim" style={{ marginBottom: 10 }}>
        зміни діють одразу без рестарту; гранулярний unlock — для чутливих дій
        (двері); кімнатні гранти покривають усі девайси кімнати
      </div>
      {note && <div className="ok-note" style={{ marginBottom: 10 }}>{note}</div>}
      {err && <div className="err-list" style={{ marginBottom: 10 }}>{err}</div>}

      {(mx?.users ?? []).map((u: MatrixUser) => (
        <div key={u.id} className="mx-user">
          <div className="mx-head">
            <Pix name="user" state={u.role === 'owner' ? 'on' : u.role === 'member' ? 'blue' : 'warn'}
              size={18} />
            <b>{u.display_name}</b>
            <span className={`tag ${u.role === 'owner' ? 'mandatory' : u.role === 'member' ? 'origin' : ''}`}>
              {u.role}
            </span>
            <span className="spacer" />
            <span className="dim" style={{ fontSize: 12 }}>пресети:</span>
            {(mx?.presets ?? []).filter((p: string) => p !== u.role).map((p: string) => (
              <button key={p} className="btn ghost tiny" disabled={busy}
                onClick={() => applyPreset(u, p)}>
                → {p}
              </button>))}
          </div>

          {starRow(u) ? (
            <div className="row" style={{ marginTop: 10 }}>
              <span className="mx-star">★ {starRow(u)?.actions?.join(',') || '*'} —
                повний доступ до всього (Owner)</span>
            </div>
          ) : (
            <table className="mx-table">
              <thead>
                <tr>
                  <th>ресурс</th>
                  {actions.map((a) => <th key={a}>{a}</th>)}
                </tr>
              </thead>
              <tbody>
                {resources.map((r) => (
                  <tr key={r.resource}>
                    <td>
                      {r.kind === 'room'
                        ? <>🏠 {roomUa(r.label)} <span className="dim">{r.resource}</span></>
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
            </table>
          )}
        </div>
      ))}

      <div className="rp-block" style={{ marginTop: 14 }}>
        <h3>ДЕМО-СЦЕНАРІЙ RBAC</h3>
        <div className="dim" style={{ fontSize: 13, lineHeight: 1.7 }}>
          1) зніміть «control» з Холу у Аліси → її кнопки дверей і лічильників гаснуть на
          сторінці девайсів і в чаті відмовляють чесно<br />
          2) видайте Алісі module:finance «read» → сторінка «звіти» оживає<br />
          3) поверніть пресет member → все як було (однією кнопкою)<br />
          4) Марк (guest) → спроба «відчини двері» в чаті = галюцинація відбита бекендом
        </div>
      </div>
    </div>
  )
}
