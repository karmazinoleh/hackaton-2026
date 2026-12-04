import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { useHomeWs } from '../api/ws'

/* E2 Mode Builder: чат — єдиний інтерфейс будування режиму.
   ШІ пропонує зміни НЕ текстом, а модалкою (Підтвердити/Скасувати/Редагувати);
   редагування з модалки проходить той самий валідатор на бекенді. */

type Msg = { role: string; content: string; ts?: string; tool_calls?: any[] }
type Op = { op: 'create' | 'update'; rule?: any; rule_id?: string; name?: string; merged?: any; changes?: any }
type Proposal = { id: number; name: string; kind: string; explanation: string; operations: Op[] }

const DAYS: [string, number][] = [['пн', 1], ['вт', 2], ['ср', 3], ['чт', 4], ['пт', 5], ['сб', 6], ['нд', 0]]

function pad(n: number) { return String(n).padStart(2, '0') }

function parseCron(cron: string): { time: string; dow: string } {
  const p = (cron ?? '').split(/\s+/)
  return { time: `${pad(Number(p[1] ?? 0))}:${pad(Number(p[0] ?? 0))}`, dow: p.length >= 5 ? p[4] : '*' }
}

function buildCron(time: string, dow: string): string {
  const [h, m] = time.split(':')
  return `${Number(m)} ${Number(h)} * * ${dow || '*'}`
}

function parseDow(dow: string): Set<number> {
  const out = new Set<number>()
  for (const part of (dow || '*').split(',')) {
    if (part === '*') return new Set(DAYS.map(([, n]) => n))
    const r = part.match(/^(\d+)-(\d+)$/)
    if (r) { for (let i = Number(r[1]); i <= Number(r[2]); i++) out.add(i) }
    else if (part) out.add(Number(part))
  }
  return out
}

function buildDow(sel: Set<number>): string {
  if (sel.size === 7) return '*'
  const arr = [...sel].sort((a, b) => (a === 0 ? 7 : a) - (b === 0 ? 7 : b))
  if (arr.join() === '1,2,3,4,5') return '1-5'
  return arr.join(',')
}

function dowLabel(dow: string, date?: string | null): string {
  if (date) return `лише ${date}`
  if (dow === '*') return 'щодня'
  if (dow === '1-5') return 'пн–пт'
  const sel = parseDow(dow)
  const names = DAYS.filter(([, n]) => sel.has(n)).map(([l]) => l)
  return names.join('+') || dow
}

function describeOp(op: Op): string {
  const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
  const { time, dow } = parseCron(base.trigger?.cron ?? '')
  const acts = (base.actions ?? []).map((a: any) => `${a.device} → ${a.action}`).join(', ')
  const head = op.op === 'update'
    ? `Оновити «${op.name ?? base.name ?? op.rule_id}»`
    : `Створити «${base.name}»`
  return `${head}: ${acts} — ${time} (${dowLabel(dow, base.validity?.date)})`
}

function errText(e: any): string {
  const d = e?.data?.detail ?? e?.data
  if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
  return typeof d === 'string' ? d : (e?.message ?? 'помилка')
}

export default function Chat() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [proposal, setProposal] = useState<Proposal | null>(null)
  const [banner, setBanner] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  const loadHistory = () => api.get('/chat/history').then(setMessages).catch(() => {})
  const loadProposals = () =>
    api.get('/proposals').then((rows: Proposal[]) => setProposal(rows[0] ?? null)).catch(() => {})

  useEffect(() => { loadHistory(); loadProposals() }, [])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

  useHomeWs((m) => {
    if (m.type === 'proposal_ready') loadProposals()
    if (m.type === 'proposal_rejected') loadProposals()
    if (m.type === 'proposal_accepted') {
      setBanner(`✅ Режим «${m.data.name}» активовано (${m.data.created ?? 0} нових правил, ${m.data.updated ?? 0} оновлено)`)
      loadProposals()
    }
  })

  const send = async () => {
    const text = input.trim()
    if (!text || sending) return
    setInput(''); setSending(true)
    setMessages((ms) => [...ms, { role: 'user', content: text }])
    try {
      const res = await api.post('/chat/message', { text })
      setMessages((ms) => [...ms, { role: 'assistant', content: res.reply, tool_calls: res.tool_log }])
      loadProposals() // propose_mode міг відкрити модалку
    } catch (e: any) {
      setMessages((ms) => [...ms, { role: 'assistant', content: `Помилка: ${errText(e)}` }])
    } finally { setSending(false) }
  }

  return (
    <div className="chat">
      {banner && <div className="banner">{banner}</div>}

      <div className="chat-log">
        {messages.map((m, i) => {
          const tc = m.tool_calls ?? []
          return (
          <div key={i} className={m.role === 'user' ? 'chat-msg user' : 'chat-msg ai'}>
            <b>{m.role === 'user' ? 'Ви' : '🤖 Дім'}</b>
            <div>{m.content}</div>
            {tc.length > 0 && (
              <details className="chat-tools">
                <summary>інструменти ({tc.length})</summary>
                {tc.map((t: any, j: number) => (
                  <div key={j} className="logline">
                    {t.tool}({JSON.stringify(t.args).slice(0, 120)}) →{' '}
                    {t.result?.error
                      ? <span className="st-skipped">{errText({ data: { detail: t.result } })}</span>
                      : <span className="st-executed">ok</span>}
                  </div>
                ))}
              </details>
            )}
          </div>
          )
        })}
        <div ref={bottom} />
      </div>

      <div className="chat-input">
        <input
          value={input}
          placeholder="Опишіть свій день, тиждень або план на дату…"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && send()}
        />
        <button className="btn" disabled={sending || !input.trim()} onClick={send}>
          {sending ? '…' : 'Надіслати'}
        </button>
      </div>

      {proposal && (
        <ProposalModal
          proposal={proposal}
          onClose={loadProposals}
          onDone={(msg) => { setProposal(null); setBanner(msg); loadHistory() }}
        />
      )}
    </div>
  )
}

/* ---------- Модалка пропозиції: Підтвердити / Скасувати / Редагувати ---------- */

type EditState = { time: string; days: Set<number>; date: string }

function initEdit(op: Op): EditState {
  const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
  const { time, dow } = parseCron(base.trigger?.cron ?? '')
  return { time, days: parseDow(dow), date: base.validity?.date ?? '' }
}

function rebuildOp(op: Op, ed: EditState): Op {
  // JS getDay(): 0=нд…6=сб — збігається з cron-полем дня тижня (0/7=нд)
  const dow = ed.date ? String(new Date(ed.date + 'T00:00:00').getDay()) : buildDow(ed.days)
  const trigger = { kind: 'time', cron: buildCron(ed.time, dow) }
  const validity = ed.date ? { date: ed.date } : null
  if (op.op === 'create') {
    return { ...op, rule: { ...op.rule, trigger, validity } }
  }
  // update: зміни поверх поточного правила (незаторкнуті поля лишаються)
  return { ...op, changes: { ...(op.changes ?? {}), trigger, validity } }
}

function ProposalModal({ proposal, onClose, onDone }: {
  proposal: Proposal
  onClose: () => void
  onDone: (msg: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [edits, setEdits] = useState<EditState[]>(() => proposal.operations.map(initEdit))
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const reject = async () => {
    setBusy(true)
    try {
      await api.post(`/proposals/${proposal.id}/reject`)
      onDone(`Скасовано: «${proposal.name}» — дім не змінено`)
    } catch (e: any) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const accept = async (ops?: Op[]) => {
    setBusy(true); setErr(null)
    try {
      const body = ops ? { operations: ops } : {}
      const res = await api.post(`/proposals/${proposal.id}/accept`, body)
      const parts = [
        res.created?.length ? `${res.created.length} нових правил` : '',
        res.updated?.length ? `${res.updated.length} оновлено` : '',
      ].filter(Boolean).join(', ')
      onDone(`✅ «${proposal.name}» активовано: ${parts || 'без змін'}`)
    } catch (e: any) { setErr(errText(e)) } finally { setBusy(false) }
  }

  const setEdit = (i: number, patch: Partial<EditState>) =>
    setEdits((es) => es.map((e, j) => (j === i ? { ...e, ...patch } : e)))

  return (
    <div className="modal-backdrop">
      <div className="modal">
        <div className="modal-head">
          <b>{proposal.kind === 'update' ? '🛠 Пропозиція змін' : '🗓 Пропозиція режиму'}: {proposal.name}</b>
          {proposal.explanation && <div className="dim">{proposal.explanation}</div>}
        </div>

        <div className="ops">
          {proposal.operations.map((op, i) => {
            const base = op.op === 'update' ? (op.merged ?? {}) : (op.rule ?? {})
            return (
              <div key={i} className="op">
                <div className="op-title">{describeOp(op)}</div>
                {base.explanation && (
                  <div className="dim op-note">{base.explanation}</div>
                )}
                {editing && (
                  <div className="op-edit">
                    <label>
                      час{' '}
                      <input type="time" value={edits[i].time}
                        onChange={(e) => setEdit(i, { time: e.target.value })} />
                    </label>
                    <div className="days">
                      {DAYS.map(([label, n]) => (
                        <button key={n}
                          className={`chip${edits[i].days.has(n) ? ' on' : ''}`}
                          onClick={() => {
                            const days = new Set(edits[i].days)
                            days.has(n) ? days.delete(n) : days.add(n)
                            setEdit(i, { days, date: '' })
                          }}>{label}</button>
                      ))}
                    </div>
                    <label>
                      лише конкретна дата{' '}
                      <input type="date" value={edits[i].date}
                        onChange={(e) => setEdit(i, { date: e.target.value })} />
                    </label>
                    {(edits[i].days.size === 0 && !edits[i].date) && (
                      <div className="op-warn">оберіть хоча б один день або дату</div>
                    )}
                    <div className="dim" style={{ fontSize: 12 }}>
                      (базу дій не редагуємо — захист валідатора: {base.name})
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>

        {err && <div className="pg-error">{err}</div>}

        <div className="modal-actions">
          {editing ? (
            <>
              <button className="btn" disabled={busy}
                onClick={() => {
                  if (edits.some((e) => e.days.size === 0 && !e.date)) {
                    setErr('VALIDATION_FAILED: в одній з операцій не обрано день тижня/дату')
                    return
                  }
                  accept(proposal.operations.map((op, i) => rebuildOp(op, edits[i])))
                }}>Підтвердити зміни</button>
              <button className="btn ghost" disabled={busy} onClick={() => setEditing(false)}>
                Назад</button>
            </>
          ) : (
            <>
              <button className="btn" disabled={busy} onClick={() => accept()}>Підтвердити</button>
              <button className="btn ghost" disabled={busy} onClick={() => setEditing(true)}>
                Редагувати</button>
              <button className="btn ghost" disabled={busy} onClick={reject}>Скасувати</button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
