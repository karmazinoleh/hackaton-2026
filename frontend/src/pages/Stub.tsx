// Заглушка закладок: реальні сторінки — задачі з TASKS.md / docs/FEATURES.md
export default function Stub({ tab, owner }: { tab: string; owner: string }) {
  const hints: Record<string, string> = {
    chat: 'POST /api/chat/message → відповідь + tool_log; історія: GET /api/chat/history',
    habits: 'GET /api/habits/proposals; прийняти: POST /api/habits/proposals/{id}/accept {as_type}',
    rules: 'GET /api/rules; POST /api/rules (валідація+RBAC); PATCH /api/rules/{id}',
    reports: 'GET /api/reports/weekly, /api/savings (потрібен module:finance)',
    access: 'PATCH /api/auth/permissions (лише Owner); GET /api/auth/me',
  }
  return (
    <div className="card">
      <b>«{tab}»</b> — за закладкою відповідає <b>{owner}</b>.
      <div className="dim" style={{ marginTop: 8 }}>API фундаменту: {hints[tab] ?? '—'}</div>
      <div className="dim" style={{ marginTop: 4 }}>
        Специфікація: docs/FEATURES.md; журнал задач: TASKS.md
      </div>
    </div>
  )
}
