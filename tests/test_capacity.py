from datetime import date

import db
from services.capacity import capacity_report
from test_scheduling import login, setup


DAY = "2026-12-07"
DAY_QUERY = f"from={DAY}&to={DAY}"


def _schedule(client, headers, segment_id, start):
    result = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": segment_id, "start": start,
    })
    assert result.status_code == 200, result.json


def _resources(app):
    with app.app_context(), db.tx() as conn:
        conn.execute("INSERT INTO skill (name) VALUES ('导演')")
        conn.execute("INSERT INTO workflow_step_skill (step_id, skill_id, role) VALUES (1, 2, 'participant')")
        conn.execute("UPDATE workflow_step SET needs_room = 1 WHERE id = 1")
        conn.executemany(
            "INSERT INTO resource (name, kind, created_at) VALUES (?, ?, 0)",
            [("棚一", "equipment"), ("人员一", "person")],
        )
        conn.executemany("INSERT INTO resource_skill VALUES (2, ?)", [(1,), (2,)])


def _assign(client, headers, task_id, **fields):
    return client.patch(f"/api/tasks/{task_id}", headers=headers, json=fields)


def _day(client, resource_id, query=DAY_QUERY):
    result = client.get(f"/api/capacity?resource_id={resource_id}&{query}")
    assert result.status_code == 200, result.json
    return result.json["days"][0]


def test_capacity_overlap_dedup_and_completed_exclusion(setup):
    app, client, headers = setup
    _resources(app)
    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE task SET duration_hours = 5 WHERE step_id = 1")
    for segment_id, task_id in [(1, 1), (2, 4)]:
        result = _assign(client, headers, task_id, room_id=1, assignees=[
            {"skill_id": 1, "resource_id": 2}, {"skill_id": 2, "resource_id": 2},
        ])
        assert result.status_code == 200, result.json
        _schedule(client, headers, segment_id, f"{DAY} 09:00")

    for resource_id in (1, 2):
        day = _day(client, resource_id)
        assert (day["load"], day["capacity"], day["overload"]) == (10, 8, 2)
        assert day["overlaps"] == [[1, 4]]
        assert day["tasks"][0]["slices"] == [
            {"start": f"{DAY} 09:00", "end": f"{DAY} 12:00"},
            {"start": f"{DAY} 13:00", "end": f"{DAY} 15:00"},
        ]
    detail = client.get("/api/tasks/1").json
    assert detail["task"]["overload"] and detail["task"]["overlap"]
    assert [item["resource_id"] for item in detail["capacity"]] == [1, 2]

    _schedule(client, headers, 2, f"{DAY} 15:00")
    day = _day(client, 1)
    assert day["load"] == 8
    assert day["overload"] == 0
    assert day["overlaps"] == []
    assert _day(client, 1, "from=2026-12-08&to=2026-12-08")["load"] == 2

    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE task SET status = 'done' WHERE id = 4")
    assert [task["id"] for task in _day(client, 1)["tasks"]] == [1]


def test_global_calendar_change_retains_old_slices_and_marks_unassigned_tasks(setup):
    app, client, headers = setup
    _resources(app)
    assert _assign(client, headers, 1, room_id=1).status_code == 200
    _schedule(client, headers, 1, f"{DAY} 09:00")
    before = client.get("/api/tasks/1").json["task"]
    override_url = "/api/calendar/resources/1"

    def override(path, hours):
        return client.put(path, headers=headers, json={"date": DAY, "hours": hours})

    assert override(override_url, 2).status_code == 200
    assert (_day(client, 1)["capacity"], _day(client, 1)["overload"]) == (2, 1)
    assert client.get("/api/tasks/1").json["needs_reschedule_dates"] == []
    assert override(override_url, None).status_code == 200

    global_url = "/api/calendar/days"
    assert override(global_url, 4).status_code == 200
    days = client.get(f"{global_url}?{DAY_QUERY}").json
    assert days["days"][0]["windows"] == [
        {"start": "09:00", "end": "12:00"}, {"start": "13:00", "end": "14:00"},
    ]
    assert [item["id"] for item in days["needs_reschedule_tasks"]] == [3]

    assert override(global_url, 0).status_code == 200
    days = client.get(f"{global_url}?{DAY_QUERY}").json
    assert [item["id"] for item in days["needs_reschedule_tasks"]] == [1, 2, 3]
    day = _day(client, 1)
    assert (day["load"], day["capacity"], day["needs_reschedule_task_ids"]) == (3, 0, [1])
    detail = client.get("/api/tasks/1").json
    assert detail["task"]["plan_start_at"] == before["plan_start_at"]
    assert detail["task"]["plan_end_at"] == before["plan_end_at"]
    assert detail["needs_reschedule_dates"] == [DAY]
    assert client.get("/api/tasks/2").json["needs_reschedule_dates"] == [DAY]

    _schedule(client, headers, 1, f"{DAY} 09:00")
    assert not client.get(f"{global_url}?{DAY_QUERY}").json["needs_reschedule_tasks"]
    assert _day(client, 1)["load"] == 0
    with app.app_context(), db.read() as conn:
        assert capacity_report(conn, date(2026, 12, 8), date(2026, 12, 8), 1)["days"][0]["load"] == 3


def test_bulk_holidays_zero_capacity_and_skip_new_work(setup):
    app, client, headers = setup
    _resources(app)
    assert _assign(client, headers, 1, room_id=1).status_code == 200
    _schedule(client, headers, 1, f"{DAY} 09:00")
    assert client.put("/api/calendar/resources/1", headers=headers, json={
        "date": DAY, "hours": 8,
    }).status_code == 200
    assert client.put("/api/calendar/days", headers=headers, json={
        "date": DAY, "hours": 7, "note": "保留的备注",
    }).status_code == 200

    endpoint = "/api/calendar/holidays"
    ranges = [
        {"from": DAY, "to": "2026-12-08"},
        {"from": "2026-12-08", "to": "2026-12-08"},
        {"from": "2026-12-10", "to": "2026-12-10"},
    ]
    reader = app.test_client()
    assert reader.put(endpoint, headers=login(reader, "reader"), json={"ranges": ranges}).status_code == 403
    assert client.put(endpoint, headers=headers, json={
        "ranges": [*ranges, {"from": "2026-12-32", "to": "2026-12-32"}],
    }).status_code == 400
    assert _day(client, 1)["capacity"] == 7
    for _ in range(2):
        assert client.put(endpoint, headers=headers, json={"ranges": ranges}).json == {"count": 3}

    calendar = client.get(f"/api/calendar/days?from={DAY}&to=2026-12-10").json
    assert [day["hours"] for day in calendar["days"]] == [0, 0, 8, 0]
    assert calendar["days"][0]["note"] == "保留的备注"
    day = _day(client, 1)
    assert (day["capacity"], day["needs_reschedule_task_ids"]) == (0, [1])
    _schedule(client, headers, 1, f"{DAY} 09:00")
    assert client.get("/api/tasks/1").json["task"]["plan_start_at"] == "2026-12-09 09:00"


def test_calendar_settings_checks_permissions_and_window_order(setup):
    app, client, headers = setup
    _resources(app)
    _schedule(client, headers, 1, f"{DAY} 09:00")

    assert client.patch("/api/settings", headers=headers, json={"work_start": "13:00"}).status_code == 400
    response = client.patch("/api/settings", headers=headers, json={"work_start": "10:00"})
    assert response.json["settings"]["work_start"] == "10:00"
    assert client.get("/api/tasks/1").json["needs_reschedule_dates"] == [DAY]

    response = _assign(client, headers, 1, room_id=1, assignees=[{"skill_id": 1, "resource_id": 1}])
    assert response.status_code == 400
    assert client.get("/api/tasks/1").json["task"]["room_id"] is None

    reader_headers = login(client, "reader")
    assert client.get("/api/settings").status_code == 403
    assert client.get(f"/api/calendar/days?{DAY_QUERY}").status_code == 200
    assert client.get(f"/api/capacity?{DAY_QUERY}&resource_id=1").status_code == 200
    assert client.get("/api/tasks/1").status_code == 200
    assert client.patch("/api/settings", headers=reader_headers, json={"weekend_hours": 4}).status_code == 403
    assert client.put("/api/calendar/days", headers=reader_headers, json={"date": DAY, "hours": 0}).status_code == 403
    assert _assign(client, reader_headers, 1, room_id=1).status_code == 403
