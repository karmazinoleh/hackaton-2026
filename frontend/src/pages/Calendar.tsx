import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, can, MeDto } from '../api/client'
import { Pix } from '../pix'

// ── КАЛЕНДАР ──────────────────────────────────────────────────────
// .ics-події (Google/Apple export) + пропозиції-оверайди на дату:
// прийняття йде через ТОЙ ЖЕ валідатор (POST /calendar/proposals/accept).

export default function Calendar() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canAccept = can(me, 'module:rules', 'create_rule')
  const { data: events, refetch: refEvents } = useQuery<any[]>({
    queryKey: ['calendar-events'], queryFn: () => api.get('/calendar/events') })
  const { data: props, refetch: refProps } = useQuery<any[]>({
    queryKey: ['calendar-proposals'], queryFn: () => api.get('/calendar/proposals') })
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      await fn()
      setNote('✓ ' + msg)
      refProps(); refEvents()
    } catch (e: any) {
      setErr('✗ ' + (e?.data?.errors?.join('; ')
        ?? e?.data?.detail ?? JSON.stringify(e?.data) ?? e?.message))
    } finally { setBusy(false) }
  }

  const pending = (props ?? []).filter((p) => p.status === 'pending')
  const decided = (props ?? []).filter((p) => p.status !== 'pending')

  const ruleHuman = (rule: any): string => {
    const cron = rule?.trigger?.cron ?? ''
    const parts = cron.split(/\s+/)
    const time = parts.length >= 2 ? `${parts[1]}:${parts[0]}` : '?'
    const date = rule?.validity?.date
    return `«${rule?.name}» — ${time}${date ? `, лише ${date}` : ''}: ` +
      (rule?.actions ?? []).map((a: any) => `${a.device}.${a.action}`).join(' → ')
  }

  return (
    <div>
      <div className="sec-title">══════ <b>КАЛЕНДАР СІМʼЇ</b> ══════
        <span style={{ float: 'right' }}>.ics → пропозиції → валідатор</span>
      </div>

      {note && <div className="ok-note" style={{ marginBottom: 10 }}>{note}</div>}
      {err && <div className="err-list" style={{ marginBottom: 10 }}>{err}</div>}

      <div className="rp-block">
        <h3>ПОДІЇ (mock_calendar.ics · сумісно з Google/Apple)</h3>
        {(events ?? []).length === 0 && <div className="dim">подій нема</div>}
        {(events ?? []).map((e: any) => (
          <div key={e.id} className="cal-event">
            <span className="when">{String(e.starts_at).slice(0, 16).replace('T', ' ')}</span>
            <span>{e.title}</span>
          </div>))}
      </div>

      <div className="sub-h" style={{ marginBottom: 8 }}>
        ПРОПОЗИЦІЇ ОВЕРАЙДІВ НА ДАТУ ({pending.length})
      </div>
      {pending.length === 0 && (
        <div className="card dim" style={{ marginBottom: 14 }}>
          Пропозиції генерує фоновий job о 12:00 віртуального часу (LLM-полірування
          пояснення). Форснути: сторінка «звича» → «прогнати AI-день».
        </div>
      )}
      {pending.map((p: any) => (
        <div key={p.id} className="cal-prop">
          <div className="row">
            <Pix name="calendar" state="warn" size={16} />
            <b style={{ fontSize: 14 }}>{p.proposed_rule?.name ?? 'оверайд'}</b>
          </div>
          <div style={{ fontSize: 13, margin: '6px 0' }}>{p.explanation}</div>
          <div className="dim" style={{ fontSize: 12.5, marginBottom: 8 }}>
            {ruleHuman(p.proposed_rule)}
          </div>
          {canAccept ? (
            <div className="habit-btns">
              <button className="btn" disabled={busy}
                onClick={() => act(() => api.post(`/calendar/proposals/${p.id}/accept`, {}),
                  'оверайд прийнято → правило створено (origin=calendar)')}>
                ПРИЙНЯТИ
              </button>
              <button className="btn ghost" disabled={busy}
                onClick={() => act(() => api.post(`/calendar/proposals/${p.id}/reject`, {}),
                  'відхилено')}>
                ✕ відхилити
              </button>
            </div>
          ) : (
            <div className="dim" style={{ fontSize: 12.5 }}>
              <Pix name="warning" state="warn" size={12} /> потрібне право create_rule
            </div>
          )}
        </div>
      ))}

      {decided.length > 0 && (<>
        <div className="sub-h" style={{ marginBottom: 8 }}>ІСТОРІЯ</div>
        {decided.map((p: any) => (
          <div key={p.id} className="cal-event">
            <span className={`tag ${p.status === 'accepted' ? 'learned' : ''}`}>{p.status}</span>
            <span>{p.proposed_rule?.name}</span>
            <span className="dim">{ruleHuman(p.proposed_rule)}</span>
          </div>))}
      </>)}
    </div>
  )
}
