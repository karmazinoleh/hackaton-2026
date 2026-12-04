// Мінімальний API-клієнт фундаменту. X-User-Id = перемикач демо-користувача (RBAC).
export function currentUserId(): number {
  const v = localStorage.getItem('sh_uid')
  return v ? Number(v) : 1
}

export function setUser(id: number) {
  localStorage.setItem('sh_uid', String(id))
  window.location.reload()
}

async function req(method: string, path: string, body?: unknown) {
  const r = await fetch(`/api${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-User-Id': String(currentUserId()) },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw Object.assign(new Error('API error'), { status: r.status, data })
  return data
}

export const api = {
  get: (p: string) => req('GET', p),
  post: (p: string, b?: unknown) => req('POST', p, b ?? {}),
  patch: (p: string, b?: unknown) => req('PATCH', p, b ?? {}),
  del: (p: string) => req('DELETE', p),
}

export interface DeviceDto {
  id: string
  name: string
  type: string
  state: Record<string, unknown>
  actions?: Record<string, { params?: Record<string, unknown> }>
}

export interface RoomDto {
  id: number
  name: string
  devices: DeviceDto[]
}
