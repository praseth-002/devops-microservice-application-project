def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# TODO: write a test for each endpoint as you build it, e.g.
#   - create a room, then it shows up in GET /rooms
#   - GET /rooms/{id}/slots?date=... returns slots; unknown room -> 404
#   - reserve a free slot -> 200; reserve it again -> 409
#   - release a reserved slot -> it can be reserved again
#   - reserve/release an unknown slot -> 404
# See student-service/tests/test_students.py for the style.
