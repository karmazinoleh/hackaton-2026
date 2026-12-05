# Ambient Smart Home — Hackathon 2026

An intelligent home system with an **ambient, "invisible" AI**: the user can chat
with the house, but the real value is that the AI works proactively in the
background (behavior analysis, dynamic rules, habit discovery, resource saving)
while **routine rule execution stays deterministic** — rules live in the database
and run with **zero LLM tokens**.

**Architecture in one line:** deterministic core (`VirtualClock → Simulator →
RulesEngine → Devices → Meters`) + LLM only at 4 edges (context arbiter, daily
digest & habit miner, chat / Mode Builder, calendar proposals). The LLM gateway
is the **local OpenCode API**.

| Team docs | Purpose |
|---|---|
| [`TASKS.md`](TASKS.md) | Task log: done foundation (Phase 0) + feature backlog split between Oleh & Alisa *(Ukrainian)* |
| [`docs/SPEC.md`](docs/SPEC.md) | Architecture, full DB schema (ERD, 19 tables), JSON contracts for rules & device manifests, API map, AI-harness internals *(Ukrainian)* |
| [`docs/FEATURES.md`](docs/FEATURES.md) | Per-feature specs with acceptance criteria for every backlog task *(Ukrainian)* |

---

## 0. Prerequisites

| Requirement | Check |
|---|---|
| Python 3.12+ | `python3 --version` |
| Node.js 20+ | `node --version` |
| **OpenCode CLI** installed and signed in (it is the LLM gateway for the app) | `opencode service status` |

> Only have Docker? Jump straight to [§3 Self-host in 5 minutes](#3-self-host-in-5-minutes-docker)
> — no Python, no Node, no LLM credentials required.

Verify the LLM gateway works end-to-end (the same call the backend makes):

```sh
# 1) Local OpenCode service is running:
opencode service status            # -> http://127.0.0.1:<port>

# 2) Pick a model you have access to (free models may hit rate limits):
opencode api get /api/model | head -c 800

# 3) PONG test:
opencode api post /api/experimental/generate/text \
  --data '{"prompt":"Reply with exactly this word: PONG","model":{"id":"glm-5.3-flash","providerID":"opencode-go"}}'
# expected -> {"data":{"text":"PONG"}}
```

> If you get `403 Free usage limit reached` — choose a paid/available model from
> `/api/model` and set it in `backend/.env` (see below). The backend transports
> LLM calls through the `opencode` CLI by default, so **no API tokens or keys
> need to be copied anywhere**.

---

## 1. Installation

```sh
git clone <repo-url> && cd hackaton-2026

# --- backend ---
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # optionally change OPENCODE_LLM_MODEL_ID / PROVIDER

# --- frontend ---
cd ../frontend
npm install
```

`backend/.env` (all optional, see `.env.example`):

```ini
OPENCODE_LLM_MODEL_ID=glm-5.3-flash      # model id from `opencode api get /api/model`
OPENCODE_LLM_PROVIDER_ID=opencode-go # provider id
SMARTHOME_DB=smarthome.db            # SQLite file (delete to reset the demo home)
SIM_DEFAULT_SPEED=60                 # virtual seconds per real second (60 = 1 min/sec)
```

---

## 2. Running the full system

```sh
# terminal 1 — backend (auto-seeds the demo home on first boot):
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

# terminal 2 — frontend:
cd frontend && npm run dev           # http://localhost:5173 (proxies /api and /ws to :8000)
```

**First boot automatically seeds a demo home:** 3 users with different access
rights (Oleg = owner, Alisa = member, Mark = guest), 5 rooms, 26 devices,
day/night electricity tariffs, 5 rules — each demonstrating one feature (boiler
safety at 85°C, window→heater off, weekday daytime savings with the AI
arbiter, evening lights with a pre-check question, and a calendar-override for
the evening event) — and mock calendar events.

Sanity check:

```sh
curl localhost:8000/api/health        # {"ok":true}
curl localhost:8000/api/sim/time     # virtual clock + LLM call/token counters
curl localhost:8000/api/rooms         # rooms with live device states
```

**Useful runtime commands**

| What | How |
|---|---|
| OpenAPI docs | http://localhost:8000/docs |
| Reset demo data | `./scripts/demo_reset.sh` — demo in one command (see below); or manually: stop backend → `rm backend/smarthome.db` → start again |
| Change user (RBAC demo) | header `X-User-Id: 1/2/3`, or the selector in the web UI header |
| Speed up / rewind virtual time | `POST /api/sim/speed {"speed":300}` · `POST /api/sim/skip {"minutes":360}` |
| Generate a week of behavioral history | `POST /api/sim/generate_history {"days":7}` (fast-forward + runs the AI jobs of the last day; 7 days guarantee ≥3 weekday mornings for habit mining — 3 days are not enough if you start on a Friday evening) |
| Trigger the AI arbiter demo | `POST /api/sim/scenario/stay_home {}` — the occupant stays home, the next weekday-10:00 dynamic rule hits a context mismatch, and the arbiter sends a one-click question to the UI |

The virtual clock is persisted in `sim_state` and restored on restart, so
restarting the backend never rewinds simulated time.

### Demo in one command

Run this **before showing the project** (also after any live experiments that
polluted the database):

```sh
./scripts/demo_reset.sh
```

It stops the backend, deletes the demo database, starts a fresh one (seed:
5 rooms / 26 devices / 5 seed rules), fast-forwards 3 days of history so the
optimizer plans appear honestly (its own rules + `savings_log` entries), moves
the virtual clock to a demo-friendly evening time (~17:30, so the 19:00 lights
rule and its pre-check are easy to show), and runs the runbook smoke checks.
Takes ≤ 2 minutes; configurable via env (`DEMO_HOUR`, `DEMO_MIN`,
`HISTORY_DAYS`, `SMARTHOME_PORT`).

**Suggested demo flow** (backend on :8000, frontend on :5173):

1. **Time Machine** — `POST /api/sim/generate_history` is what the script
   already did; show `/api/sim/time` and the optimizer plans it created
   (rule `origin=optimizer` + savings banner).
2. **Rules** — the rules list shows one human-named rule per feature:
   mandatory safety (boiler 85°C), mandatory energy saving (open window),
   dynamic with the AI arbiter (weekday 10:00), dynamic with pre-check
   (19:00 lights), calendar-override (evening out).
3. **Calendar** — the mock events ("Drinks with friends downtown", "Online
   work meeting") and the override rule tied to their date.
4. **Chat** — as Oleg: "Turn on the living room light" → tool call chain
   visible in `tool_log`.
5. **RBAC** — switch user to Alisa: finances and the front door are denied
   (403); Mark sees only the bedroom.
6. **Arbiter demo** — `POST /api/sim/scenario/stay_home {}`, then let the
   clock pass 10:00 on a weekday: the dynamic rule hits a context mismatch
   and the arbiter asks a one-click question in the chat.

---

## 3. Self-host in 5 minutes (Docker)

The fastest way to see the whole system on a clean machine — **no Python, no
Node, no LLM credentials needed**: deterministic core, simulator, rules,
optimizer and the full UI all work out of the box; AI modules honestly degrade
until you wire an LLM gateway.

```sh
git clone <repo-url> && cd hackaton-2026
docker compose up          # builds backend + frontend, seeds the demo home
```

Wait for the build to finish (first time: a few minutes), then open:

| What | Where |
|---|---|
| UI (nginx serves the built frontend, proxies `/api` + `/ws`) | http://localhost:5173 |
| Backend API | http://localhost:8000/api/health |
| OpenAPI docs | http://localhost:8000/docs |

Verify the demo home was seeded (also through the UI proxy):

```sh
curl localhost:8000/api/rooms     # -> 5 rooms with live device states
curl localhost:5173/api/rooms     # same via the frontend proxy
```

**LLM gateway (optional).** The stack starts and fully works without any
`OPENCODE_*` variables — chat replies «AI module is temporarily offline», the
arbiter falls back to deterministic decisions, digests/habits use template text.
To enable AI features, point the backend to an OpenCode gateway reachable from
the container (a root `.env` file next to `docker-compose.yml` is picked up
automatically):

```ini
OPENCODE_BASE_URL=http://192.168.x.x:port      # your OpenCode service URL (NOT localhost)
OPENCODE_API_TOKEN=your-token                  # direct HTTP transport
OPENCODE_LLM_MODEL_ID=glm-5.3-flash
OPENCODE_LLM_PROVIDER_ID=opencode-go
```

> Docker-specific notes: `localhost` inside a container is the container itself —
> use the host's LAN IP or `host.docker.internal`; the CLI transport (`opencode`
> binary) is not available in the image, so `OPENCODE_BASE_URL` +
> `OPENCODE_API_TOKEN` is the way to go.

**Useful commands**

| What | How |
|---|---|
| Rebuild after code changes | `docker compose up --build` |
| Logs | `docker compose logs -f backend` |
| Fresh demo DB (parity with `rm backend/smarthome.db`) | `docker compose down -v` → `docker compose up` |
| Stop everything | `docker compose down` |

---

## 4. Benchmarks

A black-box smoke suite that proves the core architecture guarantees in ~1
minute. Run it against a **fresh database** (the suite advances the clock to
the next weekday 10:02 and boosts the boiler):

```sh
# in another shell, with the backend stopped:
rm backend/smarthome.db

# start the backend fresh:
cd backend && .venv/bin/uvicorn app.main:app --port 8000 &

# fast run (no LLM tokens spent):
.venv/bin/python scripts/benchmark.py

# full run including the live LLM harness check (1 OpenCode API call):
.venv/bin/python scripts/benchmark.py --llm
```

What each check proves:

| Check | Guarantee |
|---|---|
| B1 health + clock | Service is up; virtual time and LLM stats are exposed |
| B2 snapshot | Seeded home is intact (5 rooms, 20+ devices with manifests) |
| B3 RBAC | Member blocked from finance (403); guest blocked from shared devices; member controls own room |
| B4 device round-trip | API action → engine → persisted state |
| B5 rule validator | Valid rule accepted; **hallucinated device/action rejected with human-readable errors** |
| B6 deterministic core | The dynamic rule fires exactly at 10:00 while the **LLM call counter stays at 0** |
| B7 boiler physics | Thermal model matches theory (clock paused for exact timing: 2000 W over 80 L ≈ +0.36 °C/min) |
| B8 (with `--llm`) | Full AI harness chain: chat → OpenCode API → tool call → device physically turns on, LLM counter increments |

Expected output (fast run):

```
[PASS] B1 health endpoint
[PASS] B1 virtual clock + LLM stats exposed — now=2026-12-05 10:02:00 speed=60.0 llm_transport=cli
[PASS] B2 home snapshot (rooms/devices) — 5 rooms / 22 devices
[PASS] B3 RBAC: member blocked from finance (403)
[PASS] B3 RBAC: guest blocked from living-room plug (403)
[PASS] B3 RBAC: member controls own room (200)
[PASS] B4 device action round-trip (on -> off)
[PASS] B5 validator accepts valid rule, rejects hallucinated device
[PASS] B6 dynamic rule fired at 10:00 with ZERO LLM calls — fired=True llm_calls_delta=0
[PASS] B7 boiler physics (boost 2000 W ≈ +0.36 °C/min) — dT=+6.85 °C over exactly 20 virtual minutes (expected ≈ 7.2)

=== 10/10 checks passed ===
```

The exit code equals the number of failed checks, so the suite can be used as a
regression gate after any core change (see `AGENTS.md`).

---

## 5. Frontend

The repository ships a working **shell** (`frontend/`, Vite + React 18 +
TypeScript + TanStack Query) so feature work can start in parallel:

- **Header**: demo-user switcher (Oleg / Alisa / Mark) — one click flips the
  whole UI and API context between permission profiles; live virtual clock;
  LLM call counter badge.
- **Dashboard** (live over WebSocket): room grid with device states,
  one-click actions, the arbiter's one-click prompts, the savings banner
  (" Boiler turned on at 03:20 in the optimal window — saved 2.40 PLN").
- **Time Machine**: speed presets (1x / 60x / 300x), +1h / +6h skips,
  **"Generate 3 days of history"** — the demo accelerator.
- **Tabs Chat / Habits / Rules / Reports / Access** are wired to the backend
  API but rendered as stubs pointing to the owning task in `TASKS.md`
  (pages themselves are backlog items — see `docs/FEATURES.md` A1/A5, E1/E3).

```sh
cd frontend
npm run dev      # dev server with /api + /ws proxy to the backend
npm run build    # type-check + production build (used as CI gate)
```

WebSocket events pushed to the UI: `snapshot`, `tick`, `device_state`,
`rule_fired`, `arbitration`, `quick_prompt`, `savings`, `habits_ready`,
`calendar_proposals`, `history_ready`.

---

## 6. Project layout

```
hackaton-2026/
├── backend/                  FastAPI deterministic core + AI harness
│   ├── app/
│   │   ├── clock.py            virtual clock (fixed 1-min step, speed/skip, persisted)
│   │   ├── devices/            device plugins: BaseDevice + Registry + manifests (13 types)
│   │   ├── simulator/          physics, occupants' schedules, tariffs, meters
│   │   ├── rules/              two-tier engine (mandatory/dynamic) + validator + ContextGuard
│   │   ├── ai/                 llm.py (OpenCode API gateway), chat tool-calling, digest, miner
│   │   ├── optimizer/          boiler thermal model + tariff-window planner
│   │   ├── security/           RBAC (3 enforcement layers)
│   │   ├── api/                routers: auth/devices/rules/chat/insights/sim
│   │   └── seed.py             demo home seeding
│   ├── scripts/benchmark.py  smoke benchmark suite (this document, §4)
│   └── demo/mock_calendar.ics  calendar mock (.ics — Google/Apple compatible)
├── frontend/                 React shell (pages are backlog tasks)
├── docs/SPEC.md              architecture, DB schema, JSON contracts
├── docs/FEATURES.md          per-feature specs + acceptance criteria
├── TASKS.md                  task log (Oleh / Alisa split)
└── AGENTS.md                 conventions for AI-assisted development (OpenCode)
```

---

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `403 Free usage limit reached` on LLM calls | Pick a paid/available model: `opencode api get /api/model`, then set `OPENCODE_LLM_MODEL_ID` / `OPENCODE_LLM_PROVIDER_ID` in `backend/.env` and restart the backend |
| `LLM недоступний` in chat replies | The backend enters a 5-minute cooldown after a failed LLM call; everything else (rules, simulator, optimizer) keeps working — this degradation is by design |
| `401 Unauthorized` when calling the OpenCode HTTP API directly | Use the default CLI transport (do not set `OPENCODE_API_TOKEN`); the `opencode` CLI handles discovery + auth |
| `Connection refused` on :8000 | Backend is not running, or PORT differs — check `uvicorn` output |
| Frontend shows no live updates | Run the frontend via `npm run dev` (Vite proxies `/ws`); don't open the built files directly |
| Virtual time "jumped forward" after restart | Expected: the clock is persisted in `sim_state`. For a truly fresh demo remove `backend/smarthome.db` |
| SQLite `database is locked` | A second backend process is running: `pkill -f "uvicorn app.main"` and start one instance |
