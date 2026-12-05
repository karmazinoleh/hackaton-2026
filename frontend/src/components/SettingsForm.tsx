import { useEffect, useState } from 'react'
import { api } from '../api/client'

/* ⚙-редактор налаштувань девайса (A7): поля рендеряться з manifest.settings
   (number/enum/bool — той самий формат, що кнопки карток). Спільний для
   FridgeTest і dev-панелі «🛠 девайси». PATCH /devices/{id}/config +
   reset-config; помилки 422/400/403 показуються inline. */

export interface FieldSchema {
  type?: string
  values?: (string | number)[]
  min?: number
  max?: number
  default?: number | string | boolean
  label?: string
}

export default function SettingsForm({ devId, dev, onApplied }: {
  devId: string
  dev: { config: Record<string, unknown>; settings: Record<string, FieldSchema> } | undefined
  onApplied?: () => void
}) {
  const settings = dev?.settings ?? {}
  const config = dev?.config ?? {}
  const [vals, setVals] = useState<Record<string, number | string | boolean>>({})
  const [err, setErr] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)

  // ресинхронізація локальних значень при зміні девайса/конфігу
  useEffect(() => {
    const v: Record<string, number | string | boolean> = {}
    for (const [k, sch] of Object.entries(settings))
      v[k] = (config[k] as never) ?? (sch.default as never) ?? 0
    setVals(v)
    setErr(null)
    setNote(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [devId, dev])

  const errText = (e: any): string => {
    const d = e?.data?.detail
    if (typeof d === 'string') return d
    if (d?.errors) return `${d.error ?? 'VALIDATION_FAILED'}: ${d.errors.join('; ')}`
    return e?.message ?? 'невідома помилка'
  }

  const apply = async () => {
    try {
      const res: any = await api.patch(`/devices/${devId}/config`, vals)
      setErr(null)
      setNote(`застосовано: ${JSON.stringify(res.config).slice(0, 70)}…`)
      onApplied?.()
    } catch (e: any) {
      setErr(errText(e))
    }
  }

  const reset = async () => {
    try {
      const res: any = await api.post(`/devices/${devId}/reset-config`)
      setErr(null)
      setNote(`скинуто до заводських: ${JSON.stringify(res.config).slice(0, 70)}…`)
      onApplied?.()
    } catch (e: any) {
      setErr(errText(e))
    }
  }

  if (Object.keys(settings).length === 0)
    return <div className="dim">цей тип не має налаштовуваних фіч (PATCH → 400)</div>

  return (
    <div>
      {Object.entries(settings).map(([k, sch]) => (
        <div className="step" key={k} style={{ marginTop: 4 }}>
          <span className="dim" style={{ minWidth: 180 }}>{sch.label ?? k}</span>
          {sch.type === 'enum' && (
            <span className="seg">
              {(sch.values ?? []).map((v) => (
                <button key={String(v)} className={vals[k] === v ? 'active' : ''}
                        onClick={() => setVals((s) => ({ ...s, [k]: v }))}>
                  {String(v)}
                </button>
              ))}
            </span>
          )}
          {sch.type === 'bool' && (
            <button className="btn ghost"
                    onClick={() => setVals((s) => ({ ...s, [k]: !s[k] }))}>
              {vals[k] ? 'увімкнено' : 'вимкнено'}
            </button>
          )}
          {(!sch.type || sch.type === 'number') && (
            <input type="number" min={sch.min} max={sch.max}
                   value={Number(vals[k] ?? 0)}
                   onChange={(e) => setVals((s) => ({ ...s, [k]: Number(e.target.value) }))} />
          )}
        </div>
      ))}
      <div className="row" style={{ marginTop: 10 }}>
        <button className="btn" onClick={apply}>Застосувати (PATCH config)</button>
        <button className="btn ghost" onClick={reset}>Reset</button>
      </div>
      {err && <div className="dev-err">⚠ {err}</div>}
      {note && <div className="step-note">✓ {note}</div>}
    </div>
  )
}
