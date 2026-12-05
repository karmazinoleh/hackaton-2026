import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api/client'
import { useRooms } from '../api/live'
import { deviceEntries, toolArgsHuman } from '../api/labels'
import { useHomeWs } from '../api/ws'
import { Pix } from '../pix'
import { englishPrompt, englishText } from '../i18n'
import ProposalModal, { errText, Proposal as ProposalDto } from '../components/ProposalModal'

/* E2 Mode Builder: чат — єдиний інтерфейс будування режиму.
   ШІ пропонує зміни НЕ текстом, а модалкою (Підтвердити/Скасувати/Редагувати);
   редагування з модалки проходить той самий валідатор на бекенді.
   Модалка — спільний компонент з календарем (R7): один proposal-хаб;
   календарні пропозиції (kind='calendar') показує сторінка Calendar. */

type Msg = { role: string; content: string; ts?: string; tool_calls?: any[] }

// Demo Mode Builder prompts — click to send.
const QUICK_PROMPTS = [
  'I work from 9 to 6 on weekdays. Set up hot water and cozy lighting for the evening.',
  'On Saturday, let me sleep until 10 — keep the lights and coffee off until then.',
  'Prepare hot water for a shower today at 8 PM.',
  'How much did we spend on electricity this week?',
]

export default function Chat() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [proposal, setProposal] = useState<ProposalDto | null>(null)
  const [banner, setBanner] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const { data: snap } = useRooms()
  const devices = useMemo(() => deviceEntries(snap), [snap])

  const loadHistory = () => api.get('/chat/history').then(setMessages).catch(() => {})
  const loadProposals = () =>
    api.get('/proposals')
      .then((rows: ProposalDto[]) => setProposal(rows.find((p) => p.kind !== 'calendar') ?? null))
      .catch(() => {})

  useEffect(() => { loadHistory(); loadProposals() }, [])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

  useHomeWs((m) => {
    if (m.type === 'proposal_ready') loadProposals()
    if (m.type === 'proposal_rejected') loadProposals()
    if (m.type === 'proposal_accepted') {
      if (m.data?.kind !== 'calendar')
        setBanner(`✅ Mode “${englishText(m.data.name)}” activated (${m.data.created ?? 0} rules created, ${m.data.updated ?? 0} updated)`)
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
      loadProposals() // propose_mode may have created a modal proposal.
    } catch (e: any) {
      setMessages((ms) => [...ms, { role: 'assistant', content: `Error: ${errText(e)}` }])
    } finally { setSending(false) }
  }

  return (
    <div className="chat">
      {banner && <div className="banner">{banner}</div>}

      <div className="chat-log">
        {messages.map((m, i) => {
          const tc = m.tool_calls ?? []
          const isUser = m.role === 'user'
          return (
          <div key={i} className={isUser ? 'chat-msg user' : 'chat-msg ai'}>
            <div className="who">
              {m.ts && <span className="chat-ts">[{String(m.ts).slice(5, 16).replace('T', ' ')}]</span>}
              {isUser
                ? <><Pix name="user" state="blue" size={13} />YOU</>
                : <><Pix name="home" state="on" size={13} />HOME<span className="cursor">▌</span></>}
            </div>
            <div>{isUser ? m.content : englishPrompt(m.content)}</div>
            {tc.length > 0 && (
              <details className="chat-tools">
                <summary>tool_calls ({tc.length}) — tools permitted by RBAC</summary>
                {tc.map((t: any, j: number) => (
                  <div key={j} className="logline">
                    <span style={{ color: 'var(--blue)' }}>$</span> {t.tool}
                    <span className="dim">({toolArgsHuman(devices, t.args)})</span> →{' '}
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

      <div className="chat-quick">
        {QUICK_PROMPTS.map((q) => (
          <span key={q} className="chip"
            onClick={() => { if (!sending) { setInput(q) } }}>
            {q.length > 46 ? q.slice(0, 44) + '…' : q}
          </span>))}
      </div>

      <div className="chat-input">
        <input
          value={input}
          placeholder="Describe your day, week, or a plan for a specific date…"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && send()}
        />
        <button className="btn" disabled={sending || !input.trim()} onClick={send}>
          {sending ? '⣿ Sending…' : 'SEND ⏎'}
        </button>
      </div>

      {proposal && (
        <ProposalModal
          proposal={proposal}
          devices={devices}
          onClose={loadProposals}
          onDone={(msg) => { setProposal(null); setBanner(msg); loadHistory() }}
        />
      )}
    </div>
  )
}



