"""Booking Service: creates, lists and cancels bookings.

POST /bookings: (1) check the student with Student Service, (2) reserve the slot with Room Service,
(3) save the booking in bookings_db. Errors follow docs/CONTRACT.md section 3.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

import clients
from db import Booking, get_session, init_db
from observability import log, setup_observability

SERVICE = "booking-service"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    log.info("booking-service started")
    yield


app = FastAPI(title="Booking Service", lifespan=lifespan)
setup_observability(app, SERVICE)


class BookingCreate(BaseModel):
    student_id: int = Field(gt=0)
    slot_id: int = Field(gt=0)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    student_id: int
    slot_id: int
    room_id: Optional[int] = None
    date: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    status: str
    created_at: datetime
    cancelled_at: Optional[datetime] = None


def _bad_gateway(exc: clients.DownstreamError, action: str) -> HTTPException:
    log.error(f"{action} failed: {exc.service} {exc.reason}",
              extra={"fields": {"target": exc.service, "reason": exc.reason}})
    return HTTPException(status_code=502, detail=f"{exc.service} is unavailable, please try again")


def _str_or_none(value) -> Optional[str]:
    return None if value is None else str(value)


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@app.post("/bookings", response_model=BookingOut, status_code=201)
def create_booking(body: BookingCreate, session: Session = Depends(get_session)):
    fields = {"student_id": body.student_id, "slot_id": body.slot_id}

    try:
        clients.get_student(body.student_id)
    except clients.StudentNotFound:
        log.warning("booking rejected: student not found", extra={"fields": fields})
        raise HTTPException(status_code=404, detail="Student not found")
    except clients.DownstreamError as exc:
        raise _bad_gateway(exc, "booking")

    try:
        slot = clients.reserve_slot(body.slot_id)
    except clients.SlotNotAvailable:
        log.warning("booking rejected: slot not available", extra={"fields": fields})
        raise HTTPException(status_code=409, detail="Slot not available")
    except clients.SlotNotFound:
        log.warning("booking rejected: slot not found", extra={"fields": fields})
        raise HTTPException(status_code=404, detail="Slot not found")
    except clients.DownstreamError as exc:
        raise _bad_gateway(exc, "booking")

    booking = Booking(
        student_id=body.student_id,
        slot_id=body.slot_id,
        room_id=_int_or_none(slot.get("room_id")),
        date=_str_or_none(slot.get("date")),
        start_time=_str_or_none(slot.get("start_time")),
        end_time=_str_or_none(slot.get("end_time")),
        status="active",
    )
    try:
        session.add(booking)
        session.commit()
    except Exception:
        session.rollback()
        log.exception("saving booking failed, releasing the reserved slot", extra={"fields": fields})
        try:
            clients.release_slot(body.slot_id)
        except clients.DownstreamError as exc:
            log.error("could not release slot after failed save", extra={"fields": {**fields, "reason": exc.reason}})
        raise HTTPException(status_code=500, detail="Could not save the booking")

    log.info("booking created", extra={"fields": {**fields, "booking_id": booking.id}})
    return booking


@app.get("/bookings", response_model=list[BookingOut])
def list_bookings(
    student_id: int = Query(gt=0),
    status: Optional[str] = Query(None, pattern="^(active|cancelled)$"),
    session: Session = Depends(get_session),
):
    query = select(Booking).where(Booking.student_id == student_id)
    if status:
        query = query.where(Booking.status == status)
    return session.scalars(query.order_by(Booking.created_at.desc(), Booking.id.desc())).all()


def _get_or_404(session: Session, booking_id: int) -> Booking:
    booking = session.get(Booking, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return booking


@app.get("/bookings/{booking_id}", response_model=BookingOut)
def get_booking(booking_id: int, session: Session = Depends(get_session)):
    return _get_or_404(session, booking_id)


@app.delete("/bookings/{booking_id}", response_model=BookingOut)
def cancel_booking(booking_id: int, session: Session = Depends(get_session)):
    """Cancels the booking (kept with status "cancelled") and frees the slot in Room Service."""
    booking = _get_or_404(session, booking_id)
    fields = {"booking_id": booking.id, "slot_id": booking.slot_id, "student_id": booking.student_id}
    if booking.status == "cancelled":
        log.warning("cancel rejected: already cancelled", extra={"fields": fields})
        raise HTTPException(status_code=409, detail="Booking is already cancelled")

    # Free the slot first: if Room Service is down, the booking stays active and the user can retry.
    try:
        clients.release_slot(booking.slot_id)
    except clients.DownstreamError as exc:
        raise _bad_gateway(exc, "cancel")

    booking.status = "cancelled"
    booking.cancelled_at = datetime.now(timezone.utc)
    session.commit()
    log.info("booking cancelled", extra={"fields": fields})
    return booking
