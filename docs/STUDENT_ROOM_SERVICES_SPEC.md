# Student Service & Room Service: what to build

For: Phon Sokleaphea (Student & Room Services). From: Pich (Booking Service & Containerization).
Read `docs/CONTRACT.md` too. This file is the concrete API; the contract is the shared rules.

## 0. What is already there (don't delete)
`student-service/` and `room-service/` already have a **placeholder** so CI and Docker Compose work:

| File | What to do |
|---|---|
| `Dockerfile` | **Keep as is.** It runs `uvicorn main:app` on port 8000 and copies every `*.py` file. |
| `observability.py` | **Keep, don't edit.** Gives you `/health`, `/metrics`, JSON logs and correlation IDs. |
| `requirements.txt` | Keep these lines; add more if you need them. |
| `main.py` | **Replace** with your service. Keep `setup_observability(app, "student-service")` (or `"room-service"`) right after `app = FastAPI()`. |
| `tests/test_health.py` | Keep it, and add your own tests next to it. |

Use `booking-service/` as a working example: `db.py` (SQLAlchemy + PostgreSQL, SQLite in tests),
`tests/conftest.py` (test setup). You can copy `db.py` and change the model.

Rules that are easy to miss:
- Read the DB connection string from `DATABASE_URL` (Compose sets it; Neon online). In `db.py`,
  `_normalize_url` already makes Neon's `postgresql://...?sslmode=require` URL work.
- Create tables on startup (`Base.metadata.create_all(engine)`).
- Don't define `/health` or `/metrics` yourself; `observability.py` does it.
- `python -m pytest` inside the service folder must pass with **no database running**
  (use SQLite like booking-service does). CI runs exactly this.
- IDs are **integers**. Dates are `"YYYY-MM-DD"`, times are `"HH:MM"` with two digits (`"09:00"`).
- Errors: raise `HTTPException(status_code=..., detail="...")`. The frontend shows `detail`.

## 1. Student Service

Table `students`: `id` (int, auto), `name` (text, required), `email` (text, required, **unique**),
`created_at` (timestamp).

| Method & path | Request | Success | Errors |
|---|---|---|---|
| `POST /students` | `{"name": "Pich", "email": "pich@example.com"}` | `201` student | `409` email already registered, `422` missing/invalid fields |
| `GET /students/{id}` | | `200` student | `404` `"Student not found"` |
| `GET /students?email=` | | `200` student | `404` |

Student JSON:
```json
{"id": 1, "name": "Pich", "email": "pich@example.com", "created_at": "2026-12-02T09:00:00Z"}
```
`GET /students?email=` lets the frontend "log in" an already-registered student (agree the exact
behaviour with Kimly, who builds the frontend).

**Booking Service depends on:** `GET /students/{id}` returning `200` or `404`. Anything else makes a
booking fail with `502`.

## 2. Room Service

Tables:
- `rooms`: `id`, `name` (unique), `capacity` (int), `location` (text, optional)
- `slots`: `id`, `room_id` (FK), `date`, `start_time`, `end_time`, `reserved` (bool, default false).
  Unique on (`room_id`, `date`, `start_time`).

| Method & path | Request | Success | Errors |
|---|---|---|---|
| `POST /rooms` | `{"name": "Room A", "capacity": 6, "location": "Floor 2"}` | `201` room | `409` name exists, `422` |
| `GET /rooms` | | `200` list of rooms | |
| `GET /rooms/{id}` | | `200` room | `404` |
| `GET /rooms/{id}/slots?date=2026-12-10` | | `200` list of slots for that day, ordered by `start_time` | `404` room, `422` bad date |
| `PUT /slots/{id}/reserve` | (no body) | `200` slot (now `reserved: true`) | `404` `"Slot not found"`, `409` `"Slot not available"` |
| `PUT /slots/{id}/release` | (no body) | `200` slot (now `reserved: false`), also if it was already free | `404` |

Room JSON: `{"id": 1, "name": "Room A", "capacity": 6, "location": "Floor 2"}`

Slot JSON (**Booking Service copies `room_id`, `date`, `start_time`, `end_time` from it**):
```json
{"id": 10, "room_id": 1, "date": "2026-12-10", "start_time": "09:00", "end_time": "10:00", "reserved": false}
```

### Where slots come from
Suggested: when `GET /rooms/{id}/slots?date=` is called and that room has no slots on that date,
create them (1-hour slots, 08:00 to 18:00) and return them. Thanks to the unique constraint, two
requests at the same time can't create duplicates (catch the `IntegrityError` and re-read).

Also add a few rooms on startup if the table is empty (e.g. Room A, Room B, Room C), so the demo works
on a fresh database.

### Reserve must be atomic (most important rule)
Two students clicking the same slot at the same moment must not both get `200`. Do it in **one** SQL
statement, not "read, check, then write":
```python
from sqlalchemy import update

result = session.execute(
    update(Slot).where(Slot.id == slot_id, Slot.reserved.is_(False)).values(reserved=True)
)
session.commit()
if result.rowcount == 0:
    if session.get(Slot, slot_id) is None:
        raise HTTPException(404, "Slot not found")
    log.warning("reserve rejected: slot already reserved", extra={"fields": {"slot_id": slot_id}})
    raise HTTPException(409, "Slot not available")
return session.get(Slot, slot_id)
```

**Booking Service depends on:** `reserve` returning `200`/`404`/`409`, and `release` returning
`200`/`404`, exactly as above.

## 3. Logging
Every request is already logged for you. Only add a line when you reject something, with the reason:
```python
from observability import log
log.warning("register rejected: email already exists", extra={"fields": {"email": email}})
```

## 4. Tests to write (at least)
Student: register OK, duplicate email → 409, missing name → 422, get by id, unknown id → 404.
Room: create/list rooms, slots for a date are generated once (calling twice returns the same IDs),
reserve → 200, reserve again → 409, unknown slot → 404, release then reserve again → 200.

## 5. Check it end to end
```bash
cp .env.example .env                       # once
docker network create app-net              # once
docker compose up -d --build student-service room-service booking-service
docker compose ps                          # all should be (healthy)

# call from inside the Docker network
alias dc='docker run --rm --network app-net curlimages/curl:8.11.1 -s -H "Content-Type: application/json"'
dc -X POST http://student-service:8000/students -d '{"name":"Test","email":"t@example.com"}'
dc "http://room-service:8000/rooms"
dc "http://room-service:8000/rooms/1/slots?date=2026-12-10"
dc -X POST http://booking-service:8000/bookings -d '{"student_id":1,"slot_id":1}'   # 201
dc -X POST http://booking-service:8000/bookings -d '{"student_id":1,"slot_id":1}'   # 409 Slot not available
```
If the two booking calls give `201` then `409`, the three services work together.

## 6. Postman
The proposal asks you for a Postman collection. Put it in `docs/postman/` and include the booking calls
above, so the demo can run from Postman too.
