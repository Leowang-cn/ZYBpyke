import json

import db
from test_scheduling import login, setup, task_times


def _status(client, headers, task_id, status, **fields):
    return client.post(
        f"/api/tasks/{task_id}/status", headers=headers, json={"status": status, **fields},
    )


def _complete(client, headers, task_id):
    for state in ("in_progress", "done"):
        response = _status(client, headers, task_id, state)
        assert response.status_code == 200, response.json


def _seed_temp(conn, task_id, name):
    return conn.execute(
        """
        INSERT INTO task (course_id, segment_id, step_id, parent_id, name,
                          duration_hours, is_temp, created_at, updated_at)
        SELECT course_id, segment_id, step_id, id, ?, 1, 1, 0, 0 FROM task WHERE id = ?
        """,
        (name, task_id),
    ).lastrowid


def test_transition_table_and_temporary_predecessors(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        child = _seed_temp(conn, 1, "补录")
        sibling = _seed_temp(conn, 1, "复听")

    assert _status(client, headers, 1, "done").status_code == 409
    first = _status(client, headers, 3, "in_progress")
    assert first.status_code == 409
    assert first.json["blocker_task_id"] == 1

    # Two temporary steps in the same group may proceed independently.
    assert _status(client, headers, sibling, "in_progress").status_code == 200
    assert _status(client, headers, 1, "in_progress").status_code == 200
    assert _status(client, headers, 1, "blocked").status_code == 200
    assert _status(client, headers, 1, "done").status_code == 409
    assert _status(client, headers, 1, "in_progress").status_code == 200
    assert _status(client, headers, 1, "done").status_code == 200

    result = _status(client, headers, 2, "in_progress")
    assert result.status_code == 409
    assert result.json["blocker_task_id"] == child
    assert result.json["blocker_task_name"] == "补录"
    _complete(client, headers, child)
    assert _status(client, headers, sibling, "done").status_code == 200
    assert _status(client, headers, 2, "in_progress").status_code == 200


def test_rework_rolls_back_later_main_and_temporary_tasks_with_history(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        first_child = _seed_temp(conn, 1, "补录")
        later_child = _seed_temp(conn, 2, "补剪")
        conn.execute("UPDATE task SET deliverable = '已交付' WHERE id IN (2, ?)", (later_child,))
    result = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    })
    assert result.status_code == 200
    original_plan = task_times(client, 1)

    for task_id in (1, first_child, 2, later_child):
        _complete(client, headers, task_id)
    assert _status(client, headers, 3, "in_progress").status_code == 200
    assert _status(client, headers, 3, "blocked").status_code == 200

    preview = _status(client, headers, first_child, "in_progress", preview=True)
    assert preview.status_code == 200
    assert [(item["id"], item["status"]) for item in preview.json["affected_tasks"]] == [
        (2, "done"), (later_child, "done"), (3, "blocked"),
    ]
    assert _status(client, headers, first_child, "in_progress").status_code == 409
    assert client.get(f"/api/tasks/{first_child}").json["task"]["status"] == "done"
    result = _status(
        client, headers, first_child, "in_progress", confirmation_token=preview.json["confirmation_token"],
    )
    assert result.status_code == 200
    assert task_times(client, 1) == original_plan
    assert client.get("/api/tasks/1").json["task"]["status"] == "done"

    for task_id in (2, later_child):
        detail = client.get(f"/api/tasks/{task_id}").json
        assert detail["task"]["status"] == "pending"
        assert detail["task"]["deliverable"] == "已交付"
        assert [entry["status"] for entry in detail["status_log"]] == ["pending", "done", "in_progress"]
        rollback_log = detail["status_log"][0]
        assert rollback_log["actor_id"] == 1
        assert rollback_log["actor_name"] == "admin"
        assert json.loads(rollback_log["note"]) == {
            "from_status": "done",
            "to_status": "pending",
            "trigger_task_id": first_child,
            "trigger_task_name": "补录",
            "reason": "rework",
        }

    assert _status(client, headers, first_child, "done").status_code == 200
    _complete(client, headers, 2)
    history = client.get("/api/tasks/2").json["status_log"]
    assert [entry["status"] for entry in history].count("done") == 2
    with app.app_context(), db.read() as conn:
        audits = conn.execute(
            "SELECT entity_id, actor_id, detail FROM audit_log WHERE action = 'rollback' ORDER BY id"
        ).fetchall()
        assert [row["entity_id"] for row in audits] == [2, later_child, 3]
        assert all(row["actor_id"] == 1 for row in audits)
        assert all(json.loads(row["detail"])["trigger_task_id"] == first_child for row in audits)


def test_status_confirmation_rejects_another_actor_and_newer_state_revision(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        conn.execute("""
            INSERT INTO resource (name, kind, member_id, created_at)
            VALUES ('摄像成员', 'person', 2, 0)
        """)
        conn.execute("""
            INSERT INTO task_assignee (task_id, skill_id, resource_id, role)
            VALUES (1, 1, 1, 'primary')
        """)
    _complete(client, headers, 1)
    _complete(client, headers, 2)
    old_preview = _status(client, headers, 1, "in_progress", preview=True).json

    reader = app.test_client()
    reader_headers = login(reader, "reader")
    assert _status(
        reader, reader_headers, 1, "in_progress", confirmation_token=old_preview["confirmation_token"],
    ).status_code == 409

    preview = _status(client, headers, 2, "in_progress", preview=True).json
    assert preview["affected_tasks"] == []
    assert _status(client, headers, 2, "in_progress").status_code == 409
    assert _status(
        client, headers, 2, "in_progress", confirmation_token=preview["confirmation_token"],
    ).status_code == 200
    assert _status(client, headers, 2, "done").status_code == 200
    stale = _status(
        client, headers, 1, "in_progress", confirmation_token=old_preview["confirmation_token"],
    )
    assert stale.status_code == 409
    assert "重新预览" in stale.json["error"]
    assert client.get("/api/tasks/1").json["task"]["status"] == "done"
    assert client.get("/api/tasks/2").json["task"]["status"] == "done"


def test_status_permissions_follow_the_temporary_tasks_own_primary_assignee(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        first_child = _seed_temp(conn, 1, "补录")
        conn.execute("""
            INSERT INTO resource (name, kind, member_id, created_at)
            VALUES ('摄像成员', 'person', 2, 0)
        """)
        conn.executemany(
            """
            INSERT INTO task_assignee (task_id, skill_id, resource_id, role)
            VALUES (?, 1, 1, ?)
            """,
            [(1, "primary"), (first_child, "participant")],
        )
    reader = app.test_client()
    reader_headers = login(reader, "reader")
    assert _status(reader, reader_headers, 1, "in_progress").status_code == 200
    assert _status(reader, reader_headers, first_child, "in_progress").status_code == 403

    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE task_assignee SET role = 'primary' WHERE task_id = ?", (first_child,))
    assert _status(reader, reader_headers, first_child, "in_progress").status_code == 200
    assert _status(client, headers, first_child, "done").status_code == 200


def test_temporary_task_lifecycle_replans_and_preserves_parent(setup):
    app, client, headers = setup
    result = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    })
    assert result.status_code == 200
    _complete(client, headers, 1)
    _complete(client, headers, 2)
    endpoint = "/api/tasks/1/temp"
    draft = {"name": "补录两小时", "duration_hours": 2}
    preview = client.post(endpoint, headers=headers, json={**draft, "preview": True}).json
    assert [task["id"] for task in preview["affected_tasks"]] == [2]
    assert client.post(endpoint, headers=headers, json=draft).status_code == 409
    result = client.post(endpoint, headers=headers, json={
        **draft, "confirmation_token": preview["confirmation_token"],
    })
    assert result.status_code == 201, result.json
    child = result.json["task"]
    assert child["parent_id"] == 1
    assert (child["plan_start_at"], child["plan_end_at"]) == ("2026-12-07 13:00", "2026-12-07 15:00")
    assert client.get("/api/tasks/2").json["task"]["status"] == "pending"
    assert client.get("/api/tasks/2").json["task"]["plan_start_at"] == "2026-12-07 15:00"
    assert client.get("/api/tasks/1").json["task"]["plan_end_at"] == "2026-12-07 12:00"
    assert client.post(f"/api/tasks/{child['id']}/temp", headers=headers, json={}).status_code == 400

    preview = client.post(endpoint, headers=headers, json={"preview": True}).json
    assert preview["affected_tasks"] == []
    result = client.post(endpoint, headers=headers, json={"confirmation_token": preview["confirmation_token"]})
    assert result.status_code == 201, result.json
    sibling = result.json["task"]
    assert sibling["name"] == "临时环节"
    assert (sibling["plan_start_at"], sibling["plan_end_at"]) == ("2026-12-07 13:00", "2026-12-07 14:00")
    assert client.delete("/api/tasks/1", headers=headers).status_code == 409

    result = client.patch(f"/api/tasks/{child['id']}", headers=headers, json={"duration_hours": 3})
    assert result.status_code == 200, result.json
    assert client.get("/api/tasks/2").json["task"]["plan_start_at"] == "2026-12-07 16:00"
    assert client.delete(f"/api/tasks/{child['id']}", headers=headers).status_code == 200
    assert client.get("/api/tasks/2").json["task"]["plan_start_at"] == "2026-12-07 14:00"
    assert client.delete(f"/api/tasks/{sibling['id']}", headers=headers).status_code == 200
    assert client.get("/api/tasks/2").json["task"]["plan_start_at"] == "2026-12-07 13:00"
    with app.app_context(), db.read() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action = 'delete' AND entity_id IN (?, ?)",
            (child["id"], sibling["id"]),
        ).fetchone()[0] == 2


def test_failed_temporary_scheduling_reverts_insert_and_status(setup):
    app, client, headers = setup
    result = client.post("/api/schedule/segment", headers=headers, json={
        "segment_id": 1, "start": "2026-12-07 09:00",
    })
    assert result.status_code == 200
    _complete(client, headers, 1)
    _complete(client, headers, 2)
    original_plan = task_times(client, 1)
    with app.app_context(), db.tx() as conn:
        conn.execute("INSERT INTO setting VALUES ('weekday_hours', '0')")
    endpoint = "/api/tasks/1/temp"
    preview = client.post(endpoint, headers=headers, json={"preview": True}).json
    response = client.post(endpoint, headers=headers, json={"confirmation_token": preview["confirmation_token"]})
    assert response.status_code == 409
    assert task_times(client, 1) == original_plan
    assert client.get("/api/tasks/2").json["task"]["status"] == "done"
    assert [entry["status"] for entry in client.get("/api/tasks/2").json["status_log"]] == ["done", "in_progress"]
