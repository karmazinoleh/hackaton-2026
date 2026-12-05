import { useEffect, useRef } from 'react'

export type WsMessage = { type: string; data: Record<string, unknown> }

// Живий канал дому: WS підключається один раз, повідомлення -> onMessage.
// Автоперепідключення з backoff: якщо бекенд/proxy рестартував у момент
// завантаження сторінки, канал підніметься сам (без цього лям-лог мертвий).
export function useHomeWs(onMessage: (m: WsMessage) => void) {
  const ref = useRef(onMessage)
  ref.current = onMessage

  useEffect(() => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    let ws: WebSocket | null = null
    let closed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let attempt = 0

    const connect = () => {
      ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.onmessage = (e) => {
        try {
          ref.current(JSON.parse(e.data))
        } catch {
          /* ignore */
        }
      }
      ws.onopen = () => { attempt = 0 }
      ws.onclose = () => {
        if (closed) return
        attempt += 1
        timer = setTimeout(connect, Math.min(500 * attempt, 4000))
      }
    }
    connect()
    return () => {
      closed = true
      if (timer) clearTimeout(timer)
      ws?.close()
    }
  }, [])
}
