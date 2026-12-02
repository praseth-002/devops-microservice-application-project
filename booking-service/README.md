# Booking Service

Creates, lists and cancels room bookings. FastAPI + PostgreSQL (`bookings_db`).
API and the calls it makes to Student/Room Service: `docs/CONTRACT.md` section 9.

When a student books, the service:
1. calls Student Service `GET /students/{id}` to check that the student exists (`404` if not),
2. calls Room Service `PUT /slots/{id}/reserve` (`409` if the slot is already taken),
3. saves the booking. If saving fails, it releases the slot again and returns `500`.

Cancelling calls `PUT /slots/{id}/release` first, then marks the booking `cancelled`.
Every call forwards `X-Correlation-ID`, and all logs are JSON on stdout (`observability.py`).

## Environment
| Variable | Default |
|---|---|
| `DATABASE_URL` | `sqlite:///./bookings.db` (Compose and Render set a PostgreSQL URL; Neon `?sslmode=require` works) |
| `STUDENT_SERVICE_URL` | `http://student-service:8000` |
| `ROOM_SERVICE_URL` | `http://room-service:8000` |
| `DOWNSTREAM_TIMEOUT_SECONDS` | `90` (Compose sets `10`) |
| `PORT` | `8000` |

## Run the tests
```bash
cd booking-service
pip install -r requirements-dev.txt
python -m pytest
```
The tests use SQLite and a fake Student/Room Service, so no database or other service is needed.

## Run in Docker
```bash
docker network create app-net   # once
docker compose up -d --build booking-service
```
