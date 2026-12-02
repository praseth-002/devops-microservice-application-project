import os
import sys
import tempfile
from pathlib import Path

import pytest

# Tests use a throwaway SQLite file instead of Postgres. Must be set before main.py is imported.
_db_file = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from main import Base, app, engine  # noqa: E402


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)  # fresh, empty tables for every test
    with TestClient(app) as c:      # "with" runs the startup code that creates the tables
        yield c
