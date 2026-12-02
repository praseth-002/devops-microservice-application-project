def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_register_and_get_student(client):
    r = client.post("/students", json={"name": "Phea", "email": "phea@example.com"})
    assert r.status_code == 201
    student = r.json()
    assert student["name"] == "Phea"
    assert student["email"] == "phea@example.com"

    r = client.get(f"/students/{student['id']}")
    assert r.status_code == 200
    assert r.json()["email"] == "phea@example.com"


def test_get_missing_student_returns_404(client):
    # Booking Service relies on this 404 (docs/CONTRACT.md section 3)
    assert client.get("/students/999").status_code == 404


def test_duplicate_email_returns_409(client):
    body = {"name": "Phea", "email": "phea@example.com"}
    assert client.post("/students", json=body).status_code == 201
    assert client.post("/students", json=body).status_code == 409


def test_invalid_email_returns_422(client):
    assert client.post("/students", json={"name": "Phea", "email": "not-an-email"}).status_code == 422


def test_correlation_id_is_returned(client):
    r = client.get("/students/1", headers={"X-Correlation-ID": "test-123"})
    assert r.headers["X-Correlation-ID"] == "test-123"

def test_get_student_by_email(client):
    r = client.post("/students", json={"name": "Phea", "email": "phea@example.com"})
    created = r.json()

    r = client.get("/students", params={"email": "phea@example.com"}, follow_redirects = False)
    assert r.status_code == 200
    assert r.json()["id"] == created["id"]
    assert r.json()["name"] == "Phea"

def test_get_student_by_email_ignores_case(client):
    client.post("/students", json={"name": "Phea", "email": "phea@example.com"})

    r = client.get("/students", params={"email": "PHEA@Example.com"})
    assert r.status_code == 200
    assert r.json()["email"] == "phea@example.com"


def test_get_student_by_unknown_email_returns_404(client):
    r = client.get("/students", params={"email": "nobody@example.com"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Student not found"


def test_get_student_without_email_returns_422(client):
    assert client.get("/students").status_code == 422