// Placeholder tabs for routes not yet implemented.
export default function Stub({ tab, owner }: { tab: string; owner: string }) {
  const hints: Record<string, string> = {
    chat: 'POST /api/chat/message → reply + tool_log; history: GET /api/chat/history',
    habits: 'GET /api/habits/proposals; accept: POST /api/habits/proposals/{id}/accept {as_type}',
    rules: 'GET /api/rules; POST /api/rules (validation + RBAC); PATCH /api/rules/{id}',
    reports: 'GET /api/reports/weekly, /api/savings (requires module:finance)',
    access: 'PATCH /api/auth/permissions (Owner only); GET /api/auth/me',
  }
  return (
    <div className="card">
      <b>“{tab}”</b> — maintained by <b>{owner}</b>.
      <div className="dim" style={{ marginTop: 8 }}>Core API: {hints[tab] ?? '—'}</div>
      <div className="dim" style={{ marginTop: 4 }}>
        Feature specs: docs/FEATURES.md; task log: TASKS.md
      </div>
    </div>
  )
}
