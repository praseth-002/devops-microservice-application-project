import os
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint, create_engine, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from observability import log, setup_observability

SERVICE_NAME = "room-service"  # must match the compose service name


# ---------- Database ----------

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


# ---------- Tables ----------

class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    capacity: Mapped[int] = mapped_column(Integer)
    location: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (UniqueConstraint("room_id", "date", "start_time"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id"), index=True)
    date: Mapped[str] = mapped_column(String(10))       # "2026-12-10"
    start_time: Mapped[str] = mapped_column(String(5))  # "09:00"
    end_time: Mapped[str] = mapped_column(String(5))    # "10:00"
    reserved: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------- Request / response shapes ----------

class RoomCreate(BaseModel):
    name: str = Field(min_length=1)
    capacity: int = Field(gt=0)
    location: str | None = None


class RoomOut(BaseModel):
    id: int
    name: str
    capacity: int
    location: str | None = None

    model_config = {"from_attributes": True}


class SlotOut(BaseModel):
    id: int
    room_id: int
    date: str
    start_time: str
    end_time: str
    reserved: bool

    model_config = {"from_attributes": True}


# ---------- Startup ----------

DEFAULT_ROOMS = [
    {"name": "Room A", "capacity": 4, "location": "Floor 1"},
    {"name": "Room B", "capacity": 6, "location": "Floor 2"},
    {"name": "Room C", "capacity": 10, "location": "Floor 3"},
]


def _seed_rooms() -> None:
    """Add a few rooms on a fresh database so the demo works straight away."""
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Room)) > 0:
            return
        db.add_all([Room(**room) for room in DEFAULT_ROOMS])
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine) 
    _seed_rooms()
    yield


app = FastAPI(title="Room Service", lifespan=lifespan)
setup_observability(app, SERVICE_NAME)


# ---------- Rooms ----------

def _get_room_or_404(db: Session, room_id: int) -> Room:
    room = db.get(Room, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Room not found")
    return room


@app.post("/rooms", response_model=RoomOut, status_code=201)
def create_room(body: RoomCreate, db: Session = Depends(get_db)):
    room = Room(
        name=body.name.strip(),
        capacity=body.capacity,
        location=body.location.strip() if body.location else None,
    )
    db.add(room)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        log.warning("create room rejected: name already exists", extra={"fields": {"name": room.name}})
        raise HTTPException(status_code=409, detail="Room name already taken")
    db.refresh(room)
    log.info("room created", extra={"fields": {"room_id": room.id, "name": room.name}})
    return room


@app.get("/rooms", response_model=list[RoomOut])
def list_rooms(db: Session = Depends(get_db)):
    return db.scalars(select(Room).order_by(Room.id)).all()


@app.get("/rooms/{room_id}", response_model=RoomOut)
def get_room(room_id: int, db: Session = Depends(get_db)):
    return _get_room_or_404(db, room_id)


# ---------- Slots ----------

OPENING_HOUR = 8   # first slot starts 08:00
CLOSING_HOUR = 18  # last slot ends 18:00


def _slots_for_day(db: Session, room_id: int, day: str) -> list[Slot]:
    query = select(Slot).where(Slot.room_id == room_id, Slot.date == day).order_by(Slot.start_time)
    return list(db.scalars(query).all())


@app.get("/rooms/{room_id}/slots", response_model=list[SlotOut])
def list_slots(room_id: int, day: date = Query(alias="date"), db: Session = Depends(get_db)):
    _get_room_or_404(db, room_id)
    day_str = day.isoformat()  # "2026-12-10"

    slots = _slots_for_day(db, room_id, day_str)
    if slots:
        return slots

    db.add_all([
        Slot(room_id=room_id, date=day_str, start_time=f"{hour:02d}:00", end_time=f"{hour + 1:02d}:00")
        for hour in range(OPENING_HOUR, CLOSING_HOUR)
    ])
    try:
        db.commit()
        log.info("slots generated", extra={"fields": {"room_id": room_id, "date": day_str}})
    except IntegrityError:
        db.rollback() 
    return _slots_for_day(db, room_id, day_str)


@app.put("/slots/{slot_id}/reserve", response_model=SlotOut)
def reserve_slot(slot_id: int, db: Session = Depends(get_db)):
    result = db.execute(
        update(Slot).where(Slot.id == slot_id, Slot.reserved.is_(False)).values(reserved=True)
    )
    db.commit()

    if result.rowcount == 0:
        if db.get(Slot, slot_id) is None:
            log.warning("reserve rejected: slot not found", extra={"fields": {"slot_id": slot_id}})
            raise HTTPException(status_code=404, detail="Slot not found")
        log.warning("reserve rejected: slot already reserved", extra={"fields": {"slot_id": slot_id}})
        raise HTTPException(status_code=409, detail="Slot not available")

    log.info("slot reserved", extra={"fields": {"slot_id": slot_id}})
    return db.get(Slot, slot_id)


@app.put("/slots/{slot_id}/release", response_model=SlotOut)
def release_slot(slot_id: int, db: Session = Depends(get_db)):
    slot = db.get(Slot, slot_id)
    if slot is None:
        log.warning("release rejected: slot not found", extra={"fields": {"slot_id": slot_id}})
        raise HTTPException(status_code=404, detail="Slot not found")
    slot.reserved = False 
    db.commit()
    db.refresh(slot)
    log.info("slot released", extra={"fields": {"slot_id": slot_id}})
    return slot
