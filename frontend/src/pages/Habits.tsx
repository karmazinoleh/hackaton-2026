import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, can, MeDto } from '../api/client'
import { Pix } from '../pix'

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

const DAY_CLASS_UA: Record<string, string> = {
  weekday: 'будні', weekend: 'вихідні', mixed: 'щодня',
}

function cronShort(cron: string): string {
  const parts = (cron ?? '').trim().split(/\s+/)
  if (parts.length < 5) return cron
  const dow = parts[4]
  const when = dow === '1-5' ? 'пн–пт' : dow === '6,0' || dow === '0,6' ? 'сб–нд' : 'щодня'
  return `${when} ${parts[1]}:${parts[0]}`
}

export default function Habits() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canAccept = can(me, 'module:rules', 'create_rule')
  const { data: proposals, refetch } = useQuery<Proposal[]>({
    queryKey: ['habits'], queryFn: () => api.get('/habits/proposals') })
  const { data: summaries, refetch: refetchSum } = useQuery<any>({
    queryKey: ['habit-summaries'], queryFn: () => api.get('/habits/summaries') })
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)

  const doIt = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true); setNote(null)
    try {
      await fn()
      setNote('✓ ' + msg)
      refetch(); refetchSum()
    } catch (e: any) {
      setNote('✗ ' + (e?.data?.detail ?? e?.message ?? 'помилка'))
    } finally { setBusy(false) }
  }

  const pending = (proposals ?? []).filter((p) => p.status === 'pending')
  const history = (proposals ?? []).filter((p) => p.status !== 'pending')

  return (
    <div>
      <div className="sec-title">══════ <b>ЗВИЧА-МАЙНЕР</b> ══════</div>

      <div className="rule-ctrl" style={{ marginBottom: 12 }}>
        <button className="btn" disabled={busy}
          onClick={() => doIt(() => api.post('/sim/generate_history', { days: 3 }),
            '3 доби історії згенеровано (LLM-задачі скипнуті)')}>
          ▶ ЗГЕНЕРУВАТИ 3 ДОБИ ІСТОРІЇ
        </button>
        <button className="btn" disabled={busy}
          onClick={() => doIt(() => api.post('/habits/run-daily', {}),
            'AI-день прогнано: дайджест + звича + оптимізатор + календар')}>
          ⟲ ПРОГНАТИ AI-ДЕНЬ
        </button>
        <span className="dim">демо-шлях: історія → AI-день → картки нижче</span>
      </div>
      {note && <div className={note.startsWith('✓') ? 'ok-note' : 'err-list'} style={{ marginBottom: 10 }}>{note}</div>}

      <div className="sub-h" style={{ marginBottom: 8 }}>
        ПРОПОЗИЦІЇ ({pending.length}) — приймаються через валідатор правил
      </div>
      {pending.length === 0 && (
        <div className="card dim" style={{ marginBottom: 14 }}>
          Поки нема пропозицій. Стабільна звича = однакові дії в один 15-хв бакет
          строго ≥ 3 доби поспіль. Згенеруй історію і прогони AI-день.
        </div>
      )}
      <div className="habit-grid" style={{ marginBottom: 18 }}>
        {pending.map((p) => <HabitCard key={p.id} p={p} canAccept={canAccept}
          busy={busy}
          onAccept={(as_type) => doIt(
            () => api.post(`/habits/proposals/${p.id}/accept`, { as_type }),
            `прийнято як ${as_type} → правило створено`)}
          onReject={() => doIt(
            () => api.post(`/habits/proposals/${p.id}/reject`, {}),
            'відхилено (кулдаун 7 віртуальних діб)')} />)}
      </div>

      {history.length > 0 && (<>
        <div className="sub-h" style={{ marginBottom: 8 }}>ІСТОРІЯ РІШЕНЬ</div>
        <div className="habit-grid" style={{ marginBottom: 18 }}>
          {history.map((p) => (
            <div key={p.id} className={`habit-card ${p.status}`}>
              <div className="habit-head">
                <b>{cronShort(p.suggested_rule?.trigger?.cron ?? '')}</b>
                <span className={`tag ${p.status === 'accepted' ? 'learned' : ''}`}>{p.status}</span>
                {p.accepted_as && <span className="tag">{p.accepted_as}</span>}
              </div>
              <div className="habit-seq">
                {(p.pattern?.sequence ?? []).map((s) => `${s.device}.${s.action}`).join(' → ')}
              </div>
            </div>
          ))}
        </div>
      </>)}

      <div className="sec-title">══════ <b>ПІДСУМКИ ДНЯ</b> ══════</div>
      {summaries?.ai_stats && (
        <div className="row" style={{ marginBottom: 10 }}>
          <span className="badge">невидимий ШІ: {summaries.ai_stats.calls ?? 0} викликів</span>
          <span className="badge">~{summaries.ai_stats.tokens_est ?? 0} токенів</span>
          {summaries.ai_stats.available === false && (
            <span className="badge" style={{ color: 'var(--amber)' }}>AI офлайн → fallback</span>)}
        </div>
      )}
      {(summaries?.days ?? []).length === 0 && (
        <div className="card dim">Підсумки зʼявляться після AI-дня (23:00 за віртуальним
          часом або кнопкою «Прогнати AI-день»).</div>
      )}
      {(summaries?.days ?? []).map((d: any) => (
        <div key={d.date} className="summary-item">
          <div className="d">{d.date}</div>
          <div className="t">{d.text || '—'}</div>
        </div>
      ))}
    </div>
  )
}

function HabitCard({ p, canAccept, busy, onAccept, onReject }:
  { p: Proposal; canAccept: boolean; busy: boolean
    onAccept: (t: 'mandatory' | 'dynamic') => void; onReject: () => void }) {
  const filled = Math.round((p.confidence ?? 0) * 10)
  return (
    <div className="habit-card">
      <div className="habit-head">
        <b>{p.pattern?.approx_time ?? '?'}</b>
        <span className="tag">{DAY_CLASS_UA[p.day_class] ?? p.day_class}</span>
        <span className="streak">🔥 {p.streak} поспіль</span>
      </div>
      <div className="conf-bar" title={`confidence ${p.confidence}`}>
        {Array.from({ length: 10 }, (_, i) => (
          <i key={i} className={i < filled ? 'f' : ''} />))}
      </div>
      <div className="habit-seq">
        {(p.pattern?.sequence ?? []).map((s) => `${s.device}.${s.action}`).join(' → ')}
      </div>
      <div style={{ fontSize: 13, margin: '6px 0' }}>{p.explanation}</div>
      {(p.pattern?.days ?? []).length > 0 && (
        <div className="dim" style={{ fontSize: 11.5 }}>
          спостереження: {(p.pattern?.days ?? []).join(', ')}
        </div>
      )}
      {canAccept ? (
        <div className="habit-btns">
          <button className="btn" disabled={busy} onClick={() => onAccept('mandatory')}>
            ОБОВʼЯЗКОВЕ
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => onAccept('dynamic')}>
            ДИНАМІЧНЕ
          </button>
          <button className="btn ghost" disabled={busy} onClick={onReject}>✕ відхилити</button>
        </div>
      ) : (
        <div className="dim" style={{ marginTop: 8, fontSize: 12.5 }}>
          <Pix name="warning" state="warn" size={12} /> потрібне право create_rule
        </div>
      )}
    </div>
  )
}
