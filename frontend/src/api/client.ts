// API-клієнт. E3: автентифікація через login-сесію (Bearer-токен),
// «підключення до акаунта» — POST /auth/attach на боці сервера.
// Протермінований токен -> 401 -> очистка і повернення на сторінку логіну.

export function currentToken(): string | null {
  return localStorage.getItem('sh_token')
}

export function setToken(t: string): void {
  localStorage.setItem('sh_token', t)
  localStorage.removeItem('sh_uid') // старий demo-перемикач більше не потрібен
}

export function clearToken(): void {
  localStorage.removeItem('sh_token')
  localStorage.removeItem('sh_uid')
}

export async function attachUser(id: number): Promise<void> {
  await api.post('/auth/attach', { user_id: id })
  window.location.reload() // простий спосіб переініціалізувати всі запити
}

export async function logout(): Promise<void> {
  try {
    await api.post('/auth/logout') // сесію відкликано на сервері
  } catch {
    // навіть якщо запит впав — локальний токен все одно прибираємо
  }
  clearToken()
  window.location.reload()
}

async function req(method: string, path: string, body?: unknown) {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  const t = currentToken()
  if (t) headers.Authorization = `Bearer ${t}`
  const r = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await r.json().catch(() => ({}))
  // сесія протермінована/відкликана -> чесно на сторінку логіну
  // (крім самого /auth/login — там 401 означає «невірний пароль»)
  if (r.status === 401 && t && !path.startsWith('/auth/login')) {
    clearToken()
    window.location.reload()
  }
  if (!r.ok) throw Object.assign(new Error('API error'), { status: r.status, data })
  return data
}

export const api = {
  get: (p: string) => req('GET', p),
  post: (p: string, b?: unknown) => req('POST', p, b ?? {}),
  patch: (p: string, b?: unknown) => req('PATCH', p, b ?? {}),
  put: (p: string, b?: unknown) => req('PUT', p, b ?? {}),
  del: (p: string) => req('DELETE', p),
}

export interface DeviceDto {
  id: string
  name: string
  type: string
  state: Record<string, unknown>
  actions?: Record<string, { params?: Record<string, unknown> }>
  plan_pos?: { x: number; y: number } | null
}

export interface RoomDto {
  id: number
  name: string
  plan_rect?: { x: number; y: number; w: number; h: number } | null
  devices: DeviceDto[]
}

export interface RoomsSnap { rooms: RoomDto[] }

// /auth/me — коротке описання прав (див. backend security/rbac.perm_summary)
export interface MeDto {
  id: number
  display_name: string
  role: string
  // R12: тип сесії — admin | password | key (key = вхід за ключем доступу,
  // прив'язана до профілю: селектор користувачів приховано, attach → 403)
  session_kind?: 'admin' | 'password' | 'key' | null
  permissions: {
    grants: { resource: string; actions: string[] }[]
    finance: boolean
    rules: boolean
    moods: boolean
    sim: boolean
  }
}

// Дзеркало backend rbac._row_grants/has_perm: default deny;
// '*' покриває все; room:<id> покриває девайси кімнати.
export function can(me: MeDto | undefined, resource: string, action: string,
                    roomId?: number): boolean {
  for (const g of me?.permissions.grants ?? []) {
    const resOk = g.resource === '*' || g.resource === resource ||
      (resource.startsWith('device:') && roomId != null && g.resource === `room:${roomId}`)
    const actOk = (g.actions ?? []).includes('*') || (g.actions ?? []).includes(action)
    if (resOk && actOk) return true
  }
  return false
}

// Room names from the database are English; retain compatibility with existing demo DBs.
export const ROOM_EN: Record<string, string> = {
  Hallway: 'Hallway', Kitchen: 'Kitchen', Bathroom: 'Bathroom',
  'Living Room': 'Living Room', Bedroom: 'Bedroom',
  Хол: 'Hallway', Кухня: 'Kitchen', Ванна: 'Bathroom',
  Вітальня: 'Living Room', Спальня: 'Bedroom',
}
export function roomEn(name: string): string {
  return ROOM_EN[name] ?? name
}
