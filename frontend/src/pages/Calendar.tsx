import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, can, MeDto } from '../api/client'
import { useRooms } from '../api/live'
import { actionsHuman, deviceEntries } from '../api/labels'
import { useHomeWs } from '../api/ws'
import { Pix } from '../pix'
import { englishError, englishText } from '../i18n'
import ProposalModal, { dowLabel, errText, Proposal as ProposalDto } from '../components/ProposalModal'

/* R7: календар — головний інструмент планування.
   Місяць-грід (події + оверайди дня) · describe-first поле («Відпустка 10–17»)
   → ШІ пропонує пак через СПІЛЬНЕ proposal-ядро (rule_proposals, паритет із
   Mode Builder) → модалка Підтвердити/Скасувати/Редагувати. Ручний шлях =
   редагування паку або порожня заготовка при AI-офлайн. Рекурентність — через
   cron (день тижня), діапазони — validity {date_from, date_to}. */

type GridDay = { events: any[]; overrides: any[] }
type Grid = { month: string; days: Record<string, GridDay> }
type LegacyProp = { id: number; explanation: string; proposed_rule: any; status: string; event_id: number }

const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

// однакова висота всіх комірок місяць-гріду (заповнених і порожніх):
// висота td = внутрішня висота контейнера + вертикальний padding (3+3)
const CELL_INNER = 66
const CELL_H = 72

function monthShift(m: string, delta: number): string {
  const [y, mm] = m.split('-').map(Number)
  const d = new Date(y, mm - 1 + delta, 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

function gridCells(m: string, days: string[]): (string | null)[] {
  // Monday-first сітка: null = порожня клітинка до 1-го числа
  const [y, mm] = m.split('-').map(Number)
  const wd = (new Date(y, mm - 1, 1).getDay() + 6) % 7   // Mon=0
  return [...Array(wd).fill(null), ...days]
}

export default function Calendar() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canPlan = can(me, 'module:rules', 'create_rule')
  const { data: snap } = useRooms()
  const devices = useMemo(() => deviceEntries(snap), [snap])

  const [month, setMonth] = useState<string>('')     // '' → поточний віртуальний
  const [selected, setSelected] = useState<string | null>(null)
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [calProposal, setCalProposal] = useState<ProposalDto | null>(null)

  const { data: grid, refetch: refGrid } = useQuery<Grid>({
    queryKey: ['calendar-grid', month],
    queryFn: () => api.get(`/calendar/grid${month ? `?month=${month}` : ''}`),
  })
  // вперше дізнаємось поточний місяць з відповіді бекенду (віртуальний час)
  useEffect(() => { if (!month && grid?.month) setMonth(grid.month) }, [grid?.month])

  const { data: legacy, refetch: refLegacy } = useQuery<LegacyProp[]>({
    queryKey: ['calendar-proposals'], queryFn: () => api.get('/calendar/proposals') })

  const loadCalProposals = () =>
    api.get('/proposals').then((rows: ProposalDto[]) =>
      setCalProposal(rows.find((p) => p.kind === 'calendar' && p.status === 'pending') ?? null))

  useEffect(() => { loadCalProposals() }, [])

  const refresh = () => { refGrid(); refLegacy(); loadCalProposals() }

  useHomeWs((m) => {
    if (m.type === 'proposal_ready' || m.type === 'proposal_rejected' ||
        m.type === 'proposal_accepted' || m.type === 'calendar_changed') refresh()
  })

  const describe = async () => {
    const text = description.trim()
    if (!text || busy) return
    setBusy(true); setNote(null); setErr(null)
    try {
      const res = await api.post('/calendar/describe', { description: text })
      setDescription('')
      setNote(res.ai
        ? 'AI drafted an event proposal — review it in the modal.'
        : 'AI is offline: opened a manual draft. Fill in what should happen.')
      await loadCalProposals()
    } catch (e: any) { setErr('✗ ' + errText(e)) } finally { setBusy(false) }
  }

  const manualDraft = async () => {
    if (busy) return
    setBusy(true); setNote(null); setErr(null)
    try {
      await api.post('/calendar/manual', { title: description.trim() || 'New event' })
      setDescription('')
      await loadCalProposals()
    } catch (e: any) { setErr('✗ ' + errText(e)) } finally { setBusy(false) }
  }

  const legacyAct = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setNote(null); setErr(null)
    try {
      await fn()
      setNote('✓ ' + msg)
      refresh()
    } catch (e: any) {
      setErr('✗ ' + (e?.data?.errors?.join('; ') ?? errText(e)))
    } finally { setBusy(false) }
  }

  const days = grid ? Object.keys(grid.days) : []
  const cells = grid ? gridCells(grid.month, days) : []
  const selDay = selected != null ? grid?.days[selected] : undefined
  const legacyPending = (legacy ?? []).filter((p) => p.status === 'pending')
  const legacyDecided = (legacy ?? []).filter((p) => p.status !== 'pending')

  const ruleHuman = (rule: any): string => {
    const cron = rule?.trigger?.cron ?? ''
    const parts = cron.split(/\s+/)
    const time = parts.length >= 2 ? `${parts[1]}:${parts[0]}` : '?'
    return `${time} · ${dowLabel(parts[4] ?? '*', rule?.validity)}: ` +
      actionsHuman(devices, rule?.actions ?? [])
  }

  return (
    <div>
      <div className="sec-title">══════ <b>HOME CALENDAR</b> ══════
        <span style={{ float: 'right' }}>plan events → AI proposal → rules</span>
      </div>

      {note && <div className="ok-note" style={{ marginBottom: 10 }}>{note}</div>}
      {err && <div className="err-list" style={{ marginBottom: 10 }}>{err}</div>}

      {/* ---------- describe-first ---------- */}
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="sub-h" style={{ marginBottom: 6 }}>PLAN AN EVENT</div>
        {canPlan ? (
          <>
            <div className="row" style={{ gap: 8 }}>
              <input
                style={{ flex: 1 }}
                value={description}
                placeholder='Describe the event — "Vacation Dec 10–17", "Cleaning on Tuesday 14:00"…'
                onChange={(e) => setDescription(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && describe()}
              />
              <button className="btn" disabled={busy || !description.trim()} onClick={describe}>
                {busy ? '⣿ …' : '✨ PLAN WITH AI'}
              </button>
              <button className="btn ghost" disabled={busy} onClick={manualDraft}
                title="Manual assembly: pick actions from device manifests, no AI">
                ✎ MANUAL
              </button>
            </div>
            <div className="dim" style={{ fontSize: 12, marginTop: 5 }}>
              One field is enough: the AI proposes a package of actions, you confirm
              or edit it in the modal. Recurring plans become weekday rules
              (Repeat: Sat); a date range becomes ONE rule (validity date_from→date_to).
            </div>
          </>
        ) : (
          <div className="dim" style={{ fontSize: 12.5 }}>
            <Pix name="warning" state="warn" size={12} /> create_rule permission
            required to plan events (guests view only).
          </div>
        )}
      </div>

      {/* ---------- місяць-грід ---------- */}
      {grid && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="row" style={{ marginBottom: 8 }}>
            <button className="btn ghost tiny" onClick={() => setMonth(monthShift(grid.month, -1))}>‹</button>
            <b style={{ minWidth: 120, textAlign: 'center' }}>{grid.month}</b>
            <button className="btn ghost tiny" onClick={() => setMonth(monthShift(grid.month, 1))}>›</button>
            <span className="dim" style={{ marginLeft: 10, fontSize: 12 }}>
              click a day → events + overrides
            </span>
          </div>
          <table style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
            <thead>
              <tr>{WD.map((w) => (
                <th key={w} className="dim" style={{ fontSize: 11, padding: '2px 4px', textAlign: 'left' }}>{w}</th>
              ))}</tr>
            </thead>
            <tbody>
              {[0, 1, 2, 3, 4, 5].map((row) => {
                const slice = cells.slice(row * 7, row * 7 + 7)
                if (slice.every((c) => c === null)) return null
                return (
                  <tr key={row}>
                    {slice.map((d, i) => {
                      if (d === null) return <td key={i} style={{ height: CELL_H }} />
                      const gd = grid.days[d]
                      const isSel = selected === d
                      return (
                        <td key={i} onClick={() => setSelected(d)}
                          style={{ verticalAlign: 'top', padding: 3, cursor: 'pointer',
                                   border: `1px solid var(--line)`,
                                   background: isSel ? 'var(--panel, #161b25)' : 'transparent',
                                   height: CELL_H }}>
                          {/* фіксована висота: заповнені й порожні комірки —
                              однакові (контент обрізається, кликабельна вся комірка) */}
                          <div style={{ height: CELL_INNER, overflow: 'hidden' }}>
                            <div className={isSel ? 'row' : 'row dim'} style={{ fontSize: 11 }}>
                              <b>{Number(d.slice(-2))}</b>
                              {gd.overrides.length > 0 && (
                                <span className="tag learned" style={{ marginLeft: 'auto' }}>
                                  ⏰{gd.overrides.length}
                                </span>
                              )}
                            </div>
                            {gd.events.slice(0, 2).map((e: any) => (
                              <div key={e.id} className="cal-event" style={{ padding: '1px 3px' }}
                                title={`${e.title} (${e.source})`}>
                                <span className="when">{String(e.starts_at).slice(11, 16)}</span>
                                <span style={{ fontSize: 10.5 }}>{englishText(e.title).slice(0, 14)}</span>
                              </div>
                            ))}
                            {gd.events.length > 2 && (
                              <div className="dim" style={{ fontSize: 10 }}>+{gd.events.length - 2} more</div>
                            )}
                          </div>
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>

          {/* день-деталі: події + оверайди */}
          {selected && (
            <div className="rp-block" style={{ marginTop: 10 }}>
              <div className="sub-h" style={{ marginBottom: 6 }}>
                {selected}
                <button className="btn ghost tiny" style={{ float: 'right' }}
                  onClick={() => setSelected(null)}>close ✕</button>
              </div>
              {selDay && selDay.events.length === 0 && selDay.overrides.length === 0 && (
                <div className="dim" style={{ fontSize: 12.5 }}>Nothing planned for this day.</div>
              )}
              {selDay?.events.map((e: any) => (
                <div key={'e' + e.id} className="cal-event">
                  <span className="tag">{e.source}</span>
                  <span className="when">{String(e.starts_at).slice(11, 16)}</span>
                  <span>{englishText(e.title)}</span>
                </div>
              ))}
              {selDay?.overrides.map((r: any) => (
                <div key={'o' + r.id} className="cal-event">
                  <span className="tag learned">⏰ {r.origin}</span>
                  <span>{englishText(r.name)}</span>
                  <span className="dim" style={{ fontSize: 12 }}>{ruleHuman(r)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ---------- .ics-оверайди (legacy-пропозиції з job 12:00) ---------- */}
      <div className="sub-h" style={{ marginBottom: 8 }}>
        .ICS OVERRIDE PROPOSALS ({legacyPending.length})
      </div>
      {legacyPending.length === 0 && (
        <div className="card dim" style={{ marginBottom: 14 }}>
          Proposals are generated by a background job at 12:00 virtual time (with
          optional LLM-written explanations). To trigger it manually, go to Habits
          and select “Run AI Day”.
        </div>
      )}
      {legacyPending.map((p) => (
        <div key={p.id} className="cal-prop">
          <div className="row">
            <Pix name="calendar" state="warn" size={16} />
            <b style={{ fontSize: 14 }}>{p.proposed_rule?.name ?? 'Override'}</b>
          </div>
          <div style={{ fontSize: 13, margin: '6px 0' }}>{englishError(p.explanation, 'AI-generated proposal.')}</div>
          <div className="dim" style={{ fontSize: 12.5, marginBottom: 8 }}>
            {ruleHuman(p.proposed_rule)}
          </div>
          {canPlan ? (
            <div className="habit-btns">
              <button className="btn" disabled={busy}
                onClick={() => legacyAct(() => api.post(`/calendar/proposals/${p.id}/accept`, {}),
                  'Override accepted → rule created (origin=calendar).')}>
                ACCEPT
              </button>
              <button className="btn ghost" disabled={busy}
                onClick={() => legacyAct(() => api.post(`/calendar/proposals/${p.id}/reject`, {}),
                  'Rejected.')}>
                ✕ Reject
              </button>
            </div>
          ) : (
            <div className="dim" style={{ fontSize: 12.5 }}>
              <Pix name="warning" state="warn" size={12} /> create_rule permission required
            </div>
          )}
        </div>
      ))}

      {legacyDecided.length > 0 && (<>
        <div className="sub-h" style={{ marginBottom: 8 }}>HISTORY</div>
        {legacyDecided.map((p) => (
          <div key={p.id} className="cal-event">
            <span className={`tag ${p.status === 'accepted' ? 'learned' : ''}`}>{p.status}</span>
            <span>{p.proposed_rule?.name}</span>
            <span className="dim">{ruleHuman(p.proposed_rule)}</span>
          </div>))}
      </>)}

      {calProposal && (
        <ProposalModal
          proposal={calProposal}
          devices={devices}
          onClose={() => setCalProposal(null)}
          onDone={(msg) => { setCalProposal(null); setNote(msg); refresh() }}
        />
      )}
    </div>
  )
}
