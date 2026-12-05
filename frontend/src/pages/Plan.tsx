import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, roomEn } from '../api/client'
import { useRooms } from '../api/live'
import { deviceIsOn, deviceStateText, DeviceActions } from '../components/DeviceCard'
import { TYPE_LABELS } from '../api/labels'
import { pixPath, pixForType, Pix } from '../pix'
import type { PixState } from '../pix'
import { englishText } from '../i18n'

// ── ПЛАН КВАРТИРИ (FE1, R6+R10) ────────────────────────────────────
// Геометрія — з БД: rooms.plan_rect (сітка 16×12) + devices.plan_pos
// (клітинки відносно кімнати). Клік на кімнату → /rooms/:id,
// клік на девайс → поповер швидких дій з маніфеста. Live — точкові
// WS-патчі кешу ['rooms'], без refetch снапшота.
// R6+R10 (#22): збільшені CELL/ICON + svg width:100% (скейл під
// контейнер) і кастомний hover-тултіп замість нативного <title>
// (браузерний зʼявляється ~1с — не вписується в AC «< 300 мс»).

const GW = 16, GH = 12
const CELL = 48
const ICON = 28              // піксель-іконка девайса у клітинці
const TIP_W = 345            // ширина тултіпа (для клампінга) — ×1.5 за фідбеком
const TIP_H = 140            // оцінка висоти (для фолбеку «над іконкою»)

type Rect = { x: number; y: number; w: number; h: number }

function pixStateFor(d: { type: string; state: Record<string, unknown> }): PixState {
  const s: any = d.state ?? {}
  if (d.type === 'smart_lock') return s.lock === 'unlocked' ? 'red' : 'on'
  if (d.type === 'window_sensor') return s.open ? 'warn' : 'off'
  return deviceIsOn(d as any) ? 'on' : 'off'
}

// коротке значення поруч з іконкою (сенсори/лічильники)
function pixValueText(d: { type: string; state: Record<string, unknown> }): string | null {
  const s: any = d.state ?? {}
  switch (d.type) {
    case 'temp_sensor': return `${Math.round(s.temp_c ?? 0)}°`
    case 'energy_meter': return `${s.current_w ?? 0} W`
    case 'water_meter': return s.current_lpm ? `${s.current_lpm} L/min` : null
    case 'battery': return `${Math.round(s.charge_pct ?? 0)}%`
    default: return null
  }
}

const FILL: Record<PixState, string> = {
  on: 'var(--green)', off: 'var(--dim)', warn: 'var(--amber)',
  blue: 'var(--blue)', red: 'var(--red)', text: 'currentColor',
}

export default function Plan() {
  const nav = useNavigate()
  const { data, isLoading } = useRooms()
  const { data: me } = useQuery<any>({ queryKey: ['me'], queryFn: () => api.get('/auth/me') })
  const [pop, setPop] = useState<{ devId: string; x: number; y: number } | null>(null)
  const [tip, setTip] = useState<{ devId: string; x: number; y: number } | null>(null)
  const [hoverRoom, setHoverRoom] = useState<string | number | null>(null)

  useEffect(() => {
    if (!pop && !tip) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      setTip(null)
      setPop(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [pop, tip])

  if (isLoading) return <div className="dim">… Loading floor plan</div>
  const rooms = data?.rooms ?? []
  const placed = rooms.filter((r) => r.plan_rect)
  const unplaced = rooms.filter((r) => !r.plan_rect)

  const openPop = (e: React.MouseEvent, devId: string) => {
    e.stopPropagation()
    setTip(null) // тултіп не висить над поповером
    const wrap = (e.currentTarget as Element).closest('.plan-wrap') as HTMLElement
    const b = (e.currentTarget as Element).getBoundingClientRect()
    const wb = wrap.getBoundingClientRect()
    setPop({
      devId,
      // R5: на вузьких екранах wrap вже вужчий за поповер — клампимо в межі
      // і не даємо від'ємного maxX (інакше поповер виходить за край плану).
      x: Math.min(Math.max(b.left - wb.left + 18, 8), Math.max(8, wb.width - 268)),
      y: Math.min(b.top - wb.top + 18, wb.height - 90),
    })
  }

  // hover-тултіп: позиція від прямокутника іконки — ПІД іконкою (там
  // найчастіше вільно), фолбек ВИЩЕ, кламп всередині .plan-wrap
  // (не перекриває сусідні іконки в ряду, не виїжджає за край)
  const showTip = (e: React.MouseEvent, devId: string) => {
    if (pop) return
    const wrap = (e.currentTarget as Element).closest('.plan-wrap') as HTMLElement
    if (!wrap) return
    const b = (e.currentTarget as Element).getBoundingClientRect()
    const wb = wrap.getBoundingClientRect()
    const x = Math.max(4, Math.min(b.left - wb.left, wb.width - TIP_W - 4))
    let y = b.bottom - wb.top + 6
    if (y + TIP_H > wb.height - 4) y = b.top - wb.top - (TIP_H + 8) // фолбек: над іконкою
    setTip({ devId, x, y: Math.max(4, y) })
  }

  const tipDev = tip ? rooms.flatMap((r) => r.devices).find((d) => d.id === tip.devId) : null
  const popDev = pop ? rooms.flatMap((r) => r.devices).find((d) => d.id === pop.devId) : null
  const popRoom = popDev ? rooms.find((r) => r.devices.some((d) => d.id === popDev.id)) : null

  return (
    <div>
      <div className="sec-title">══════ <b>FLOOR PLAN</b> ══════
        <span style={{ float: 'right' }}>
          {placed.length} rooms · {rooms.reduce((n, r) => n + r.devices.length, 0)} devices
        </span>
      </div>

      <div className="plan-wrap" onClick={() => setPop(null)}>
        <svg className="plan" width={GW * CELL} height={GH * CELL}
          viewBox={`0 0 ${GW * CELL} ${GH * CELL}`}>
          {placed.map((r) => {
            const rect = r.plan_rect as Rect
            const rx = rect.x * CELL, ry = rect.y * CELL
            const rw = rect.w * CELL, rh = rect.h * CELL
            const onCount = r.devices.filter(deviceIsOn).length
            const devsWithPos = r.devices.filter((d) => d.plan_pos)
            const noPos = r.devices.filter((d) => !d.plan_pos)
            return (
              <g key={r.id} className="plan-room" onClick={() => nav(`/rooms/${r.id}`)}
                onMouseEnter={() => setHoverRoom(r.id)}
                onMouseLeave={() => setHoverRoom((h) => h === r.id ? null : h)}>
                <rect className="room-body" x={rx} y={ry} width={rw} height={rh} />
                <text className="room-label" x={rx + 8} y={ry + 18}>
                  {roomEn(r.name)} · {onCount}/{r.devices.length}
                </text>
                {/* девайси без план-позиції — «кишока» кімнати (верхній правий кут) */}
                {noPos.map((d, i) => (
                  <g key={d.id} className="plan-dev" transform={
                    `translate(${rx + rw - (i + 1) * (ICON + 4)}, ${ry + 4})`}
                    onClick={(e) => openPop(e, d.id)}
                    onMouseEnter={(e) => showTip(e, d.id)}
                    onMouseLeave={() => setTip(null)}
                    aria-label={`${d.name}: ${deviceStateText(d)}`}>
                    {/* R5: невидимий hit-таргет на дотик навколо іконки */}
                    <rect x={-3} y={-3} width={ICON + 6} height={ICON + 6} fill="transparent" />
                    <path d={pixPath(pixForType(d.type))} transform={`scale(${ICON / 16})`}
                      fill={FILL[pixStateFor(d)]} />
                  </g>
                ))}
                {devsWithPos.map((d) => {
                  const ax = rx + (d.plan_pos!.x) * CELL + (CELL - ICON) / 2
                  const ay = ry + (d.plan_pos!.y) * CELL + (CELL - ICON) / 2
                  const val = pixValueText(d)
                  return (
                    <g key={d.id} className="plan-dev"
                      transform={`translate(${ax}, ${ay})`}
                      onClick={(e) => openPop(e, d.id)}
                      onMouseEnter={(e) => showTip(e, d.id)}
                      onMouseLeave={() => setTip(null)}
                      aria-label={`${d.name}: ${deviceStateText(d)}`}>
                      {/* R5: hit-таргет = уся клітинка сітки (CELL), не лише іконка */}
                      <rect x={-(CELL - ICON) / 2} y={-(CELL - ICON) / 2}
                        width={CELL} height={CELL} fill="transparent" />
                      <path d={pixPath(pixForType(d.type))} transform={`scale(${ICON / 16})`}
                        fill={FILL[pixStateFor(d)]} />
                      {val && (
                        <text x={ICON + 3} y={ICON / 2 + 4} fill="var(--dim)" fontSize={11}
                          style={{ pointerEvents: 'none' }}>{val}</text>
                      )}
                    </g>
                  )
                })}
              </g>
            )
          })}
          {/* хайлайт кімнати ПОВЕРХ усього: сусідній room-body, намальований
              пізніше, перекривав праву/нижню границю попередньої кімнати */}
          {placed.map((r) => {
            if (hoverRoom !== r.id) return null
            const rect = r.plan_rect as Rect
            return (
              <rect key={'hl-' + r.id} className="room-hl"
                x={rect.x * CELL} y={rect.y * CELL}
                width={rect.w * CELL} height={rect.h * CELL} />
            )
          })}
        </svg>

        {tip && tipDev && !pop && (
          <div className="plan-tip" style={{ left: Math.max(0, tip.x), top: tip.y }}>
            <div className="tip-head">
              <Pix name={pixForType(tipDev.type)}
                state={deviceIsOn(tipDev) ? 'on' : 'off'} size={21} />
              <b>{englishText(tipDev.name)}</b>
            </div>
            <div className="tip-type">{TYPE_LABELS[tipDev.type] ?? tipDev.type}</div>
            <div className="tip-state">{deviceStateText(tipDev)}</div>
          </div>
        )}

        {pop && popDev && (
          <div className="dev-pop" style={{ left: pop.x, top: pop.y }}
            onClick={(e) => e.stopPropagation()}>
            <div className="pop-head">
              <Pix name={pixForType(popDev.type)}
                state={deviceIsOn(popDev) ? 'on' : 'off'} size={16} />
                <b style={{ fontSize: 13.5 }}>{englishText(popDev.name)}</b>
              <button className="pop-close" onClick={() => setPop(null)}>✕</button>
            </div>
            <div className="dim" style={{ fontSize: 12.5, marginBottom: 6 }}>
              {deviceStateText(popDev)}
            </div>
            <DeviceActions dev={popDev} roomId={popRoom?.id} me={me as any} compact />
            {popRoom && (
              <a href={`/rooms/${popRoom.id}`}
                style={{ display: 'block', marginTop: 8, fontSize: 12.5 }}>
                To “{roomEn(popRoom.name)}” →
              </a>
            )}
          </div>
        )}
      </div>

      <div className="plan-legend">
        <span><i className="sw" style={{ background: 'var(--green)' }} />On</span>
        <span><i className="sw" style={{ background: 'var(--dim)' }} />Off</span>
        <span><i className="sw" style={{ background: 'var(--amber)' }} />Attention (window)</span>
        <span><i className="sw" style={{ background: 'var(--red)' }} />Door unlocked</span>
        <span className="dim">Click a room to open it · click a device for quick actions</span>
      </div>

      {unplaced.length > 0 && (
        <div className="plan-unplaced">
          <div className="sec-title">══════ <b>UNPLACED ROOMS</b> ══════</div>
          <div className="row">
            {unplaced.map((r) => (
              <button key={r.id} className="btn ghost"
                onClick={() => nav(`/rooms/${r.id}`)}>
                {roomEn(r.name)} · {r.devices.length}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
