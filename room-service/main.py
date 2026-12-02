"""Room Service: manages rooms and their time slots.

Endpoints to build (see docs/CONTRACT.md and the project proposal):
  POST /rooms                          create a room                       -> 201
  GET  /rooms                          list all rooms                      -> 200
  GET  /rooms/{room_id}/slots?date=    list a room's slots for a date      -> 200, 404 if room not found
  PUT  /slots/{slot_id}/reserve        mark a slot as taken                -> 200, 404 if not found, 409 if already taken
  PUT  /slots/{slot_id}/release        free a slot again (booking cancel)  -> 200, 404 if not found
  GET  /health, /metrics               already added by observability.py, don't write these
"""
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from observability import log, setup_observability

SERVICE_NAME = "room-service"  # must match the compose service name


# ---------- Database (done, same as student-service) ----------

def _database_url() -> str:
    url = os.environ["DATABASE_URL"]
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


engine = create_engine(_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- Tables (TODO) ----------

# TODO: class Room(Base)  -> table "rooms"
#   columns to think about: id, name, capacity, ...

# TODO: class Slot(Base)  -> table "slots"
#   columns to think about: id, room_id (ForeignKey to rooms.id), date, start_time, end_time, is_reserved
#   Design question: who creates the slots? Options:
#     a) when a room is created, or
#     b) the first time someone asks GET /rooms/{id}/slots?date=..., generate them for that day
#        (e.g. one per hour, 08:00-18:00) if none exist yet.


# ---------- Request / response shapes (TODO) ----------

# TODO: RoomCreate(BaseModel)  -> what POST /rooms receives
# TODO: RoomOut(BaseModel)     -> what you return for a room   (add model_config = {"from_attributes": True})
# TODO: SlotOut(BaseModel)     -> what you return for a slot


# ---------- App (done) ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # creates your tables on startup
    yield


app = FastAPI(title="Room Service", lifespan=lifespan)
setup_observability(app, SERVICE_NAME)


# ---------- Endpoints (TODO) ----------

# TODO: POST /rooms

# TODO: GET /rooms

# TODO: GET /rooms/{room_id}/slots?date=YYYY-MM-DD

# TODO: PUT /slots/{slot_id}/reserve
#   Booking Service calls this. Return 409 if the slot is already reserved (the demo depends on it),
#   and log the reason, e.g. log.warning("reserve rejected: slot already taken", extra={"fields": {"slot_id": slot_id}})

# TODO: PUT /slots/{slot_id}/release
