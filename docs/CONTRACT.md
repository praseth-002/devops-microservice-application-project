# Team Contract

Everything here is a rule other roles depend on. Change it only by PR + telling the team.

## 1. Services, names, ports
All containers join the Docker network **`app-net`**. Services reach each other by service name.

| Service | Compose name | Container port | DB |
|---|---|---|---|
| Frontend (Nginx) | `frontend` | 80 (published on host 80) | none |
| Student Service | `student-service` | 8000 | `students_db` (PostgreSQL) |
| Room Service | `room-service` | 8000 | `rooms_db` (PostgreSQL) |
| Booking Service | `booking-service` | 8000 | `bookings_db` (PostgreSQL) |

Every backend listens on **8000 inside the container**. The names and network in this section apply
to the local Docker Compose stack. Locally, Nginx proxies `/api/*` to the services.

Online, the frontend is on Vercel, each backend is a Render web service (with `PORT=8000`) and each
database is a separate Neon project. **The Render backend URLs are public**, including `/metrics`.
Do not put secrets or sensitive data in any response.

Nginx and `frontend/vercel.json` must use the same routes:

| Frontend calls | Forwarded to |
|---|---|
| `/api/students...` | Student Service `/students...` |
| `/api/rooms...` | Room Service `/rooms...` |
| `/api/slots/...` | Room Service `/slots/...` |
| `/api/bookings...` | Booking Service `/bookings...` |

## 2. Required endpoints on every backend
- `GET /health` returns `200 {"status":"ok"}` (used by Docker healthchecks).
- `GET /metrics` Prometheus format. FastAPI: `prometheus-fastapi-instrumentator`
  (`Instrumentator().instrument(app).expose(app)`).

## 3. Error status codes (the demo depends on these)
- Student not found: `404`
- Slot already taken: `409`
- Downstream service unreachable: `502`
- Unexpected errors: `500`

The error-rate dashboard counts 4xx and 5xx, so the "slot not available" demo shows up as a spike.

## 4. Correlation ID
- Header: **`X-Correlation-ID`**.
- Nginx (local) or the first service to receive a request generates a UUID if the header is missing.
  Online, do not rely on Vercel to generate it, so every service must be able to.
- Every outgoing service-to-service call **must forward** the header.
- Every response returns it in the response header.
- Every log line includes it (see below).

## 5. Log format
One JSON object per line, written to **stdout** (not files). Promtail collects Docker stdout.

Required fields:
```json
{"timestamp":"2026-11-23T10:15:30.123Z","level":"INFO","service":"booking-service","correlation_id":"b3c1...","message":"booking created"}
```
- `timestamp`: ISO 8601 UTC
- `level`: `DEBUG|INFO|WARNING|ERROR`
- `service`: must equal the compose service name
- `correlation_id`: the request's ID (`"-"` if none, e.g. startup logs)
- `message`: short human-readable text

Optional but encouraged on request logs: `method`, `path`, `status`, `duration_ms`.
Log every failed booking at `WARNING` or `ERROR` with the reason.

## 6. Environment variables and secrets
- Names are `UPPER_SNAKE_CASE`. Commit `.env.example`, never `.env`.
- DB credentials and URLs come from env vars, never hard-coded.
- Each backend reads its database connection string from `DATABASE_URL`. Compose sets it locally;
  Render holds the Neon string online. Neon connections use SSL, so check that the database driver
  accepts the SSL settings in that string.
- Booking Service reads `STUDENT_SERVICE_URL` and `ROOM_SERVICE_URL`. Online, allow at least 90 seconds
  for these calls because a sleeping service is slow to wake, and test this through the frontend.
- CI/CD secrets live in GitHub Actions secrets. App runtime secrets live in Render.

## 7. Compose ownership
- `docker-compose.yml` (app stack): owned by the Containerization role.
- `monitoring/docker-compose.monitoring.yml`: owned by Observability.
- The `app-net` network is created once (`docker network create app-net`) or declared by the main compose;
  monitoring references it as `external: true`.
- Every service in the main compose needs a `healthcheck`, and its service name must match section 1.

## 8. Git workflow
- `main` is protected: no direct pushes, merges via PR with at least 1 review.
- Branches: `feature/<name>-<topic>`, e.g. `feature/sett-monitoring`.
- CI runs tests and builds images on every push and on PRs to `main`; images publish to Docker Hub only
  from `main`. Deployment is described in the README.
- Each service has its own `tests/` folder runnable with one command (`pytest`).

## 9. Booking Service API and what it needs from the other services
Booking Service (`booking-service/`) exposes:

| Method & path | Body / query | Success | Errors |
|---|---|---|---|
| `POST /bookings` | `{"student_id": 1, "slot_id": 10}` | `201` booking | `404` student or slot not found, `409` slot not available, `422` bad body, `502` other service down |
| `GET /bookings?student_id=1[&status=active\|cancelled]` | | `200` list, newest first | `422` missing `student_id` |
| `GET /bookings/{id}` | | `200` booking | `404` |
| `DELETE /bookings/{id}` | | `200` booking with `status: "cancelled"` | `404`, `409` already cancelled, `502` Room Service down |

A booking looks like:
```json
{"id": 1, "student_id": 1, "slot_id": 10, "room_id": 3, "date": "2026-12-10",
 "start_time": "09:00", "end_time": "10:00", "status": "active",
 "created_at": "2026-12-02T09:00:00Z", "cancelled_at": null}
```
Errors are FastAPI's `{"detail": "Slot not available"}`, so the frontend can show `detail` directly.

**Student Service and Room Service must provide** (IDs are integers; full spec in `docs/STUDENT_ROOM_SERVICES_SPEC.md`):

| Call | Must return |
|---|---|
| `GET /students/{id}` | `200` student, `404` if unknown |
| `PUT /slots/{id}/reserve` | `200` with the slot JSON (`room_id`, `date`, `start_time`, `end_time` are copied into the booking if present), `409` if already reserved, `404` if unknown. Must be atomic so two requests can't both get `200`. |
| `PUT /slots/{id}/release` | `200` when freed (also if it was already free), `404` if unknown |

## 10. Owners
| Area | Owner |
|---|---|
| Frontend | Hak Kimly |
| Student & Room Services | TBD |
| Booking Service & Containerization | Soeum Reaseychanbopich (Pich) |
| CI/CD & Cloud Deployment | Chhorn Norakjed |
| Observability | Sett |
