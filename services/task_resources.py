"""Validate and save a task's personnel assignments and recording studio."""

from time import time

from werkzeug.exceptions import BadRequest, NotFound

import db


def task_assignees(conn, task_id):
    return [dict(row) for row in conn.execute(
        """
        SELECT a.skill_id, a.resource_id, a.role, s.name AS skill_name, r.name AS resource_name
        FROM task_assignee AS a
        JOIN skill AS s ON s.id = a.skill_id
        JOIN resource AS r ON r.id = a.resource_id
        WHERE a.task_id = ?
        ORDER BY a.role DESC, s.sort, s.id
        """,
        (task_id,),
    )]


def _prepare_assignee_changes(conn, task, changes):
    if not changes:
        return []
    roles = dict(conn.execute(
        "SELECT skill_id, role FROM workflow_step_skill WHERE step_id = ?", (task["step_id"],)
    ))
    current = {
        row["skill_id"]: row["resource_id"]
        for row in task_assignees(conn, task["id"])
    }
    updates = []
    for skill_id, resource_id in changes.items():
        if skill_id not in roles:
            raise BadRequest("该环节没有配置所选工种")
        if current.get(skill_id) == resource_id:
            continue
        if resource_id is not None:
            valid = conn.execute(
                """
                SELECT 1 FROM resource AS r JOIN resource_skill AS s ON s.resource_id = r.id
                WHERE r.id = ? AND r.kind = 'person' AND r.active = 1 AND s.skill_id = ?
                """,
                (resource_id, skill_id),
            ).fetchone()
            if valid is None:
                raise BadRequest("请选择具备该工种的在用人员")
        updates.append((skill_id, resource_id, roles[skill_id]))
    return updates


def prepare_task_resource_changes(conn, task, fields):
    room_id = fields.get("room_id", task["room_id"])
    if room_id is not None and room_id != task["room_id"]:
        if not task["is_temp"] and not task["needs_room"]:
            raise BadRequest("该环节未配置录制棚")
        room = conn.execute(
            "SELECT 1 FROM resource WHERE id = ? AND kind = 'equipment' AND active = 1",
            (room_id,),
        ).fetchone()
        if room is None:
            raise BadRequest("请选择在用的录制棚")
    return room_id, _prepare_assignee_changes(conn, task, fields.get("assignees", {}))


def apply_assignee_changes(conn, task_id, changes):
    for skill_id, resource_id, role in changes:
        if resource_id is None:
            conn.execute(
                "DELETE FROM task_assignee WHERE task_id = ? AND skill_id = ?",
                (task_id, skill_id),
            )
            continue
        conn.execute(
            """
            INSERT INTO task_assignee (task_id, skill_id, resource_id, role)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (task_id, skill_id) DO UPDATE
            SET resource_id = excluded.resource_id, role = excluded.role
            """,
            (task_id, skill_id, resource_id, role),
        )


def update_task_resources(task_id, fields):
    with db.tx() as conn:
        task = conn.execute(
            """
            SELECT t.*, s.needs_room FROM task AS t JOIN workflow_step AS s ON s.id = t.step_id
            WHERE t.id = ?
            """,
            (task_id,),
        ).fetchone()
        if task is None:
            raise NotFound("任务不存在")
        room_id, assignees = prepare_task_resource_changes(conn, task, fields)
        apply_assignee_changes(conn, task_id, assignees)
        conn.execute(
            "UPDATE task SET room_id = ?, updated_at = ? WHERE id = ?",
            (room_id, int(time()), task_id),
        )
        return dict(conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone())


def batch_assign_tasks(task_ids, assignees):
    with db.tx() as conn:
        now = int(time())
        for task_id in task_ids:
            task = conn.execute(
                "SELECT id, step_id, is_temp FROM task WHERE id = ?", (task_id,),
            ).fetchone()
            if task is None:
                raise NotFound("任务不存在")
            if task["is_temp"]:
                raise BadRequest("批量指派须选择主环节")
            changes = _prepare_assignee_changes(conn, task, assignees)
            if changes:
                apply_assignee_changes(conn, task_id, changes)
                conn.execute("UPDATE task SET updated_at = ? WHERE id = ?", (now, task_id))
    return {"updated": len(task_ids), "task_ids": task_ids}
