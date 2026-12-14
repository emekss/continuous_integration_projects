# Apartment Booking

A small CLI for managing apartment bookings, backed by SQLite. Built to
demonstrate a three-layer architecture and a CI pipeline with lint, tests,
and coverage.

## Setup

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Python 3.11+ required. No other runtime dependencies — only the standard
library (`argparse`, `sqlite3`).

## Usage

```sh
python booking.py apartment list
python booking.py apartment add --name "Sunny Studio" --address "1 Main St"
python booking.py apartment update 1 --name "New Name"
python booking.py apartment remove 1
python booking.py apartment search --from 2026-05-01 --to 2026-05-10

python booking.py booking list
python booking.py booking create 1 --from 2026-05-01 --to 2026-05-10
python booking.py booking change 1 --to 2026-05-12
python booking.py booking cancel 1
```

Dates are ISO `YYYY-MM-DD`. On success commands print to stdout and exit 0;
on errors a message goes to stderr and the exit code is 1.

The database is `booking.db` in the current directory. Set `BOOKING_DB` to
use a different file (or `:memory:`):

```sh
BOOKING_DB=/tmp/test.db python booking.py apartment list
```

## Web app

The backend is a small stdlib `http.server` JSON API (`python -m app.web`,
port 8000 by default, override with `PORT`). The frontend is a React app in
`frontend/` built with Vite.

API endpoints: `GET/POST /api/apartments`, `DELETE /api/apartments/{id}`,
`GET/POST /api/bookings`, `DELETE /api/bookings/{id}`,
`GET /api/search?date_from&date_to`, `GET /api/health`.

### Authentication

Email + password auth is built in — no dependencies. Passwords are hashed
with PBKDF2 (`hashlib.pbkdf2_hmac`, per-user salt), sessions are opaque
tokens stored in SQLite and sent as an HttpOnly `booking_session` cookie.

- `POST /api/auth/register` `{email, password}` — creates the account and
  signs you in
- `POST /api/auth/login` `{email, password}` — sets the session cookie
- `POST /api/auth/logout` — clears the session
- `GET /api/me` — current user, 401 when signed out

All other `/api` endpoints return 401 without a session; the React app
redirects to `/login` when unauthenticated.

### Frontend development

```sh
cd frontend
npm install
npm run dev
```

Vite serves the UI on http://localhost:5173 and proxies `/api` to the backend
on port 8080 — start both for development (e.g.
`PORT=8080 python -m app.web`, or the Docker container mapped with
`-p 8080:8000`). Override the proxy target with `BOOKING_API_URL`:

```sh
BOOKING_API_URL=http://localhost:8000 npm run dev
```

For a production-style local run, build the frontend and let the Python
server serve it on port 8000:

```sh
cd frontend && npm run build && cd ..
python -m app.web
```

## Docker

### Full stack with nginx gateway (recommended)

```sh
docker volume create booking-data   # first run only
docker compose up --build
```

Then open http://localhost:8080. The stack is microservice-based:

```
browser ──► nginx :80 (serves React build)
              ├── /api/auth/*, /api/me → auth-service :8000
              ├── /api/*               → booking-service :8000 ──► RabbitMQ
              └──                        (consumer worker)         ▲
                     both services share booking-data (/data/booking.db)
```

The **auth-service** handles register/login/logout/me; the
**booking-service** handles apartments, bookings and search — the frontend
only ever talks to the nginx gateway. SQLite persists in the external
`booking-data` volume — `docker compose down` never deletes it.

Data replication via the message queue: auth-service owns the `users`
table and publishes `user_registered` events on registration. The consumer
worker maintains a `user_projection` table — the booking service's local
copy of user data — and backfills it from `users` on startup. The booking
service resolves sessions and apartment owner emails by joining its own
projection, never reading the auth-owned table directly. Each new
apartment records its creator in `apartment.owner_id`, and `GET
/api/apartments` returns an `owner` field with the owner's email.

The RabbitMQ management console is at http://localhost:15672
(`guest`/`guest`).

### Notifications

When a signed-in user adds or deletes an apartment, the backend publishes a
`booking_events` message to RabbitMQ. The consumer service receives it and
"notifies the user" by logging:

```sh
docker compose logs -f consumer
# Notification to you@example.com: apartment_added — Sunny Studio
```

Set `RABBITMQ_HOST`/`RABBITMQ_QUEUE` to point elsewhere; without a broker the
API still works — notifications are best-effort.

### Single container

The backend image can also run standalone — it bundles the built frontend
and serves UI + API on `PORT`:

```sh
docker build -t apartment-booking .
docker run --rm -p 8080:8000 -v booking-data:/data apartment-booking
```

Then open http://localhost:8080. The image runs as UID 10001 and does not
include the repository's local `booking.db`.

The CLI still works inside the image by overriding the default command:

```sh
docker run --rm -v booking-data:/data apartment-booking \
  python booking.py apartment list
```

To use an existing local database instead, bind-mount the file (it must
already exist and be writable by UID 10001):

```sh
docker run --rm -p 8000:8000 \
  --mount type=bind,src="$(pwd)/booking.db",dst=/data/booking.db \
  apartment-booking
```

## Architecture

Three layers, so business logic is testable without the CLI or a real
database file:

```
CLI (booking.py, app/cli.py)   args parsing, output, exit codes
      |
Service layer (app/services.py)  validation, overlap rules
      |
Repository layer (app/repository.py)  SQL only
      |
SQLite (app/db.py, booking.db)
```

## Design decisions

- **Dates stored as ISO text** — they sort and compare correctly as strings.
- **Half-open ranges `[from, to)`** — a guest can check in on the day
  another checks out. Two bookings overlap when
  `new_from < existing_to AND new_to > existing_from`.
- **Change excludes itself** — the overlap query takes
  `exclude_booking_id` so a booking can be "changed" onto its own dates.
- **Remove policy: reject** — an apartment with bookings cannot be removed;
  bookings must be cancelled first (chosen over cascade-delete as the
  safer, more explicit option).
- **Apartment IDs** — new apartments take the lowest available positive ID,
  filling gaps left by removals. Existing apartments are never renumbered,
  so bookings still refer to the same apartment. A removed apartment's ID
  may later refer to a different apartment; do not treat IDs as permanent
  historical references.
- **Validation** — `from < to`, strict ISO dates, referenced apartments
  must exist. Empty names/addresses are rejected.

## Development

```sh
pytest --cov=app --cov-fail-under=80
ruff check .
```

## Performance test

`locustfile.py` models a read-heavy browser session: one login per simulated
user, then `GET /api/apartments`, `GET /api/search`, and `GET /api/bookings`
in a 4:2:1 mix with one-to-three-second think time.

Install Locust separately from the runtime dependencies:

```sh
python3 -m venv /tmp/booking-perf-venv
/tmp/booking-perf-venv/bin/pip install -r requirements-perf.txt
```

Start the Compose stack and seed one account (for the perf stack,
`docker-compose.perf.yml` maps `booking-data` to a temporary
`booking-perf-data` volume):

```sh
docker volume create booking-data        # or: add -f docker-compose.perf.yml
docker compose up -d --build
curl -c /tmp/cookies -H 'Content-Type: application/json' \
  -d '{"email":"load-test@example.test","password":"local-test-password"}' \
  http://localhost:8080/api/auth/register
```

Run headless through the nginx gateway:

```sh
LOCUST_EMAIL=load-test@example.test \
LOCUST_PASSWORD=local-test-password \
/tmp/booking-perf-venv/bin/locust -f locustfile.py --headless \
  -H http://localhost:8080 -u 400 -r 20 -t 60s \
  --csv /tmp/booking-load
```

The measured 60-second Docker run at 400 users issued 10,420 requests
(~174 req/s) with 0 failures; read endpoints stayed at a 4 ms median and
~82 ms p95, while login was the bottleneck during the ramp (p95 ≈2.3 s).
So the practical capacity from this workload is about 400 concurrent users on
this local Docker environment; 150 users was comfortably stable (0 failures,
aggregate p95 21 ms).

## Quality assessment

- **Observability:** not enough to trace a click end-to-end. nginx adds
  forwarding headers and each Python service emits access logs, and RabbitMQ
  has management/metrics endpoints, but there is no structured request ID,
  OpenTelemetry span, cross-service correlation, or browser instrumentation.
- **Resilience:** partial. The nginx gateway isolates failures: stopping
  `auth-service` left `GET /api/apartments` at 200 and restored `/api/me`
  after restart; stopping `booking-service` returned 504 for booking routes
  while `/api/me` stayed 200. Stopping `consumer` leaves a newly registered
  user at 401 on booking routes until it restarts, then the queued
  `user_registered` event is applied. `notify.publish` is best-effort.
- **Modularity:** good. CLI, HTTP handlers, service rules, repository SQL,
  auth, notification publishing, projection maintenance, and the frontend are
  separate. The main coupling is shared SQLite state (`session`, `users`,
  `user_projection`, apartments) rather than per-service data stores.

## GitHub Actions

The workflow in `.github/workflows/ci.yml` runs Ruff, tests, and an 80%
coverage gate on Python 3.11-3.14. It also builds the Docker image and
checks that SQLite data survives between container invocations. Checks run
on pull requests and pushes to `main` (or manually via Actions).

To publish a release, push a version tag after the changes are on `main`:

```sh
git tag v1.0.0
git push origin v1.0.0
```

The tag runs all checks before publishing
`ghcr.io/emekss/continuous_integration_projects:v1.0.0` to GitHub Container
Registry. Publication uses the built-in `GITHUB_TOKEN` with `packages: write`;
no personal access token is needed. GitHub Packages may make the image
private initially; change its visibility in the repository's Packages
settings if you want unauthenticated pulls. This CLI has no server deployment
step: run the published image wherever you want, attaching a persistent
volume at `/data`.
