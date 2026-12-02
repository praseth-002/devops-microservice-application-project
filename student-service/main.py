"""PLACEHOLDER so CI and docker compose work before the real student-service exists.
Replace this file with the real service; see docs/STUDENT_ROOM_SERVICES_SPEC.md.
Keep setup_observability(app, "student-service") right after creating the app."""
from fastapi import FastAPI

from observability import setup_observability

app = FastAPI(title="student-service (placeholder)")
setup_observability(app, "student-service")
