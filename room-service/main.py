"""PLACEHOLDER so CI and docker compose work before the real room-service exists.
Replace this file with the real service; see docs/STUDENT_ROOM_SERVICES_SPEC.md.
Keep setup_observability(app, "room-service") right after creating the app."""
from fastapi import FastAPI

from observability import setup_observability

app = FastAPI(title="room-service (placeholder)")
setup_observability(app, "room-service")
