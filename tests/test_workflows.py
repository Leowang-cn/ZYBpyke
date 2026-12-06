import sqlite3

import pytest
from werkzeug.security import generate_password_hash

import db
from app import create_app


RECORDING = {
    "name": "录制",
    "sort": 10,
    "duration_hours": 3,
    "needs_room": True,
    "primary_skill_id": 1,
    "participant_skill_ids": [2],
}
EDITING = {
    "name": "剪辑",
    "sort": 20,
    "duration_hours": 2,
    "needs_room": False,
    "primary_skill_id": 3,
    "participant_skill_ids": [],
}


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "DATABASE_PATH": tmp_path / "workflows.sqlite",
        "SECRET_KEY": "workflow-test-key",
        "TESTING": True,
    })
    password_hash = generate_password_hash("test-password")
    with app.app_context(), db.tx() as conn:
        conn.executemany(
            "INSERT INTO member (username, password_hash, role, created_at) VALUES (?, ?, ?, 0)",
            [("admin", password_hash, "admin"), ("viewer", password_hash, "member")],
        )
        conn.executemany(
            "INSERT INTO skill (name) VALUES (?)", [("摄像",), ("导演",), ("剪辑",)]
        )
        conn.execute("INSERT INTO subject (name) VALUES ('数学')")
        conn.execute(
            "INSERT INTO course (subject_id, title, created_at, updated_at) VALUES (1, '数学课', 0, 0)"
        )
    return app


def signed_in(app, username):
    client = app.test_client()
    response = client.post(
        "/api/login", json={"username": username, "password": "test-password"}
    )
    assert response.status_code == 200
    return client, {"X-CSRF-Token": response.json["csrf_token"]}


@pytest.fixture
def admin(app):
    return signed_in(app, "admin")


def create_workflow(client, headers):
    response = client.post("/api/workflows", json={"name": "录制与剪辑"}, headers=headers)
    assert response.status_code == 201
    return response.json["workflow"]["id"]


def add_step(client, headers, workflow_url, data):
    response = client.post(workflow_url + "/steps", json=data, headers=headers)
    assert response.status_code == 201
    return response.json["step"]["id"]


def bind_workflow(app, workflow_id):
    with app.app_context(), db.tx() as conn:
        return conn.execute(
            "INSERT INTO segment_type (subject_id, name, workflow_id) VALUES (1, '录制段', ?)",
            (workflow_id,),
        ).lastrowid


def test_workflow_configuration_and_order(admin):
    client, headers = admin
    workflow_id = create_workflow(client, headers)
    workflow_url = f"/api/workflows/{workflow_id}"

    editing_id = add_step(client, headers, workflow_url, EDITING)
    recording_id = add_step(client, headers, workflow_url, RECORDING)
    duplicate = client.post(workflow_url + "/steps", json=RECORDING, headers=headers)
    assert duplicate.status_code == 409

    response = client.patch(workflow_url, json={"name": "课程制作"}, headers=headers)
    assert response.status_code == 200
    listing = client.get("/api/workflows?page=1").json
    assert listing["page"] == 1
    assert listing["has_more"] is False
    assert listing["workflows"][0]["name"] == "课程制作"

    details = client.get(workflow_url).json["workflow"]
    assert details["locked"] is False
    assert [step["id"] for step in details["steps"]] == [recording_id, editing_id]
    assert details["steps"][0]["primary_skill_id"] == 1
    assert details["steps"][0]["participant_skill_ids"] == [2]
    assert details["steps"][0]["needs_room"] is True

    step = client.patch(
        f"/api/workflow-steps/{recording_id}",
        json={"duration_hours": 4, "primary_skill_id": 2, "participant_skill_ids": [1]},
        headers=headers,
    ).json["step"]
    assert (step["duration_hours"], step["primary_skill_id"], step["participant_skill_ids"]) == (
        4, 2, [1]
    )
    moved = client.patch(
        f"/api/workflow-steps/{editing_id}", json={"sort": 5}, headers=headers
    )
    assert moved.status_code == 200
    steps = client.get(workflow_url).json["workflow"]["steps"]
    assert [step["id"] for step in steps] == [editing_id, recording_id]
    assert client.delete(f"/api/workflow-steps/{editing_id}", headers=headers).status_code == 204
    assert [step["id"] for step in client.get(workflow_url).json["workflow"]["steps"]] == [recording_id]


@pytest.mark.parametrize("changes", [
    {"primary_skill_id": None},
    {"primary_skill_id": 999},
    {"participant_skill_ids": [1]},
    {"participant_skill_ids": [999]},
    {"duration_hours": -1},
    {"needs_room": 1},
])
def test_invalid_step_leaves_workflow_unchanged(admin, changes):
    client, headers = admin
    workflow_url = f"/api/workflows/{create_workflow(client, headers)}"
    response = client.post(workflow_url + "/steps", json={**RECORDING, **changes}, headers=headers)
    assert response.status_code == 400
    assert client.get(workflow_url).json["workflow"]["steps"] == []


def test_first_segment_creates_tasks_and_locks_workflow(app, admin):
    client, headers = admin
    workflow_id = create_workflow(client, headers)
    workflow_url = f"/api/workflows/{workflow_id}"
    segment_type_id = bind_workflow(app, workflow_id)
    recording_id = add_step(client, headers, workflow_url, RECORDING)
    editing_id = add_step(client, headers, workflow_url, EDITING)
    assert client.get(workflow_url).json["workflow"]["locked"] is False

    body = {"course_id": 1, "segment_type_id": segment_type_id, "title": "第一段"}
    created = client.post("/api/segments", json=body, headers=headers)
    assert created.status_code == 201
    segment_id = created.json["segment"]["id"]
    assert client.get(workflow_url).json["workflow"]["locked"] is True

    blocked_writes = [
        ("PATCH", workflow_url, {"name": "改名"}),
        ("POST", workflow_url + "/steps", {**EDITING, "sort": 30}),
        ("PATCH", f"/api/workflow-steps/{recording_id}", {"name": "补录"}),
        ("DELETE", f"/api/workflow-steps/{recording_id}", None),
    ]
    for method, url, data in blocked_writes:
        response = client.open(url, method=method, json=data, headers=headers)
        assert response.status_code == 409

    later = client.post("/api/segments", json={**body, "title": "第二段"}, headers=headers)
    assert later.status_code == 201
    with app.app_context():
        conn = db.get_db()
        for current_id in (segment_id, later.json["segment"]["id"]):
            tasks = conn.execute(
                "SELECT step_id, name, duration_hours, status, plan_start_at, plan_end_at "
                "FROM task WHERE segment_id = ? ORDER BY sort",
                (current_id,),
            ).fetchall()
            assert [tuple(task) for task in tasks] == [
                (recording_id, "录制", 3, "pending", None, None),
                (editing_id, "剪辑", 2, "pending", None, None),
            ]
        audit = conn.execute(
            "SELECT actor_id FROM audit_log "
            "WHERE entity = 'workflow' AND entity_id = ? AND action = 'lock'",
            (workflow_id,),
        ).fetchall()
        assert [row["actor_id"] for row in audit] == [1]


def test_empty_workflow_cannot_be_locked_by_segment_creation(app, admin):
    client, headers = admin
    workflow_id = create_workflow(client, headers)
    segment_type_id = bind_workflow(app, workflow_id)
    rejected = client.post(
        "/api/segments",
        json={"course_id": 1, "segment_type_id": segment_type_id, "title": "第一段"},
        headers=headers,
    )
    assert rejected.status_code == 409
    assert client.get(f"/api/workflows/{workflow_id}").json["workflow"]["locked"] is False
    with app.app_context():
        conn = db.get_db()
        assert conn.execute("SELECT COUNT(*) FROM segment").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0


def test_segment_creation_rolls_back_after_task_insert_failure(app, admin):
    client, headers = admin
    workflow_id = create_workflow(client, headers)
    workflow_url = f"/api/workflows/{workflow_id}"
    segment_type_id = bind_workflow(app, workflow_id)
    add_step(client, headers, workflow_url, RECORDING)
    add_step(client, headers, workflow_url, EDITING)
    with app.app_context(), db.tx() as conn:
        conn.execute(
            """
            CREATE TRIGGER reject_second_task
            BEFORE INSERT ON task
            WHEN NEW.sort = 20
            BEGIN
                SELECT RAISE(ABORT, 'test task insert failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="test task insert failure"):
        client.post(
            "/api/segments",
            json={"course_id": 1, "segment_type_id": segment_type_id, "title": "第一段"},
            headers=headers,
        )

    assert client.get(workflow_url).json["workflow"]["locked"] is False
    with app.app_context():
        conn = db.get_db()
        assert conn.execute("SELECT COUNT(*) FROM segment").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0


def test_members_can_view_but_cannot_manage_workflows(app, admin):
    admin_client, admin_headers = admin
    workflow_id = create_workflow(admin_client, admin_headers)
    workflow_url = f"/api/workflows/{workflow_id}"
    segment_type_id = bind_workflow(app, workflow_id)
    step_id = add_step(admin_client, admin_headers, workflow_url, RECORDING)
    anonymous = app.test_client()
    assert anonymous.get("/api/workflows").status_code == 401
    assert anonymous.get(workflow_url).status_code == 401

    client, headers = signed_in(app, "viewer")
    assert client.get("/api/workflows").status_code == 200
    assert client.get(workflow_url).status_code == 200
    writes = [
        ("POST", "/api/workflows", {"name": "成员创建"}),
        ("PATCH", workflow_url, {"name": "成员改名"}),
        ("POST", workflow_url + "/steps", EDITING),
        ("PATCH", f"/api/workflow-steps/{step_id}", {"name": "成员改环节"}),
        ("DELETE", f"/api/workflow-steps/{step_id}", None),
        ("POST", "/api/segments", {
            "course_id": 1, "segment_type_id": segment_type_id, "title": "成员建段",
        }),
    ]
    for method, url, data in writes:
        assert client.open(url, method=method, json=data, headers=headers).status_code == 403
