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
