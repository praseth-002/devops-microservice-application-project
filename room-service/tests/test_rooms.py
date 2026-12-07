def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ---------- Rooms ----------

def test_create_room(client):
    r = client.post("/rooms", json={"name": "Test Room", "capacity": 6, "location": "Floor 2"})
    assert r.status_code == 201
    room = r.json()
    assert isinstance(room["id"], int)
    assert room["name"] == "Test Room"
    assert room["capacity"] == 6
    assert room["location"] == "Floor 2"


def test_create_room_without_location(client):
    # location is optional
    r = client.post("/rooms", json={"name": "Test Room", "capacity": 4})
    assert r.status_code == 201
    assert r.json()["location"] is None


def test_duplicate_room_name_returns_409(client):
    body = {"name": "Test Room", "capacity": 6}
    assert client.post("/rooms", json=body).status_code == 201
    assert client.post("/rooms", json=body).status_code == 409


def test_create_room_missing_fields_returns_422(client):
    assert client.post("/rooms", json={"capacity": 6}).status_code == 422       # no name
    assert client.post("/rooms", json={"name": "Test Room"}).status_code == 422  # no capacity


def test_created_room_shows_up_in_list(client):
    created = client.post("/rooms", json={"name": "Test Room", "capacity": 6}).json()

    r = client.get("/rooms")
    assert r.status_code == 200
    rooms = r.json()
    assert isinstance(rooms, list)
    assert created["id"] in [room["id"] for room in rooms]


def test_get_room_by_id(client):
    created = client.post("/rooms", json={"name": "Test Room", "capacity": 6}).json()

    r = client.get(f"/rooms/{created['id']}")
    assert r.status_code == 200
    assert r.json() == created


def test_get_unknown_room_returns_404(client):
    r = client.get("/rooms/999")
    assert r.status_code == 404
    assert r.json()["detail"] == "Room not found"


def test_default_rooms_are_seeded(client):
    names = [room["name"] for room in client.get("/rooms").json()]
    assert {"Room A", "Room B", "Room C"} <= set(names)


# ---------- Slots ----------

def _create_room(client):
    return client.post("/rooms", json={"name": "Test Room", "capacity": 6}).json()


def _first_slot(client, date="2026-12-10"):
    room = _create_room(client)
    return client.get(f"/rooms/{room['id']}/slots", params={"date": date}).json()[0]


def test_slots_are_generated_for_a_day(client):
    room = _create_room(client)

    r = client.get(f"/rooms/{room['id']}/slots", params={"date": "2026-12-10"})
    assert r.status_code == 200
    slots = r.json()
    assert len(slots) == 10  # 08:00-18:00, one hour each
    assert slots[0] == {"id": slots[0]["id"], "room_id": room["id"], "date": "2026-12-10",
                        "start_time": "08:00", "end_time": "09:00", "reserved": False}
    assert slots[1]["start_time"] == "09:00"  # two-digit hours
    assert slots[-1]["start_time"] == "17:00"
    assert slots[-1]["end_time"] == "18:00"


def test_slots_are_only_generated_once(client):
    room = _create_room(client)
    url = f"/rooms/{room['id']}/slots"

    first = [s["id"] for s in client.get(url, params={"date": "2026-12-10"}).json()]
    second = [s["id"] for s in client.get(url, params={"date": "2026-12-10"}).json()]
    assert first == second


def test_different_days_get_different_slots(client):
    room = _create_room(client)
    url = f"/rooms/{room['id']}/slots"

    day1 = {s["id"] for s in client.get(url, params={"date": "2026-12-10"}).json()}
    day2 = {s["id"] for s in client.get(url, params={"date": "2026-12-11"}).json()}
    assert day1.isdisjoint(day2)


def test_slots_for_unknown_room_returns_404(client):
    r = client.get("/rooms/999/slots", params={"date": "2026-12-10"})
    assert r.status_code == 404
    assert r.json()["detail"] == "Room not found"


def test_slots_with_bad_or_missing_date_returns_422(client):
    room = _create_room(client)
    url = f"/rooms/{room['id']}/slots"
    assert client.get(url, params={"date": "not-a-date"}).status_code == 422
    assert client.get(url).status_code == 422


def test_reserve_then_reserve_again_returns_409(client):
    slot = _first_slot(client)

    r = client.put(f"/slots/{slot['id']}/reserve")
    assert r.status_code == 200
    assert r.json() == {**slot, "reserved": True}

    r = client.put(f"/slots/{slot['id']}/reserve")
    assert r.status_code == 409
    assert r.json()["detail"] == "Slot not available"


def test_reserved_slot_shows_as_reserved_in_list(client):
    room = _create_room(client)
    url = f"/rooms/{room['id']}/slots"
    slot = client.get(url, params={"date": "2026-12-10"}).json()[0]

    client.put(f"/slots/{slot['id']}/reserve")
    slots = client.get(url, params={"date": "2026-12-10"}).json()
    assert slots[0]["reserved"] is True
    assert slots[1]["reserved"] is False


def test_release_then_reserve_again(client):
    slot = _first_slot(client)
    client.put(f"/slots/{slot['id']}/reserve")

    r = client.put(f"/slots/{slot['id']}/release")
    assert r.status_code == 200
    assert r.json()["reserved"] is False

    assert client.put(f"/slots/{slot['id']}/reserve").status_code == 200


def test_release_free_slot_returns_200(client):
    slot = _first_slot(client)
    r = client.put(f"/slots/{slot['id']}/release")
    assert r.status_code == 200
    assert r.json()["reserved"] is False


def test_unknown_slot_returns_404(client):
    r = client.put("/slots/999/reserve")
    assert r.status_code == 404
    assert r.json()["detail"] == "Slot not found"
    assert client.put("/slots/999/release").status_code == 404
