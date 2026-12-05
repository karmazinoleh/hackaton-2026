import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, can, MeDto } from '../api/client'
import { useRooms } from '../api/live'
import { actionsHuman, deviceEntries, deviceName, deviceType,
         fieldLabel, valueLabel, DeviceEntry } from '../api/labels'
import { RuleEditorDialog, RuleDto } from '../components/RuleEditorDialog'
import { Pix } from '../pix'
import { englishError, englishOptimizerText, englishText } from '../i18n'

// ── ПРАВИЛА (A1a) ──────────────────────────────────────────────────
// Список з бейджами mandatory/dynamic · toggle is_active · лог виконань
// по кліку. Сам редактор — спільний RuleEditorDialog (components/) —
// той самий діалог, що відкривається з інших вкладок без переходу сюди.

// математичні символи операторів (JSON-контракт — eq/gt/…, SPEC §6)
const OP_SYMBOL: Record<string, string> = {
  eq: '=', ne: '≠', gt: '>', lt: '<', gte: '≥', lte: '≤', in: '∈',
}
const DAY_LBL = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

// ── людське представлення тригера/дій ───────────────────────────
function cronHuman(cron: string): string {
  const parts = cron.trim().split(/\s+/)
  if (parts.length < 5) return cron
  const [m, h, , , dow] = parts
  const time = `${h.length === 2 ? h : '0' + h}:${m.length === 2 ? m : '0' + m}`
  let when = 'Every day'
  if (dow === '1-5' || dow === '1,2,3,4,5') when = 'Mon–Fri'
  else if (dow === '6,0' || dow === '0,6') when = 'Sat–Sun'
  else if (dow === '*') when = 'Every day'
  else when = dow.split(',').map((d) => DAY_LBL[Number(d) % 7] ?? d).join(',')
  return `${when} at ${time}`
}

function trigHuman(r: RuleDto, devices: DeviceEntry[], manifests: any): string {
  const t = r.trigger ?? {}
  if (t.kind === 'time') return `⏰ ${cronHuman(t.cron ?? '')}`
  if (t.kind === 'telemetry') {
    const man = manifests?.[deviceType(devices, t.device)] ?? {}
    return `📡 ${deviceName(devices, t.device)} · ${fieldLabel(man, t.field)} ` +
      `${OP_SYMBOL[t.op] ?? t.op} ${valueLabel(t.value)}`
  }
  return '?'
}

function guardHuman(g: any): { label: string; cls: string } | null {
  if (!g) return null
  const src = g.source ?? 'learning'
  if (src === 'learned') return { label: `Guard: learned automatically (${g.samples ?? '?'} days)`, cls: 'learned' }
  if (src === 'manual') return { label: 'Guard: set manually', cls: 'dynamic' }
  return { label: `Guard: learning (${g.samples ?? 0} snapshots)`, cls: 'learning' }
}

export default function Rules() {
  const { data: me } = useQuery<MeDto>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const canEdit = can(me, 'module:rules', 'create_rule')
  const { data: rulesRaw } = useQuery<any[]>({ queryKey: ['rules'], queryFn: () => api.get('/rules') })
  const rules: RuleDto[] = rulesRaw ?? []
  const { data: snap } = useRooms()
  const { data: manifests } = useQuery<any>({ queryKey: ['manifests'], queryFn: () => api.get('/devices/manifests') })
  const qc = useQueryClient()

  // діалог редактора: null = нове правило, string = редагування по id
  const [editing, setEditing] = useState<string | null | undefined>(undefined)
  const [errors, setErrors] = useState<string[] | null>(null)
  const [okNote, setOkNote] = useState<string | null>(null)
  const [logOf, setLogOf] = useState<{ id: string; name: string } | null>(null)
  const [busy, setBusy] = useState(false)

  // deep-link зі сторінки девайса: /rules?edit=<rule_id> одразу відкриває діалог
  const [sp, setSp] = useSearchParams()
  const editParam = sp.get('edit')

  const devices: DeviceEntry[] = useMemo(() => deviceEntries(snap), [snap])

  const act = async (fn: () => Promise<unknown>, note?: string) => {
    setBusy(true); setErrors(null); setOkNote(null)
    try { await fn(); if (note) setOkNote(note); qc.invalidateQueries({ queryKey: ['rules'] }) }
    catch (e: any) {
      setErrors((e?.data?.errors ?? [e?.data?.detail ?? e?.message]).map(
        (x: unknown) => englishError(x, 'The operation failed. Please review the rule.')))
    }
    finally { setBusy(false) }
  }

  const patch = (id: string, body: Record<string, unknown>, note: string) =>
    act(() => api.patch(`/rules/${id}`, body), note)

  // deep-link /rules?edit=<rule_id>: одне відкриття редактора на параметр
  const editSeen = useMemo(() => ({} as Record<string, boolean>), [])
  useEffect(() => {
    if (!editParam || !rules.length || editSeen[editParam]) return
    editSeen[editParam] = true
    if (rules.some((r) => r.id === editParam) && canEdit) setEditing(editParam)
    setSp({}, { replace: true })
  }, [editParam, rules.length, canEdit])  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div>
      <div className="sec-title">══════ <b>RULES</b> ══════
        <span style={{ float: 'right' }}>
          {rules.filter((r) => r.is_active).length} active · {rules.length} total
        </span>
      </div>

      {canEdit && (
        <div className="rule-ctrl" style={{ marginBottom: 12 }}>
          <button className="btn" onClick={() => setEditing(null)}>
            + NEW RULE
          </button>
          <span className="dim">Rules are validated before saving (POST /rules/validate)</span>
        </div>
      )}
      {!canEdit && <div className="dim" style={{ marginBottom: 12 }}>
        ✗ Editing unavailable: create_rule permission required (demo: Mark has read-only access)
      </div>}

      <div className="rule-list">
        {rules.map((r) => {
          const g = guardHuman(r.context_guard)
          return (
            <div key={r.id} className={`rule-card${r.is_active ? '' : ' inactive'}`}>
              <div className="rule-head">
                <b>{englishText(r.name)}</b>
                <span className={`tag ${r.type}`}>{r.type === 'mandatory' ? 'MANDATORY' : 'DYNAMIC'}</span>
                <span className="tag origin">{r.origin}</span>
                {r.mode && <span className="tag">{r.mode}</span>}
                {r.validity?.date && <span className="tag dynamic">One-time: {r.validity.date}</span>}
                {r.priority >= 100 && <span className="tag">Safety · p{r.priority}</span>}
              </div>
              <div className="rule-when">{trigHuman(r, devices, manifests)}</div>
              <div className="rule-actions-line">{actionsHuman(devices, r.actions)}</div>
              <div className="rule-tags">
                {g && <span className={`tag ${g.cls}`}>{g.label}</span>}
                {r.explanation && <span className="tag">{englishOptimizerText(r.explanation)}</span>}
              </div>
              {canEdit && (
                <div className="rule-ctrl">
                  <button disabled={busy}
                    onClick={() => patch(r.id, { is_active: !r.is_active },
                      r.is_active ? 'Rule paused.' : 'Rule activated.')}>
                    {r.is_active ? '⏸ Pause' : '▶ Activate'}
                  </button>
                  <button onClick={() => setEditing(r.id)}>✎ Edit</button>
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ Execution log</button>
                  {r.type === 'dynamic' && (
                    <button disabled={busy}
                      onClick={() => act(() => api.post(`/rules/${r.id}/learn-guard`, {}), 'Guard updated from history.')}>
                      ⟳ Learn guard
                    </button>
                  )}
                  <button disabled={busy}
                    onClick={() => act(() => api.del(`/rules/${r.id}`), 'Rule deleted.')}>
                    ✕
                  </button>
                </div>
              )}
              {!canEdit && (
                <div className="rule-ctrl">
                  <button onClick={() => setLogOf({ id: r.id, name: r.name })}>☰ Execution log</button>
                </div>
              )}
            </div>
          )
        })}
      </div>

      {okNote && <div className="ok-note">{okNote}</div>}
      {errors && errors.length > 0 && (
        <ul className="err-list">
          {errors.map((e, i) => <li key={i}>{String(e)}</li>)}
        </ul>
      )}

      {/* ── редактор: спільний нативний <dialog> (null = нове правило) ── */}
      <RuleEditorDialog ruleId={editing} onClose={() => setEditing(undefined)} />

      {logOf && <ExecLog rule={logOf} devices={devices} onClose={() => setLogOf(null)} />}
    </div>
  )
}

// ── Execution log: transparent deterministic behavior ───────────
function execDetail(detail: any, devices: DeviceEntry[]): string {
  if (!detail) return ''
  if (typeof detail === 'string') return ` · ${detail}`
  if (detail.actions?.length) return ` · ${actionsHuman(devices, detail.actions)}`
  if (detail.precheck) return ` · pre-check: ${detail.precheck}`
  return ''
}

function ExecLog({ rule, devices, onClose }:
  { rule: { id: string; name: string }; devices: DeviceEntry[]; onClose: () => void }) {
  const { data } = useQuery<any[]>({
    queryKey: ['rule-exec', rule.id],
    queryFn: () => api.get(`/rules/${rule.id}/executions`),
  })
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <b>EXECUTION LOG</b>
          <div className="dim">{rule.name}</div>
        </div>
        <div style={{ marginTop: 10 }}>
          {(data ?? []).length === 0 && <div className="dim">No executions yet.</div>}
          {(data ?? []).map((e, i) => (
            <div key={i} className="logline">
              <span className="dim">{String(e.ts).slice(5, 16)}</span>{' '}
              <span className={`st-${e.status}`}>{e.status}</span>
              {execDetail(e.detail, devices)}
            </div>
          ))}
        </div>
        <div className="modal-actions">
          <button className="btn ghost" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}
