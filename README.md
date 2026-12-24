# Krikbuzz Live

Real-time cricket match centre with a FastAPI + WebSocket backend, React + TypeScript PWA frontend, PostgreSQL persistence, and Redis Pub/Sub for multi-instance fan-out.

A background simulator drives the `demo` match automatically (one delivery every 2.5 seconds, looping across two innings) so the app works out of the box without external feeds.

## Prerequisites

- **Python 3.12+**
- **Node.js 20.19+ / 22+**
- **Docker & Docker Compose** (optional — only needed if running PostgreSQL and Redis locally via containers)

---

## Running Locally

### Option 1: Zero-dependency mode (in-memory store)

Good for quick local testing without starting Postgres or Redis.

**1. Backend**
```powershell
cd server
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
$env:USE_IN_MEMORY_DB="true"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
*(On macOS/Linux: `source .venv/bin/activate` and `USE_IN_MEMORY_DB=true uvicorn ...`)*

**2. Frontend**
```powershell
cd client
npm install
npm run dev
```

Open `http://localhost:5173`. API docs are at `http://localhost:8000/docs`.

---

### Option 2: Full stack (PostgreSQL + Redis)

**1. Start Postgres and Redis**
```powershell
docker compose up -d postgres redis
```
Postgres initializes `server/app/db/schema.sql` automatically on first boot.

**2. Configure environment**
```powershell
copy server\.env.example server\.env
```
Edit `server/.env` if you want to change default credentials or add an LLM API key (`GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`). If no LLM key is set, commentary, moderation, and match Q&A fall back to deterministic rule-based handlers so all endpoints still work.

**3. Start Backend & Frontend**
```powershell
cd server
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
```powershell
cd client
npm install
npm run dev
```

---

## Default Accounts

- **Admin (seeded on startup):** `admin@krikbuzz.live` / `admin12345`  
  Used for `POST /api/matches/:id/simulate` and the scoreboard's admin controls (`+1 Ball`, `Resume`, `Pause`, `Reset`). Change `ADMIN_EMAIL` and `ADMIN_PASSWORD` in production.
- **Fan:** Register any account via `POST /api/auth/signup` or the **Sign in → Create an account** modal in the UI.

---

## Environment Variables (`server/.env`)

| Variable | Default | Notes |
| --- | --- | --- |
| `USE_IN_MEMORY_DB` | `false` | Set `true` to run without Postgres/Redis |
| `DATABASE_URL` | `postgresql://krikbuzz:...@localhost:5432/krikbuzz` | Postgres connection string |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection string |
| `REDIS_PUBSUB_ENABLED` | `true` | Fan out WebSocket events across multiple API instances |
| `JWT_SECRET` | `development-only-...` | **Must** be replaced with a strong random secret in production |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | Set to your deployed frontend origin(s) |
| `SIMULATOR_ENABLED` | `true` | Auto-runs the `demo` match loop |
| `SIMULATOR_INTERVAL_SECONDS` | `2.5` | Delay between simulated balls |
| `DEMO_MAX_OVERS` | `5` | Overs per innings for the `demo` match |
| `LLM_PROVIDER` | `auto` | `auto`, `gemini`, `groq`, `openrouter`, or `none` |
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` | unset | Optional; enables live LLM commentary, moderation, and Q&A |

For the frontend, set `VITE_API_BASE_URL` in `client/.env.local` if the API is not at `http://localhost:8000`.

---

## Production / Standalone Deployment

1. **Backend:** Build and run `server/Dockerfile` with managed Postgres + Redis, a real `JWT_SECRET`, and explicit `CORS_ORIGINS`. If you run multiple API replicas, set `SIMULATOR_ENABLED=true` on **only one** replica (or run a dedicated simulator worker) while keeping `REDIS_PUBSUB_ENABLED=true` on all replicas.
2. **Frontend:** Run `npm run build` in `client/` and serve `client/dist/` from any static host (Vercel, Netlify, Nginx, etc.), routing `/api/*` and `/ws` to the backend.

---

## API & WebSocket Contract

- `GET /api/health` → `{"status": "ok"}`
- `POST /api/auth/signup` `{email, password, name}` → `{"token", "user"}`
- `POST /api/auth/login` `{email, password}` → `{"token", "user"}`
- `GET /api/matches` → `{"matches": [...]}`
- `GET /api/matches/:id/balls?since=<seq>` → `{"balls": [...]}` (balls with `seq > since`)
- `WS /ws?matchId=<id>&since=<seq>` → replays missed balls in order, then streams live `{"type": "ball", "seq": ...}` events
- `POST /api/matches/:id/predictions` `{innings, over, bucket}` (`0-5`, `6-10`, `11+`; Bearer auth)
- `GET /api/matches/:id/leaderboard`
- `POST /api/matches/:id/chat` `{text}` (Bearer auth; 5 msgs / 10s limit; HTTP `422` on abuse)
- `POST /api/matches/:id/ask` `{question}` → `{"answer": "..."}`
- `POST /api/matches/:id/simulate` (Admin Bearer auth only)

---

## Checks & Tests

**Backend (`server/`):**
```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m mypy app
.venv\Scripts\python.exe -m pytest -v
```

**Frontend (`client/`):**
```powershell
npm run lint
npm run typecheck
npm test -- --run
npm run build
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for reconnect replay ordering, AI grounding guardrails, and 100k-fan scaling notes.
