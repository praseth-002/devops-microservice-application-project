import os
import re
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

# Use a throwaway SQLite file instead of PostgreSQL. Must be set before db.py is imported.
_db_file = Path(tempfile.mkdtemp()) / "test_bookings.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import clients  # noqa: E402
from db import Base, engine  # noqa: E402
from main import app  # noqa: E402


class FakeDownstream:
    """Pretends to be Student Service and Room Service."""

    def __init__(self):
        self.students = {1: {"id": 1, "name": "Pich", "email": "pich@example.com"}}
        self.slots = {
            10: {"id": 10, "room_id": 3, "date": "2026-12-10", "start_time": "09:00", "end_time": "10:00", "reserved": False},
            11: {"id": 11, "room_id": 3, "date": "2026-12-10", "start_time": "10:00", "end_time": "11:00", "reserved": False},
        }
        self.down = set()       # service names that act unreachable
        self.requests = []      # every request received, for assertions

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host in self.down:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path

        if host == "student-service":
            m = re.fullmatch(r"/students/(\d+)", path)
            if m and request.method == "GET":
                student = self.students.get(int(m.group(1)))
                return httpx.Response(200, json=student) if student else httpx.Response(404, json={"detail": "Student not found"})

        if host == "room-service":
            m = re.fullmatch(r"/slots/(\d+)/(reserve|release)", path)
            if m and request.method == "PUT":
                slot = self.slots.get(int(m.group(1)))
                if slot is None:
                    return httpx.Response(404, json={"detail": "Slot not found"})
                if m.group(2) == "reserve":
                    if slot["reserved"]:
                        return httpx.Response(409, json={"detail": "Slot not available"})
                    slot["reserved"] = True
                else:
                    slot["reserved"] = False
                return httpx.Response(200, json=slot)

        return httpx.Response(500, json={"detail": "unexpected call in test"})


@pytest.fixture
def downstream(monkeypatch):
    fake = FakeDownstream()
    monkeypatch.setattr(clients, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))
    return fake


@pytest.fixture
def client(downstream):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c
