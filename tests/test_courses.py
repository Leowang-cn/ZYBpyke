import sqlite3

import pytest
from werkzeug.security import generate_password_hash

import db
from app import create_app


@pytest.fixture
def setup(tmp_path):
    app = create_app({
        "TESTING": True,
        "DATABASE_PATH": tmp_path / "courses.sqlite",
        "SECRET_KEY": "course-tests",
    })
    password_hash = generate_password_hash("local-course-test")
    with app.app_context(), db.tx() as conn:
        conn.executemany(
            """
            INSERT INTO member (username, password_hash, role, created_at)
            VALUES (?, ?, ?, 0)
            """,
            [("admin", password_hash, "admin"), ("reader", password_hash, "member")],
        )
        conn.executemany("INSERT INTO subject (name) VALUES (?)", [("数学",), ("英语",)])
        conn.execute("INSERT INTO skill (name) VALUES ('摄像')")
    client = app.test_client()
    auth = client.post("/api/login", json={"username": "admin", "password": "local-course-test"})
    return app, client, {"X-CSRF-Token": auth.json["csrf_token"]}


def make_course(client, headers):
    response = client.post("/api/courses", headers=headers, json={
        "subject_id": 1, "title": "数学课", "launch_date": "2026-12-20",
    })
    assert response.status_code == 201
    return response.json["course"]["id"]


def test_course_batch_atomic_and_filtered(setup):
    app, client, headers = setup
    payload = {"subject_id": 2, "title": "英语课", "launch_date": "2026-12-20", "count": 3}
    with app.app_context(), db.tx() as conn:
        conn.execute("""
            CREATE TRIGGER fail_course_test BEFORE INSERT ON course
            WHEN NEW.title = '英语课 2'
            BEGIN SELECT RAISE(ABORT, 'test rollback'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        client.post("/api/courses/batch", headers=headers, json=payload)
    assert client.get("/api/courses").json["courses"] == []
    with app.app_context(), db.tx() as conn:
        conn.execute("DROP TRIGGER fail_course_test")

    created = client.post("/api/courses/batch", headers=headers, json=payload)
    assert created.status_code == 201
    assert [row["title"] for row in created.json["courses"]] == ["英语课 1", "英语课 2", "英语课 3"]
    invalid = client.post("/api/courses/batch", headers=headers, json=payload | {
        "launch_date": "2026-02-30",
    })
    assert invalid.status_code == 400
    assert client.get("/api/courses?subject_id=1").json["courses"] == []
    assert len(client.get("/api/courses?subject_id=2").json["courses"]) == 3


def test_course_edit_permissions_and_delete_audit(setup):
    app, client, headers = setup
    course_id = make_course(client, headers)
    course_url = f"/api/courses/{course_id}"
    with app.app_context(), db.tx() as conn:
        conn.execute("INSERT INTO workflow (name, created_at) VALUES ('流程', 0)")
        conn.execute("INSERT INTO segment_type (subject_id, name, workflow_id) VALUES (1, '录制段', 1)")
        conn.execute(
            "INSERT INTO segment (course_id, segment_type_id, title, created_at) VALUES (?, 1, '段', 0)",
            (course_id,),
        )
        conn.execute(
            "INSERT INTO attachment (owner_type, owner_id, kind, created_at) VALUES ('course', ?, 'link', 0)",
            (course_id,),
        )

    member = app.test_client()
    login = member.post("/api/login", json={"username": "reader", "password": "local-course-test"})
    member_headers = {"X-CSRF-Token": login.json["csrf_token"]}
    assert member.get(course_url).status_code == 200
    assert member.patch(course_url, headers=member_headers, json={"title": "新课"}).status_code == 403
    assert member.delete(course_url, headers=member_headers).status_code == 403
    assert client.patch(course_url, headers=headers, json={"subject_id": 2}).status_code == 409
    saved = client.patch(course_url, headers=headers, json={"title": "新课", "notes": "备注"})
    assert saved.json["course"]["title"] == "新课"
    assert client.delete(course_url, headers=headers).status_code == 204
    assert client.get(course_url).status_code == 404
    with app.app_context():
        conn = db.get_db()
        assert conn.execute("SELECT COUNT(*) FROM segment").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM attachment").fetchone()[0] == 0
        audit = conn.execute("SELECT entity, entity_id, action, actor_id FROM audit_log").fetchone()
        assert tuple(audit) == ("course", course_id, "delete", 1)


def test_segment_batch_rolls_back_then_exposes_unscheduled_tasks(setup):
    app, client, headers = setup
    course_id = make_course(client, headers)
    workflow = client.post("/api/workflows", headers=headers, json={"name": "录制流程"})
    workflow_id = workflow.json["workflow"]["id"]
    assert client.post(f"/api/workflows/{workflow_id}/steps", headers=headers, json={
        "name": "录制", "primary_skill_id": 1, "duration_hours": 3,
    }).status_code == 201
    segment_type = client.post("/api/segment-types", headers=headers, json={
        "subject_id": 1, "name": "站播", "workflow_id": workflow_id,
    })
    payload = {
        "course_id": course_id, "segment_type_id": segment_type.json["segment_type"]["id"],
        "title": "站播段", "count": 2,
    }
    with app.app_context(), db.tx() as conn:
        conn.execute("""
            CREATE TRIGGER fail_segment_batch BEFORE INSERT ON segment
            WHEN NEW.title = '站播段 2'
            BEGIN SELECT RAISE(ABORT, 'test rollback'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        client.post("/api/segments/batch", headers=headers, json=payload)
    assert client.get(f"/api/segments?course_id={course_id}").json["segments"] == []
    assert client.get(f"/api/workflows/{workflow_id}").json["workflow"]["locked"] is False
    with app.app_context(), db.tx() as conn:
        assert conn.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
        conn.execute("DROP TRIGGER fail_segment_batch")

    created = client.post("/api/segments/batch", headers=headers, json=payload)
    assert created.status_code == 201
    assert [row["title"] for row in created.json["segments"]] == ["站播段 1", "站播段 2"]
    tasks = client.get(f"/api/tasks?course_id={course_id}&unscheduled=1").json["tasks"]
    assert [(task["name"], task["status"], task["primary_skill_name"]) for task in tasks] == [
        ("录制", "pending", "摄像"), ("录制", "pending", "摄像"),
    ]
    assert client.get(f"/api/workflows/{workflow_id}").json["workflow"]["locked"] is True


def test_segment_batch_across_courses_validates_then_creates_atomically(setup):
    app, client, headers = setup
    first_course = make_course(client, headers)
    second_course = make_course(client, headers)
    other_course = client.post("/api/courses", headers=headers, json={
        "subject_id": 2, "title": "英语课", "launch_date": "2026-12-20",
    }).json["course"]["id"]
    workflow = client.post("/api/workflows", headers=headers, json={"name": "录制流程"})
    workflow_id = workflow.json["workflow"]["id"]
    assert client.post(f"/api/workflows/{workflow_id}/steps", headers=headers, json={
        "name": "录制", "primary_skill_id": 1, "duration_hours": 3,
    }).status_code == 201
    segment_type = client.post("/api/segment-types", headers=headers, json={
        "subject_id": 1, "name": "站播", "workflow_id": workflow_id,
    }).json["segment_type"]["id"]
    url = "/api/segments/batch"
    payload = {
        "course_ids": [second_course, first_course], "segment_type_id": segment_type,
        "title": "站播段", "notes": "准备录制", "count": 2,
    }

    for changes, status in (
        ({"course_ids": [first_course]}, 400),
        ({"course_ids": [first_course, first_course]}, 400),
        ({"course_id": first_course}, 400),
        ({"course_ids": [first_course, other_course]}, 400),
        ({"course_ids": [first_course, other_course + 1]}, 404),
        ({"count": 101}, 400),
    ):
        assert client.post(url, headers=headers, json=payload | changes).status_code == status
    member = app.test_client()
    login = member.post("/api/login", json={"username": "reader", "password": "local-course-test"})
    member_headers = {"X-CSRF-Token": login.json["csrf_token"]}
    assert member.post(url, headers=member_headers, json=payload).status_code == 403

    with app.app_context(), db.tx() as conn:
        conn.execute(f"""
            CREATE TRIGGER fail_multi_course_batch BEFORE INSERT ON segment
            WHEN NEW.course_id = {first_course}
            BEGIN SELECT RAISE(ABORT, 'test rollback'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        client.post(url, headers=headers, json=payload)
    assert client.get("/api/segments").json["segments"] == []
    assert client.get(f"/api/workflows/{workflow_id}").json["workflow"]["locked"] is False
    with app.app_context(), db.tx() as conn:
        assert conn.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 0
        conn.execute("DROP TRIGGER fail_multi_course_batch")

    created = client.post(url, headers=headers, json=payload)
    assert created.status_code == 201
    assert [(row["course_id"], row["title"], row["sort"], row["notes"])
            for row in created.json["segments"]] == [
        (course_id, f"站播段 {index + 1}", index, "准备录制")
        for course_id in (second_course, first_course) for index in range(2)
    ]
    for course_id in (first_course, second_course):
        tasks = client.get(f"/api/tasks?course_id={course_id}&unscheduled=1").json["tasks"]
        assert [(task["name"], task["status"]) for task in tasks] == [("录制", "pending")] * 2
    assert client.get(f"/api/workflows/{workflow_id}").json["workflow"]["locked"] is True
