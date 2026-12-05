import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, can, MeDto } from '../api/client'
import { useRooms } from '../api/live'
import { actionsHuman, deviceEntries, DeviceEntry, humanizeDeviceActionText } from '../api/labels'
import { Pix } from '../pix'
import { englishError, englishText } from '../i18n'

// ── ЗВИЧА (A2 фронт) ──────────────────────────────────────────────
// Картки пропозицій майнера (streak ≥ 3, confidence, послідовність) →
// «Обовʼязкове / Динамічне / Відхилити» (accept іде через ТОЙ ЖЕ
// валідатор). Підсумки дня + лічильник «невидимого ШІ».
// Демо-шлях: «Згенерувати 3 доби» → «Прогнати AI-день» → картки.

type Proposal = {
  id: number
  pattern: { approx_time?: string; sequence?: { device: string; action: string }[]
    streak?: number; days?: string[] } & Record<string, unknown>
  explanation: string
  confidence: number
  streak: number
  day_class: 'weekday' | 'weekend' | 'mixed'
  suggested_rule: { name?: string; trigger?: any; actions?: any[] }
  status: 'pending' | 'accepted' | 'rejected'
  accepted_as?: string
  created?: string
}

const DAY_CLASS_LABELS: Record<string, string> = {
  weekday: 'Weekdays', weekend: 'Weekends', mixed: 'Every day',
}

function cronShort(cron: string): string {
  const parts = (cron ?? '').trim().split(/\s+/)
  if (parts.length < 5) return cron
  const dow = parts[4]
  const when = dow === '1-5' ? 'Mon–Fri' : dow === '6,0' || dow === '0,6' ? 'Sat–Sun' : 'Every day'
  return `${when} ${parts[1]}:${parts[0]}`
}

export default function Habits() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canAccept = can(me, 'module:rules', 'create_rule')
  // issue #50: генерація історії / прогін AI-дня — фічі симуляції (демо-керування)
  const canSim = !!me?.permissions.sim
  const isOwner = me?.role === 'owner'
  const { data: settings, refetch: refetchSettings } = useQuery<{ llm_descriptions: boolean }>({
    queryKey: ['settings'], queryFn: () => api.get('/settings') })
  const { data: proposals, refetch } = useQuery<Proposal[]>({
    queryKey: ['habits'], queryFn: () => api.get('/habits/proposals') })
  const { data: summaries, refetch: refetchSum } = useQuery<any>({
    queryKey: ['habit-summaries'], queryFn: () => api.get('/habits/summaries') })
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const { data: snap } = useRooms()
  const devices: DeviceEntry[] = useMemo(() => deviceEntries(snap), [snap])

  const doIt = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setNote(null)
    try {
      await fn()
      setNote('✓ ' + msg)
      refetch(); refetchSum(); refetchSettings()
    } catch (e: any) {
      setNote('✗ ' + englishError(e?.data?.detail ?? e?.message, 'The operation failed.'))
    } finally { setBusy(false) }
  }

  const pending = (proposals ?? []).filter((p) => p.status === 'pending')
  const history = (proposals ?? []).filter((p) => p.status !== 'pending')

  return (
    <div>
      <div className="sec-title">══════ <b>HABIT MINER</b> ══════</div>

      <div className="rule-ctrl" style={{ marginBottom: 12 }}>
        {canSim && (
          <button className="btn" disabled={busy}
            onClick={() => doIt(() => api.post('/sim/generate_history', { days: 3 }),
              'Generated 3 days of history (LLM jobs skipped).')}>
            ▶ GENERATE 3 DAYS OF HISTORY
          </button>
        )}
        {canSim && (
          <button className="btn" disabled={busy}
            onClick={() => doIt(() => api.post('/habits/run-daily', {}),
              'AI day completed: digest + habits + optimizer + calendar.')}>
            ⟲ RUN AI DAY
          </button>
        )}
        <button
          className={`btn ${settings?.llm_descriptions ? 'ghost' : 'is-active'}`}
          style={{ fontSize: 11 }}
          title={isOwner
            ? 'LLM descriptions: explanations and daily summaries are written by the model (≈1 call per item). Deterministic: human-readable template text, 0 tokens.'
            : 'Only the Owner can change this setting.'}
          disabled={busy || !isOwner}
          onClick={() => doIt(
            () => api.put('/settings', { llm_descriptions: !settings?.llm_descriptions }),
            settings?.llm_descriptions
              ? 'LLM descriptions OFF → deterministic template text (0 tokens).'
              : 'LLM descriptions ON → the model writes explanations.')}>
          AI DESCRIPTIONS: {settings?.llm_descriptions ? '🤖 LLM' : '⌨️ DETERMINISTIC'}
        </button>
        {!isOwner && <span className="dim">owner only</span>}
        {canSim && <span className="dim">Demo flow: history → AI day → proposals below</span>}
      </div>
      {note && <div className={note.startsWith('✓') ? 'ok-note' : 'err-list'} style={{ marginBottom: 10 }}>{note}</div>}

      <div className="sub-h" style={{ marginBottom: 8 }}>
        PROPOSALS ({pending.length}) — accepted through the rule validator
      </div>
      {pending.length === 0 && (
        <div className="card dim" style={{ marginBottom: 14 }}>
          No proposals yet. A stable habit means the same actions in the same 15-minute
          window for at least 3 consecutive days. Generate history and run the AI day.
        </div>
      )}
      <div className="habit-grid" style={{ marginBottom: 18 }}>
        {pending.map((p) => <HabitCard key={p.id} p={p} devices={devices}
          canAccept={canAccept}
          busy={busy}
          onAccept={(as_type) => doIt(
            () => api.post(`/habits/proposals/${p.id}/accept`, { as_type }),
            `Accepted as ${as_type} → rule created.`)}
          onReject={() => doIt(
            () => api.post(`/habits/proposals/${p.id}/reject`, {}),
            'Rejected (7 virtual-day cooldown).')} />)}
      </div>

      {history.length > 0 && (<>
        <div className="sub-h" style={{ marginBottom: 8 }}>DECISION HISTORY</div>
        <div className="habit-grid" style={{ marginBottom: 18 }}>
          {history.map((p) => (
            <div key={p.id} className={`habit-card ${p.status}`}>
              <div className="habit-head">
                <b>{cronShort(p.suggested_rule?.trigger?.cron ?? '')}</b>
                <span className={`tag ${p.status === 'accepted' ? 'learned' : ''}`}>{p.status}</span>
                {p.accepted_as && <span className="tag">{p.accepted_as}</span>}
              </div>
              <div className="habit-seq">
                {actionsHuman(devices, p.pattern?.sequence ?? [])}
              </div>
            </div>
          ))}
        </div>
      </>)}

      <div className="sec-title">══════ <b>DAILY SUMMARIES</b> ══════</div>
      {summaries?.ai_stats && (
        <div className="row" style={{ marginBottom: 10 }}>
          <span className="badge">AI calls: {summaries.ai_stats.calls ?? 0}</span>
          <span className="badge">~{summaries.ai_stats.tokens_est ?? 0} tokens</span>
          <span className="badge">descriptions: {summaries.llm_descriptions === false ? 'template (0 tokens)' : 'LLM'}</span>
          {summaries.ai_stats.available === false && (
            <span className="badge" style={{ color: 'var(--amber)' }}>AI offline → fallback</span>)}
        </div>
      )}
      {(summaries?.days ?? []).length === 0 && (
        <div className="card dim">Summaries appear after the AI day (23:00 virtual time
          or when you click “Run AI Day”).</div>
      )}
      {(summaries?.days ?? []).map((d: any) => (
        <div key={d.date} className="summary-item">
          <div className="d">{d.date}</div>
          <div className="t">{humanizeDeviceActionText(d.text, devices) || '—'}</div>
        </div>
      ))}
    </div>
  )
}

function HabitCard({ p, devices, canAccept, busy, onAccept, onReject }:
  { p: Proposal; devices: DeviceEntry[]; canAccept: boolean; busy: boolean
    onAccept: (t: 'mandatory' | 'dynamic') => void; onReject: () => void }) {
  const filled = Math.round((p.confidence ?? 0) * 10)
  return (
    <div className="habit-card">
      <div className="habit-head">
        <b>{p.pattern?.approx_time ?? '?'}</b>
         <span className="tag">{DAY_CLASS_LABELS[p.day_class] ?? p.day_class}</span>
         <span className="streak">🔥 {p.streak} consecutive days</span>
      </div>
      <div className="conf-bar" title={`confidence ${p.confidence}`}>
        {Array.from({ length: 10 }, (_, i) => (
          <i key={i} className={i < filled ? 'f' : ''} />))}
      </div>
      <div className="habit-seq">
        {actionsHuman(devices, p.pattern?.sequence ?? [])}
      </div>
       <div style={{ fontSize: 13, margin: '6px 0' }}>
         {englishError(humanizeDeviceActionText(p.explanation, devices),
           'A recurring pattern was detected.')}
       </div>
      {(p.pattern?.days ?? []).length > 0 && (
        <div className="dim" style={{ fontSize: 11.5 }}>
          Observed on: {(p.pattern?.days ?? []).join(', ')}
        </div>
      )}
      {canAccept ? (
        <div className="habit-btns">
          <button className="btn" disabled={busy} onClick={() => onAccept('mandatory')}>
            MANDATORY
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => onAccept('dynamic')}>
            DYNAMIC
          </button>
          <button className="btn ghost" disabled={busy} onClick={onReject}>✕ Reject</button>
        </div>
      ) : (
        <div className="dim" style={{ marginTop: 8, fontSize: 12.5 }}>
          <Pix name="warning" state="warn" size={12} /> create_rule permission required
        </div>
      )}
    </div>
  )
}
