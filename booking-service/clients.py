"""Calls to Student Service and Room Service. Every call forwards the correlation ID."""
import os

import httpx

from observability import correlation_headers, log

STUDENT_SERVICE_URL = os.getenv("STUDENT_SERVICE_URL", "http://student-service:8000").rstrip("/")
ROOM_SERVICE_URL = os.getenv("ROOM_SERVICE_URL", "http://room-service:8000").rstrip("/")
# Online, a sleeping Render service can take close to a minute to wake (docs/CONTRACT.md section 6).
TIMEOUT_SECONDS = float(os.getenv("DOWNSTREAM_TIMEOUT_SECONDS", "90"))


class StudentNotFound(Exception):
    pass


class SlotNotFound(Exception):
    pass


class SlotNotAvailable(Exception):
    pass


class DownstreamError(Exception):
    """The other service could not be reached or answered with an unexpected status."""

    def __init__(self, service: str, reason: str):
        super().__init__(f"{service}: {reason}")
        self.service = service
        self.reason = reason


def make_client() -> httpx.Client:
    """Replaced in tests with a client that uses a mock transport."""
    return httpx.Client(timeout=TIMEOUT_SECONDS)


def _call(service: str, method: str, url: str) -> httpx.Response:
    try:
        with make_client() as client:
            response = client.request(method, url, headers=correlation_headers())
    except httpx.RequestError as exc:
        raise DownstreamError(service, f"unreachable ({type(exc).__name__})") from exc
    log.info("downstream call", extra={"fields": {
        "target": service, "method": method, "url": url, "status": response.status_code,
    }})
    return response


def _json_or_empty(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def get_student(student_id: int) -> dict:
    r = _call("student-service", "GET", f"{STUDENT_SERVICE_URL}/students/{student_id}")
    if r.status_code == 404:
        raise StudentNotFound()
    if r.status_code != 200:
        raise DownstreamError("student-service", f"unexpected status {r.status_code}")
    return _json_or_empty(r)


def reserve_slot(slot_id: int) -> dict:
    r = _call("room-service", "PUT", f"{ROOM_SERVICE_URL}/slots/{slot_id}/reserve")
    if r.status_code == 409:
        raise SlotNotAvailable()
    if r.status_code == 404:
        raise SlotNotFound()
    if r.status_code != 200:
        raise DownstreamError("room-service", f"unexpected status {r.status_code}")
    return _json_or_empty(r)


def release_slot(slot_id: int) -> None:
    r = _call("room-service", "PUT", f"{ROOM_SERVICE_URL}/slots/{slot_id}/release")
    if r.status_code == 404:
        # Nothing left to free; the booking can still be cancelled.
        log.warning("release: slot no longer exists", extra={"fields": {"slot_id": slot_id}})
        return
    if r.status_code != 200:
        raise DownstreamError("room-service", f"unexpected status {r.status_code}")
