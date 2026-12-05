#!/usr/bin/env bash
# demo_reset.sh — «демо за 1 команду» (issue #25).
#
# Зупиняє бекенд → видаляє демо-БД → стартує свіжу (seed: 5 кімнат / 38
# девайсів / 5 seed-правил) → проганяє 3 доби історії (оптимізатор створює
# свої плани «по-чесному») → промотує віртуальний час до вечірнього демо-
# стану (~17:30) → проганяє смоук за ранбуком AGENTS.md.
#
# Використання:
#   ./scripts/demo_reset.sh            # повний reset + підготовка демо
#   DEMO_HOUR=17 DEMO_MIN=30 ./scripts/demo_reset.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${SMARTHOME_PORT:-8000}"
API="http://localhost:${PORT}"
DB="$ROOT/backend/smarthome.db"
LOG="${SMARTHOME_LOG:-/tmp/smarthome-uvicorn.log}"
PIDFILE="${SMARTHOME_PID:-/tmp/smarthome-uvicorn.pid}"
DEMO_HOUR="${DEMO_HOUR:-17}"
DEMO_MIN="${DEMO_MIN:-30}"
HISTORY_DAYS="${HISTORY_DAYS:-3}"
UVICORN="$ROOT/backend/.venv/bin/uvicorn"

step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
ok()   { printf '\033[32m  OK\033[0m %s\n' "$1"; }
warn() { printf '\033[33m  WARN\033[0m %s\n' "$1"; }
fail() { printf '\n\033[31mFAIL: %s\033[0m\n' "$1" >&2; printf 'Лог бекенду: %s (останні рядки):\n' "$LOG" >&2; tail -20 "$LOG" 2>/dev/null >&2 || true; exit 1; }

json() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1" 2>/dev/null; }

# ---------- 1. зупинити бекенд ----------
step "Зупиняю бекенд на порту ${PORT}"
PIDS="$(lsof -ti "tcp:${PORT}" 2>/dev/null || true)"
if [ -n "$PIDS" ]; then
  # graceful stop -> симулятор встигає зробити checkpoint часу
  kill $PIDS 2>/dev/null || true
  for _ in $(seq 1 20); do
    lsof -ti "tcp:${PORT}" >/dev/null 2>&1 || break
    sleep 0.5
  done
  PIDS="$(lsof -ti "tcp:${PORT}" 2>/dev/null || true)"
  [ -n "$PIDS" ] && kill -9 $PIDS 2>/dev/null || true
  ok "бекенд зупинено"
else
  ok "бекенд не був запущений"
fi
lsof -ti "tcp:${PORT}" >/dev/null 2>&1 && fail "порт ${PORT} досі зайнятий — звільніть його вручну"

# ---------- 2. чиста БД ----------
step "Видаляю демо-БД"
rm -f "$DB"
ok "smarthome.db видалено"

# ---------- 3. старт свіжого бекенду ----------
step "Стартую бекенд (лог: ${LOG})"
if [ ! -x "$UVICORN" ]; then
  # worktree: .venv лежить у головній копії репо
  for cand in "$(dirname "$ROOT")/backend/.venv/bin/uvicorn" "$(command -v uvicorn || true)"; do
    [ -n "$cand" ] && [ -x "$cand" ] && UVICORN="$cand" && break
  done
  [ -x "$UVICORN" ] || fail "не знайшов uvicorn (очікував ${ROOT}/backend/.venv/bin/uvicorn)"
fi
(cd "$ROOT/backend" && nohup "$UVICORN" app.main:app --port "$PORT" >"$LOG" 2>&1 & echo $! >"$PIDFILE")
ok "PID $(cat "$PIDFILE")"

step "Чекаю на seed нового бекенду (5 кімнат + calendar-правило)"
# `rule_calendar_evening` є тільки у свіжому seed — якщо на порту відповідає
# чийось старий процес (а наш упав, напр., через зайнятий порт), ловимо це тут.
ROOMS=""; CAL=""
for _ in $(seq 1 60); do
  ROOMS="$(curl -s "$API/api/rooms" | json 'len(d["rooms"])' || true)"
  CAL="$(curl -s "$API/api/rules" | json 'sum(1 for r in d if r["id"]=="rule_calendar_evening")' || true)"
  [ "$ROOMS" = "5" ] && [ "$CAL" = "1" ] && break
  kill -0 "$(cat "$PIDFILE")" 2>/dev/null || fail "бекенд впав на старті (див. лог ${LOG})"
  sleep 1
done
[ "$ROOMS" = "5" ] && [ "$CAL" = "1" ] || fail "бекенд не підняв свіжий seed за 60 с (кімнат: ${ROOMS:-?}, calendar-правило: ${CAL:-?})"
ok "5 кімнат на місці, свіжий seed підтверджено"

# ---------- 4. прогін історії + час демо-стану ----------
step "Генерую ${HISTORY_DAYS} доби історії (generate_history)"
START_NOW="$(curl -s "$API/api/sim/time" | json 'd["now"]')"
curl -s -X POST "$API/api/sim/generate_history" \
  -H 'Content-Type: application/json' -d "{\"days\": ${HISTORY_DAYS}}" >/dev/null

TARGET="$(python3 -c "from datetime import datetime, timedelta; print((datetime.strptime('$START_NOW','%Y-%m-%d %H:%M:%S')+timedelta(days=$HISTORY_DAYS)).strftime('%Y-%m-%d %H:%M:%S'))")"
WAITED=""
for _ in $(seq 1 90); do
  NOW="$(curl -s "$API/api/sim/time" | json 'd["now"]')"
  if [ "$(python3 -c "from datetime import datetime; print(int(datetime.strptime('$NOW','%Y-%m-%d %H:%M:%S')>=datetime.strptime('$TARGET','%Y-%m-%d %H:%M:%S')))")" = "1" ]; then WAITED=1; break; fi
  kill -0 "$(cat "$PIDFILE")" 2>/dev/null || fail "бекенд впав під час generate_history (див. ${LOG})"
  sleep 1
done
[ -n "$WAITED" ] || fail "generate_history не завершився за 90 с (ціль ${TARGET})"
ok "історія готова, віртуальний час: ${NOW}"

step "Промотую час до демо-стану ${DEMO_HOUR}:$(printf '%02d' "$DEMO_MIN")"
MINUTES="$(python3 -c "
from datetime import datetime
now = datetime.strptime('$NOW','%Y-%m-%d %H:%M:%S')
t = now.replace(hour=$DEMO_HOUR, minute=$DEMO_MIN)
print(max(0, int((t-now).total_seconds()//60)))")"
if [ "$MINUTES" -gt 0 ]; then
  curl -s -X POST "$API/api/sim/skip" -H 'Content-Type: application/json' \
    -d "{\"minutes\": ${MINUTES}}" >/dev/null
  DEMO_TS="$(python3 -c "
from datetime import datetime
print((datetime.strptime('$NOW','%Y-%m-%d %H:%M:%S').replace(hour=$DEMO_HOUR, minute=$DEMO_MIN)).strftime('%Y-%m-%d %H:%M:%S'))")"
  for _ in $(seq 1 60); do
    NOW="$(curl -s "$API/api/sim/time" | json 'd["now"]')"
    [ "$(python3 -c "from datetime import datetime; print(int(datetime.strptime('$NOW','%Y-%m-%d %H:%M:%S')>=datetime.strptime('$DEMO_TS','%Y-%m-%d %H:%M:%S')))")" = "1" ] && break
    sleep 1
  done
fi
ok "демо-час: ${NOW}"

step "Проганяю AI-день (optimizer-плани на завтра + дайджест/звича)"
curl -s -X POST "$API/api/habits/run-daily" >/dev/null
ok "run-daily виконано"

step "Прибираю відпрацьовані optimizer-правила (validity в минулому)"
SIM_TODAY="$(python3 -c "from datetime import datetime; print(datetime.strptime('$NOW','%Y-%m-%d %H:%M:%S').date().isoformat())")"
STALE_IDS="$(curl -s "$API/api/rules" | python3 -c "
import sys, json
today = '$SIM_TODAY'
for r in json.load(sys.stdin):
    v = (r.get('validity') or {}).get('date') or ''
    if r['origin'] == 'optimizer' and v and v < today:
        print(r['id'])")"
REMOVED=0
for rid in $STALE_IDS; do
  curl -s -X DELETE -H 'X-User-Id: 1' "$API/api/rules/${rid}" >/dev/null && REMOVED=$((REMOVED+1))
done
ok "видалено ${REMOVED} відпрацьованих optimizer-правил (актуальні лишаються — це живий демо-план)"

# ---------- 5. смоук за ранбуком AGENTS.md ----------
step "Смоук: девайси"
DEV_COUNT="$(curl -s "$API/api/rooms" | json 'sum(len(r["devices"]) for r in d["rooms"])')"
[ "$DEV_COUNT" -ge 26 ] 2>/dev/null || fail "очікував ≥26 девайсів, отримав ${DEV_COUNT:-0}"
ok "${DEV_COUNT} девайсів"

step "Смоук: правила (seed 3–5 + optimizer-плани)"
RULES_JSON="$(curl -s "$API/api/rules")"
SEED_COUNT="$(printf '%s' "$RULES_JSON" | json 'sum(1 for r in d if r["origin"] in ("user","calendar","habit","mode"))')"
OPT_COUNT="$(printf '%s' "$RULES_JSON" | json 'sum(1 for r in d if r["origin"]=="optimizer")')"
if [ "$SEED_COUNT" -lt 3 ] || [ "$SEED_COUNT" -gt 5 ]; then
  fail "очікував 3–5 seed-правил, отримав ${SEED_COUNT:-0}"
fi
ok "seed-правил: ${SEED_COUNT}, optimizer-планів: ${OPT_COUNT:-0}"
printf '%s' "$RULES_JSON" | python3 -c "
import sys, json
for r in sorted(json.load(sys.stdin), key=lambda x: -x['priority']):
    tag = {'mandatory':'обовʼязкове','dynamic':'динамічне'}.get(r['type'], r['type'])
    print(f\"    [{r['origin']:9}] ({tag:10}) {r['name']}\")"

step "Смоук: віртуальний час рухається"
curl -s -X POST "$API/api/sim/skip" -H 'Content-Type: application/json' -d '{"minutes": 1}' >/dev/null
sleep 2
NOW2="$(curl -s "$API/api/sim/time" | json 'd["now"]')"
[ "$NOW2" != "$NOW" ] || fail "час не рухається (${NOW})"
ok "час: ${NOW} → ${NOW2}"

step "Смоук: чат (Олег, tool_log)"
TOOL_LOG="$(curl -s -X POST "$API/api/chat/message" -H 'Content-Type: application/json' \
  -H 'X-User-Id: 1' -d '{"text":"Turn on the living room light"}' | json 'len(d["tool_log"])' || echo 0)"
if [ "${TOOL_LOG:-0}" -gt 0 ]; then
  ok "chat відповів із tool_log (${TOOL_LOG} виклик(ів))"
else
  warn "tool_log порожній — OpenCode AI-сервіс недоступний (демо-дім працює на детермінованих правилах)"
fi

step "Смоук: RBAC (Аліса → /api/savings очікуємо 403)"
CODE="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-User-Id: 2' "$API/api/savings")"
[ "$CODE" = "403" ] || fail "очікував 403 для Аліси на /api/savings, отримав ${CODE}"
ok "403 — фінанси для Аліси закриті"

# ---------- 6. звіт ----------
step "Демо готово"
printf '  Віртуальний час : %s\n' "$NOW2"
printf '  Кімнат/девайсів : 5 / %s\n' "$DEV_COUNT"
printf '  Seed-правил     : %s (optimizer-планів: %s)\n' "$SEED_COUNT" "$OPT_COUNT"
printf '  Лог бекенду     : %s\n' "$LOG"
printf '  Зупинити бекенд : kill $(cat %s)\n' "$PIDFILE"
printf '  Далі по демо    : см. README «Демо-флоу»\n'
