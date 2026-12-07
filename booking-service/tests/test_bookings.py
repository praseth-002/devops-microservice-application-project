import io
import json
import logging

import pytest
from sqlalchemy.exc import OperationalError


def book(client, student_id=1, slot_id=10, **kwargs):
    return client.post("/bookings", json={"student_id": student_id, "slot_id": slot_id}, **kwargs)


def test_health_and_metrics(client):
    assert client.get("/health").json() == {"status": "ok"}
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "http_requests_total" in r.text or "http_request_duration" in r.text


def test_create_booking(client, downstream):
    r = book(client)
    assert r.status_code == 201
    data = r.json()
    assert data["student_id"] == 1 and data["slot_id"] == 10
    assert data["status"] == "active"
    # Slot details copied from Room Service
    assert data["room_id"] == 3 and data["date"] == "2026-12-10"
    assert data["start_time"] == "09:00" and data["end_time"] == "10:00"
    assert downstream.slots[10]["reserved"] is True


def test_same_slot_twice_is_409(client):
    assert book(client).status_code == 201
    r = book(client)
    assert r.status_code == 409
    assert r.json()["detail"] == "Slot not available"


def test_unknown_student_is_404_and_slot_untouched(client, downstream):
    r = book(client, student_id=99)
    assert r.status_code == 404
    assert r.json()["detail"] == "Student not found"
    assert downstream.slots[10]["reserved"] is False
    assert all(req.url.host == "student-service" for req in downstream.requests)


def test_unknown_slot_is_404(client):
    r = book(client, slot_id=999)
    assert r.status_code == 404
    assert r.json()["detail"] == "Slot not found"


@pytest.mark.parametrize("service", ["student-service", "room-service"])
def test_downstream_unreachable_is_502(client, downstream, service):
    downstream.down.add(service)
    r = book(client)
    assert r.status_code == 502
    assert service in r.json()["detail"]


def test_invalid_body_is_422(client):
    assert client.post("/bookings", json={"student_id": "abc"}).status_code == 422
    assert client.post("/bookings", json={"student_id": 0, "slot_id": 10}).status_code == 422


def test_list_bookings_by_student(client):
    book(client, slot_id=10)
    book(client, slot_id=11)
    r = client.get("/bookings", params={"student_id": 1})
    assert r.status_code == 200
    assert {b["slot_id"] for b in r.json()} == {10, 11}
    assert client.get("/bookings", params={"student_id": 2}).json() == []


def test_list_requires_student_id(client):
    assert client.get("/bookings").status_code == 422


def test_get_booking(client):
    booking_id = book(client).json()["id"]
    assert client.get(f"/bookings/{booking_id}").json()["id"] == booking_id
    assert client.get("/bookings/12345").status_code == 404


def test_cancel_frees_slot_and_allows_rebooking(client, downstream):
    booking_id = book(client).json()["id"]
    r = client.delete(f"/bookings/{booking_id}")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_at"] is not None
    assert downstream.slots[10]["reserved"] is False
    assert book(client).status_code == 201

    active = client.get("/bookings", params={"student_id": 1, "status": "active"}).json()
    assert len(active) == 1


def test_cancel_twice_is_409(client):
    booking_id = book(client).json()["id"]
    client.delete(f"/bookings/{booking_id}")
    assert client.delete(f"/bookings/{booking_id}").status_code == 409


def test_cancel_unknown_is_404(client):
    assert client.delete("/bookings/12345").status_code == 404


def test_cancel_with_room_service_down_keeps_booking(client, downstream):
    booking_id = book(client).json()["id"]
    downstream.down.add("room-service")
    assert client.delete(f"/bookings/{booking_id}").status_code == 502
    assert client.get(f"/bookings/{booking_id}").json()["status"] == "active"


def test_failed_save_releases_slot(client, downstream, monkeypatch):
    from sqlalchemy.orm import Session

    def broken_commit(self):
        raise OperationalError("INSERT", {}, Exception("db down"))

    monkeypatch.setattr(Session, "commit", broken_commit)
    r = book(client)
    assert r.status_code == 500
    assert downstream.slots[10]["reserved"] is False


def test_correlation_id_forwarded_and_returned(client, downstream):
    r = book(client, headers={"X-Correlation-ID": "test-cid-123"})
    assert r.headers["X-Correlation-ID"] == "test-cid-123"
    assert downstream.requests, "expected downstream calls"
    assert all(req.headers["X-Correlation-ID"] == "test-cid-123" for req in downstream.requests)


def test_correlation_id_generated_when_missing(client, downstream):
    r = book(client)
    cid = r.headers["X-Correlation-ID"]
    assert len(cid) == 36
    assert all(req.headers["X-Correlation-ID"] == cid for req in downstream.requests)


def test_failed_booking_logged_as_json_with_reason(client):
    app_log = logging.getLogger("app")
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(app_log.handlers[0].formatter)  # the JSON formatter from observability.py
    app_log.addHandler(handler)
    try:
        book(client)
        book(client, headers={"X-Correlation-ID": "dup-1"})
    finally:
        app_log.removeHandler(handler)
    lines = [json.loads(line) for line in buf.getvalue().splitlines()]
    reasons = [l for l in lines if l["message"] == "booking rejected: slot not available"]
    assert reasons, lines
    entry = reasons[0]
    assert entry["level"] == "WARNING"
    assert entry["service"] == "booking-service"
    assert entry["correlation_id"] == "dup-1"
    assert entry["slot_id"] == 10
    assert {"timestamp", "level", "service", "correlation_id", "message"} <= set(entry)
