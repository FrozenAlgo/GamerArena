# Gaming Arena

A full-stack booking platform for a gaming lounge, built with **FastAPI**, **PostgreSQL** (SQLAlchemy 2.x + `psycopg` 3), **Gemini**, and a modern built-in dark web UI served directly by FastAPI — no separate frontend build step required.

Customers browse the station catalog and game library, check live floor capacity, chat with an AI booking assistant, and reserve stations with a reference code and private management key. Staff manage every reservation from a dedicated admin console.

## Features

- **Live floor availability** — per-station capacity for any date/time/duration window, midnight-safe.
- **Booking cart** — quantities per station with the selected slot duration shown in the item details.
- **Reservation self-service** — public receipts show booking details without customer PII; rescheduling and cancellation require a private management key issued at booking time.
- **AI assistant** — Gemini-powered multi-turn chat in a bottom-right floating panel, with cart-ready estimates and unavailable-item notices; limited to 20 requests per IP every five minutes.
- **Admin console** — session-based login, booking stats, filters (reference, exact phone, date, upcoming, completed, cancelled), booking detail view, and cancellation with confirmation.
- **Pricing in PKR** — hourly stations multiply their rate by quantity and booking duration; session stations remain flat per session. Rates live in `app/catalog.py`.

## Project Structure

```text
app/
├── main.py                # FastAPI routes, lifespan, exception handlers
├── config.py              # Typed environment settings (DB, Gemini, admin, venue hours)
├── auth.py                # Admin sessions: HMAC-signed tokens, cookies, rate limiting
├── catalog.py             # Stations, PKR rates, capacities, game library
├── db.py                  # SQLAlchemy 2.x PostgreSQL engine, health check, session dependency
├── models.py              # ORM models: bookings & booking_items
├── schemas.py             # Pydantic v2 request/response schemas & validation
├── services/
│   ├── assistant.py       # Gemini chat client (native & OpenAI-compatible endpoints)
│   ├── bookings.py        # Pricing, midnight-safe overlap checks, booking CRUD, locking
│   └── prompt.txt         # Dynamic system prompt populated from catalog.py
├── admin/index.html       # Admin console UI (login + dashboard)
└── static/                # Customer web UI (HTML, CSS, JS)
sql/schema.sql             # Standalone PostgreSQL DDL for manual setup
docker-compose.yml         # Optional PostgreSQL 16 local container
tests/test_app.py          # Automated API, booking, overlap, auth & assistant tests
run.py                     # Single-command launcher
```

## Quick Start

### 1. Install dependencies

```powershell
python -m pip install -r requirements.txt
```

### 2. Start PostgreSQL

Option A — **Docker Compose** (easiest):

```powershell
docker compose up -d
```

Option B — **Local PostgreSQL or hosted DB (Neon / Supabase / Railway)**:
Create a database named `gaming_arena` and copy the connection string into `.env`.
Tables and the nullable management-key columns are created/migrated automatically on startup, or run [`sql/schema.sql`](sql/schema.sql) manually.

### 3. Configure `.env`

Copy `.env.example` to `.env` and fill in your credentials:

```env
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/

# Admin console (session-based login)
ADMIN_USERNAME=admin
ADMIN_PASSWORD=choose-a-strong-password
SESSION_SECRET=long-random-signing-secret
ADMIN_SESSION_TTL_MINUTES=480

# Server and venue
APP_HOST=127.0.0.1
APP_PORT=8000
APP_ENV=development
VENUE_TIMEZONE=Asia/Karachi
DISABLE_DOCS=0
```

`API_KEY`, `MODEL`, and `BASE_URL` aliases are also supported automatically. `postgres://` and `postgresql://` URLs are auto-normalized to `postgresql+psycopg://` for SQLAlchemy 2.x.

> Never commit `.env` — it is already in `.gitignore`. Admin login requires both `ADMIN_PASSWORD` and `SESSION_SECRET`; in production, `SESSION_SECRET` must be at least 32 characters. Set `DISABLE_DOCS=1` to hide `/docs`, `/redoc`, and `/openapi.json`.

### 4. Run the app

```powershell
python run.py
```

Open:
- Customer web app: `http://127.0.0.1:8000`
- Admin console: `http://127.0.0.1:8000/admin`
- Interactive API docs: `http://127.0.0.1:8000/docs`

## Admin Console & Authentication

The admin console is protected by session-based authentication:

- `POST /api/admin/login` validates `ADMIN_USERNAME` / `ADMIN_PASSWORD` and sets an **HttpOnly, SameSite=Lax** cookie (`ga_admin_session`) containing an HMAC-SHA256 signed token.
- Tokens may also be sent as `Authorization: Bearer <token>` or `X-Admin-Token: <token>` for API clients.
- Logout clears the cookie; there is no server-side session store.
- Failed logins are rate-limited in memory (5 attempts per 5-minute window per client).
- Admin API endpoints return `401` without a valid session and `503` when admin login is not safely configured.

The legacy API-key header check was removed — the Gemini key is **never** used to authorize admin access.

## API Endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/health` | — | App, PostgreSQL connection, and AI assistant status |
| `GET` | `/api/games` | — | Station catalog, PKR rates, capacities, hours, and playable titles |
| `POST` | `/api/chat` | — | Gemini assistant with cart-ready estimates (20 requests per IP per five minutes) |
| `POST` | `/api/bookings/estimate` | — | Itemized PKR price estimate for a multi-item cart |
| `POST` | `/api/bookings/availability` | — | Remaining station capacity for a date/time/duration window |
| `POST` | `/api/bookings` | — | Create a confirmed booking; returns a private management key once |
| `GET` | `/api/bookings?reference_code=...` | public, rate-limited | Find one minimal, PII-free receipt; phone-number lookup is disabled |
| `GET` | `/api/bookings/{reference_code}` | public, rate-limited | Fetch a minimal, PII-free receipt |
| `PATCH` | `/api/bookings/{reference_code}` | private management key | Reschedule or update booking notes |
| `POST` | `/api/bookings/{reference_code}/cancel` | private management key | Cancel a booking and release reserved capacity |
| `POST` | `/api/admin/login` | — | Sign in and receive a session cookie/token |
| `POST` | `/api/admin/logout` | — | Clear the admin session |
| `GET` | `/api/admin/me` | session | Current admin identity |
| `GET` | `/api/admin/stats` | session | Booking counts and confirmed revenue |
| `GET` | `/api/admin/bookings` | session | All bookings with filters (exact phone, reference, date, status) |
| `GET` | `/api/admin/bookings/{reference_code}` | session | Booking details |
| `POST` | `/api/admin/bookings/{reference_code}/cancel` | session | Cancel any confirmed booking |

## Booking Logic & Guardrails

- **Venue hours** — open 1:00 PM to 3:00 AM; start times and end times are validated so no booking can run past closing.
- **Midnight-safe overlap** — windows are compared on absolute datetimes, so a 11:30 PM–1:30 AM booking correctly blocks early-morning slots of the same operating day while different operating days stay independent.
- **Past-time rejection** — dates in the past and start times that have already passed are rejected.
- **Concurrency safety** — capacity checks run under a transaction-scoped PostgreSQL advisory lock (in-process lock for SQLite tests), preventing double-booking races.
- **Reservation privacy** — customer receipt APIs omit names, phone numbers, and notes; reference codes with 12-character random suffixes are rate-limited to 30 lookups per IP per five minutes. Customer management uses a 256-bit random key, stored only as a SHA-256 digest and expiring 30 days after the scheduled date.
- **Server-side pricing** — estimates and totals are always computed from `catalog.py`, never trusted from the client.
- **Customer booking changes** — cancel and reschedule requests require the private management key. It is returned only when a booking is created, saved on the current browser when possible, and never included in receipt links. Copy and save it; it cannot be recovered if lost.
- **Older reservations** — records created before management keys were enabled have no key and require staff assistance for changes or cancellation.
- **Venue timezone** — `VENUE_TIMEZONE` defaults to `Asia/Karachi` and controls validation and admin date categories.

## Before Deployment

- Set `APP_HOST=0.0.0.0` when the deployment platform must expose the server outside its container; `python run.py` disables auto-reload when `APP_ENV=production`.
- Set `APP_ENV=production`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`, and a persistent, randomly generated `SESSION_SECRET` of at least 32 characters to enable the admin console. Production admin session cookies are marked `Secure`.
- Supply and verify the real venue address, customer support contact, cancellation policy, current equipment capabilities, game inventory, and rates. These are not available in the repository; the site and assistant should not guess them.
- Use a managed PostgreSQL database and production-only credentials. The hard-coded Docker Compose database credentials are for local development only.

## Running Tests

The test suite uses an isolated in-memory database and covers catalog, pricing, closing-hour validation, midnight-safe overlaps, booking CRUD, management-key authorization and expiry, public receipt privacy, admin session auth, schema migration, URL normalization, and AI response parsing:

```powershell
python -m unittest discover -s tests -v
```
