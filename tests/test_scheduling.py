from datetime import date, datetime

import pytest
from werkzeug.security import generate_password_hash

import db
from app import create_app
from services.scheduling import WorkCalendar


def dt(value):
    return datetime.fromisoformat(value)


@pytest.fixture
def setup(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "schedule-tests",
        "DATABASE_PATH": tmp_path / "schedule.sqlite",
    })
    with app.app_context(), db.tx() as conn:
        password = generate_password_hash("local-scheduling-test")
        conn.executemany(
            "INSERT INTO member (username, password_hash, role, created_at) VALUES (?, ?, ?, 0)",
            [("admin", password, "admin"), ("reader", password, "member")],
        )
        conn.execute("INSERT INTO subject (name) VALUES ('数学')")
        conn.execute("INSERT INTO skill (name) VALUES ('摄像')")
        conn.execute("INSERT INTO workflow (name, created_at) VALUES ('制作流程', 0)")
        conn.executemany(
            "INSERT INTO workflow_step (workflow_id, sort, name, duration_hours) VALUES (1, ?, ?, ?)",
            [(10, "录制", 3), (20, "剪辑", 1), (30, "审核", 1)],
        )
        conn.executemany(
            "INSERT INTO workflow_step_skill (step_id, skill_id, role) VALUES (?, 1, 'primary')",
            [(1,), (2,), (3,)],
        )
        conn.execute("INSERT INTO segment_type (subject_id, name, workflow_id) VALUES (1, '站播', 1)")
        conn.execute(
            "INSERT INTO course (subject_id, title, launch_date, created_at, updated_at) "
            "VALUES (1, '数学课', '2026-12-20', 0, 0)"
        )
    client = app.test_client()
    headers = login(client, "admin")
    response = client.post("/api/segments/batch", headers=headers, json={
        "course_id": 1, "segment_type_id": 1, "title": "站播段", "count": 2,
    })
    assert response.status_code == 201
    return app, client, headers


def login(client, username):
    response = client.post("/api/login", json={
        "username": username, "password": "local-scheduling-test",
    })
    return {"X-CSRF-Token": response.json["csrf_token"]}


def test_working_windows_and_calendar_overrides(setup):
    app, _, _ = setup
    with app.app_context(), db.tx() as conn:
        conn.executemany("INSERT INTO day_capacity (date, hours) VALUES (?, ?)", [
            ("2026-12-07", 0), ("2026-12-08", 4), ("2026-12-12", 8),
        ])
        calendar = WorkCalendar.from_db(conn)
    assert list(calendar.work_windows(date(2026, 12, 8))) == [
        (dt("2026-12-08 09:00"), dt("2026-12-08 12:00")),
        (dt("2026-12-08 13:00"), dt("2026-12-08 14:00")),
    ]
    start, end, slices = calendar.advance(dt("2026-12-04 17:00"), 5)
    assert start == dt("2026-12-04 17:00")
    assert end == dt("2026-12-08 14:00")
    assert len(slices) == 3
    assert calendar.advance(dt("2026-12-08 12:00"), 0)[:2] == (
        dt("2026-12-08 13:00"), dt("2026-12-08 14:00"),
    )
    assert calendar.advance(dt("2026-12-12 09:00"), 1)[1] == dt("2026-12-12 10:00")


def task_times(client, segment_id):
    return [
        (row["id"], row["plan_start_at"], row["plan_end_at"])
        for row in client.get(f"/api/tasks?segment_id={segment_id}").json["tasks"]
    ]


def test_segment_schedule_starts_from_middle_and_persists_slices(setup):
    app, client, headers = setup
    rejected = client.post("/api/schedule/task", headers=headers, json={
        "task_id": 2, "start": "2026-12-07 12:00",
    })
    assert rejected.status_code == 409
    assert (rejected.json["blocker_task_id"], rejected.json["blocker_task_name"]) == (1, "录制")
    result = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-04 17:00",
    })
    assert result.status_code == 200
    assert task_times(client, 1) == [
        (1, "2026-12-04 17:00", "2026-12-07 11:00"),
        (2, "2026-12-07 11:00", "2026-12-07 12:00"),
        (3, "2026-12-07 13:00", "2026-12-07 14:00"),
    ]
    invalid = client.post("/api/schedule/task", headers=headers, json={
        "task_id": 2, "start": "2026-12-07 10:00",
    })
    assert invalid.status_code == 409
    changed = client.post("/api/schedule/task", headers=headers, json={
        "task_id": 2, "start": "2026-12-07 12:00",
    })
    assert changed.status_code == 200
    assert task_times(client, 1) == [
        (1, "2026-12-04 17:00", "2026-12-07 11:00"),
        (2, "2026-12-07 13:00", "2026-12-07 14:00"),
        (3, "2026-12-07 14:00", "2026-12-07 15:00"),
    ]
    with app.app_context():
        spans = db.get_db().execute(
            "SELECT work_date, start_at, end_at FROM task_plan_slice "
            "WHERE task_id = 1 ORDER BY start_at"
        ).fetchall()
    assert [tuple(span) for span in spans] == [
        ("2026-12-04", "2026-12-04 17:00", "2026-12-04 18:00"),
        ("2026-12-07", "2026-12-07 09:00", "2026-12-07 11:00"),
    ]


def test_parallel_temporary_steps_and_duration_edit(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        conn.executemany(
            """
            INSERT INTO task (course_id, segment_id, step_id, parent_id, name,
                              duration_hours, is_temp, created_at, updated_at)
            VALUES (1, 1, 1, 1, ?, ?, 1, 0, 0)
            """,
            [("补录", 1), ("补拍", 2)],
        )
    response = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    })
    assert response.status_code == 200
    assert task_times(client, 1) == [
        (1, "2026-12-07 09:00", "2026-12-07 12:00"),
        (7, "2026-12-07 13:00", "2026-12-07 14:00"),
        (8, "2026-12-07 13:00", "2026-12-07 15:00"),
        (2, "2026-12-07 15:00", "2026-12-07 16:00"),
        (3, "2026-12-07 16:00", "2026-12-07 17:00"),
    ]
    changed = client.patch("/api/tasks/2", headers=headers, json={"duration_hours": 2})
    assert changed.status_code == 200
    assert task_times(client, 1)[-1] == (3, "2026-12-07 17:00", "2026-12-07 18:00")


def test_batch_order_step_identity_and_rollback(setup):
    _, client, headers = setup
    endpoint = "/api/tasks/batch/schedule"
    assert client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    }).status_code == 200
    prior = task_times(client, 1)
    failed = client.post(endpoint, headers=headers, json={
        "task_ids": [2, 5], "start": "2026-12-07 14:00",
    })
    assert failed.status_code == 409
    assert failed.json["batch_task_id"] == 5
    assert failed.json["blocker_task_id"] == 4
    assert task_times(client, 1) == prior
    assert client.post(endpoint, headers=headers, json={
        "task_ids": [1, 5], "start": "2026-12-07 09:00",
    }).status_code == 400
    result = client.post(endpoint, headers=headers, json={
        "task_ids": [4, 1], "start": "2026-12-07 09:00",
    })
    assert result.status_code == 200
    assert task_times(client, 2)[0] == (4, "2026-12-07 09:00", "2026-12-07 12:00")
    assert task_times(client, 1)[0] == (1, "2026-12-07 13:00", "2026-12-07 16:00")


def test_schedule_writes_require_admin_and_whole_hour_input(setup):
    app, client, headers = setup
    reader = app.test_client()
    reader_headers = login(reader, "reader")
    payload = {"segment_id": 1, "start": "2026-12-07 09:00"}
    assert reader.post("/api/schedule/segment", headers=reader_headers, json=payload).status_code == 403
    assert client.post("/api/schedule/segment", json=payload).status_code == 403
    invalid = client.post("/api/schedule/segment", headers=headers, json={
        **payload, "start": "2026-12-07 09:30",
    })
    assert invalid.status_code == 400


def test_schedule_returns_conflict_when_no_work_time_is_available(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        conn.executemany("INSERT INTO setting (key, value) VALUES (?, '0')", [
            ("weekday_hours",), ("weekend_hours",),
        ])
    response = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    })
    assert response.status_code == 409
    assert task_times(client, 1) == [(1, None, None), (2, None, None), (3, None, None)]
