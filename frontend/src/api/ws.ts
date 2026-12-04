import { useEffect, useRef } from 'react'

export type WsMessage = { type: string; data: Record<string, unknown> }

// Живий канал дому: WS підключається один раз, повідомлення -> onMessage
export function useHomeWs(onMessage: (m: WsMessage) => void) {
  const ref = useRef(onMessage)
  ref.current = onMessage

  useEffect(() => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${proto}://${location.host}/ws`)
    ws.onmessage = (e) => {
      try {
        ref.current(JSON.parse(e.data))
      } catch {
        /* ignore */
      }
    }
    return () => ws.close()
  }, [])
}
