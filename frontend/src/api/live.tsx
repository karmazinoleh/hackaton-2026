import { createContext, useCallback, useContext, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useHomeWs, WsMessage } from './ws'
import { api, clearToken, MeDto, RoomsSnap } from './client'

// Живий канал дому — ОДИН WS на все приложение (A5: точкові оновлення
// замість refetch снапшота на кожен тік):
//   device_state → патч одного девайса в кеші ['rooms']
//   tick         → патч ['sim'] (віртуальний час + total_w) без refetch
//   quick_prompt → глобальний sticky-банер арбітра «в один клік»
//   savings      → глобальний тост економії + кумулятив «Saved this week» (R1)
//   snapshot     → повний refetch ['rooms'] (рідкий, при реконект-логіці)

export interface QuickPrompt {
  id: number
  question: string
  options?: { value: string; label: string }[]
  fire_at?: string
}

interface LiveCtx {
  prompt: QuickPrompt | null
  answerPrompt: (value: string) => Promise<void>
  dismissPrompt: () => void
  saved: { explanation?: string; saved_pln?: number } | null
  dismissSaved: () => void
  totalW: number | null
  // R1: кумулятив «Saved this week» з WS-події savings (миттєво, без refetch)
  weekSavings: { week_pln: number; today_pln: number } | null
}

const Ctx = createContext<LiveCtx | null>(null)

function patchDeviceState(snap: RoomsSnap, deviceId: string, state: Record<string, unknown>): RoomsSnap {
  return {
    ...snap,
    rooms: snap.rooms.map((r) => ({
      ...r,
      devices: r.devices.map((d) => (d.id === deviceId ? { ...d, state } : d)),
    })),
  }
}

export function LiveProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient()
  const [prompt, setPrompt] = useState<QuickPrompt | null>(null)
  const [saved, setSaved] = useState<LiveCtx['saved']>(null)
  const [weekSavings, setWeekSavings] = useState<LiveCtx['weekSavings']>(null)
  const [totalW, setTotalW] = useState<number | null>(null)

  const onMessage = useCallback((m: WsMessage) => {
    switch (m.type) {
      case 'device_state': {
        const { id, state } = m.data as { id: string; state: Record<string, unknown> }
        qc.setQueryData<RoomsSnap>(['rooms'], (old) =>
          old ? patchDeviceState(old, id, state) : old)
        break
      }
      case 'tick': {
        const { now, total_w } = m.data as { now: string; total_w: number }
        setTotalW(total_w ?? null)
        qc.setQueryData<any>(['sim'], (old: any) => (old ? { ...old, now } : old))
        break
      }
      case 'quick_prompt':
        setPrompt(m.data as unknown as QuickPrompt)
        break
      case 'precheck_resolved':
        setPrompt(null)
        break
      case 'savings': {
        const d = m.data as { saved_pln?: number; week_pln?: number; today_pln?: number }
        setSaved(m.data as LiveCtx['saved'])
        if (d.week_pln != null) {
          setWeekSavings({ week_pln: d.week_pln, today_pln: d.today_pln ?? d.saved_pln ?? 0 })
        }
        break
      }
      case 'snapshot':
        qc.invalidateQueries({ queryKey: ['rooms'] })
        break
      // живі події модулів: списки оновлюються без refetch-кнопок
      case 'device_added':
      case 'device_moved':
      case 'device_removed':
        qc.invalidateQueries({ queryKey: ['rooms'] })
        break
      case 'device_type_imported':
      case 'device_type_removed':
        qc.invalidateQueries({ queryKey: ['device-types'] })
        qc.invalidateQueries({ queryKey: ['rooms'] })
        break
      case 'rule_created':
        qc.invalidateQueries({ queryKey: ['rules'] })
        break
      case 'habits_ready':
        qc.invalidateQueries({ queryKey: ['habits'] })
        qc.invalidateQueries({ queryKey: ['habit-summaries'] })
        break
      case 'calendar_proposals':
        qc.invalidateQueries({ queryKey: ['calendar-proposals'] })
        break
      case 'plan_switched':
        qc.invalidateQueries({ queryKey: ['benchmark'] })
        qc.invalidateQueries({ queryKey: ['savings'] })
        qc.invalidateQueries({ queryKey: ['savings-summary'] })
        setWeekSavings(null) // після перемикання плану суму рахує свіжий refetch
        break
      // N3 (#32): ключ самознищився — оновити список в Access; якщо це МОЯ
      // key-сесія, наступний запит і так дасть 401 (auto-logout у client.ts),
      // але проактивно повертаємо на логін одразу.
      case 'key_expired': {
        qc.invalidateQueries({ queryKey: ['keys'] })
        const me = qc.getQueryData<MeDto & { session_kind?: string }>(['me'])
        const expired = (m.data as { keys?: { user_id?: number }[] }).keys ?? []
        if (me && me.session_kind === 'key' &&
            expired.some((k) => k.user_id === me.id)) {
          clearToken()
          window.location.reload()
        }
        break
      }
      case 'arbitration':
        // нове рішення арбітра (N2) → рядок з'являється в журналі Reports миттєво
        qc.invalidateQueries({ queryKey: ['arbitrations'] })
        break
    }
  }, [qc])

  useHomeWs(onMessage)

  const answerPrompt = useCallback(async (value: string) => {
    if (!prompt) return
    await fetch('/api/chat/prompts/' + prompt.id + '/answer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answer: value }),
    }).catch(() => { /* тост про помилку — SIL, FE0 */ })
    setPrompt(null)
  }, [prompt])

  const value: LiveCtx = {
    prompt,
    answerPrompt,
    dismissPrompt: () => setPrompt(null),
    saved,
    dismissSaved: () => setSaved(null),
    totalW,
    weekSavings,
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useLive(): LiveCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useLive must be called inside LiveProvider.')
  return ctx
}

// ── спільні хуки даних (єдині кеш-ключі на весь app) ─────────────
// LiveProvider патчить ['rooms'] і ['sim'] по WS — сторінки просто
// читають кеш, жодних локальних станів-дублікатів.

export function useRooms() {
  return useQuery<RoomsSnap>({ queryKey: ['rooms'], queryFn: () => api.get('/rooms') })
}

export function useSim() {
  return useQuery<any>({ queryKey: ['sim'], queryFn: () => api.get('/sim/time'),
    refetchInterval: 10000 })
}
