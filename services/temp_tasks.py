"""Create, edit, and remove temporary steps in the task plan."""

import json
from time import time

from werkzeug.exceptions import BadRequest, Forbidden

import db
from services.scheduling import reschedule_after_parent
from services.task_resources import apply_assignee_changes, prepare_task_resource_changes
from services.task_status import (
    TaskConflict,
    apply_rollback,
    get_task,
    require_confirmation,
    require_primary,
    rollback_preview,
)


def _audit(conn, task_id, action, detail, actor, now):
    conn.execute(
        """
        INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
        VALUES ('task', ?, ?, ?, ?, ?)
        """,
        (task_id, action, json.dumps(detail, ensure_ascii=False), actor["id"], now),
    )


def create_temp_task(parent_id, fields, actor, *, preview=False, confirmation_token=None):
    transaction = db.read if preview else db.tx
    with transaction() as conn:
        parent = get_task(conn, parent_id)
        if parent["is_temp"]:
            raise BadRequest("临时环节下不能再添加临时环节")
        require_primary(conn, parent, actor)

        fields = {"name": "临时环节", "duration_hours": 0, "room_id": None, "assignees": {}} | fields
        draft = {"id": None, "step_id": parent["step_id"], "is_temp": True, "room_id": None}
        room_id, assignees = prepare_task_resource_changes(conn, draft, fields)
        confirmation = {"affected_tasks": [], "confirmation_token": None}
        if parent["status"] == "done":
            confirmation = rollback_preview(conn, parent, actor, "create_temp", fields)
        if preview:
            return confirmation
        require_confirmation(confirmation, confirmation_token)

        now = int(time())
        task_id = conn.execute(
            """
            INSERT INTO task (course_id, segment_id, step_id, parent_id, name,
                              duration_hours, room_id, is_temp, sort, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                parent["course_id"], parent["segment_id"], parent["step_id"], parent_id,
                fields["name"], fields["duration_hours"], room_id, parent["sort"], now, now,
            ),
        ).lastrowid
        apply_assignee_changes(conn, task_id, assignees)
        reschedule_after_parent(conn, parent, now)
        apply_rollback(conn, parent, actor, confirmation["affected_tasks"], "create_temp")
        _audit(
            conn, task_id, "create_temp",
            {"name": fields["name"], "parent_id": parent_id, "trigger_task_id": parent_id},
            actor, now,
        )
        return {"task": dict(get_task(conn, task_id))}


def update_temp_task(task_id, fields, actor):
    with db.tx() as conn:
        task = get_task(conn, task_id)
        if not task["is_temp"]:
            raise BadRequest("请选择临时环节")
        parent = get_task(conn, task["parent_id"])
        require_primary(conn, parent, actor)

        room_id, assignees = prepare_task_resource_changes(conn, task, fields)
        name = fields.get("name", task["name"])
        duration = fields.get("duration_hours", task["duration_hours"])
        now = int(time())
        conn.execute(
            "UPDATE task SET name = ?, duration_hours = ?, room_id = ?, updated_at = ? WHERE id = ?",
            (name, duration, room_id, now, task_id),
        )
        apply_assignee_changes(conn, task_id, assignees)
        if duration != task["duration_hours"]:
            reschedule_after_parent(conn, parent, now)
        return {"task": dict(get_task(conn, task_id))}


def delete_task(task_id, actor):
    if actor["role"] != "admin":
        raise Forbidden("仅管理员可删除环节任务")
    with db.tx() as conn:
        task = get_task(conn, task_id)
        child = conn.execute(
            "SELECT id, name FROM task WHERE parent_id = ? ORDER BY id LIMIT 1",
            (task_id,),
        ).fetchone()
        if child is not None:
            raise TaskConflict("请先删除该环节的临时环节", blocker=child)

        conn.execute("DELETE FROM attachment WHERE owner_type = 'task' AND owner_id = ?", (task_id,))
        conn.execute("DELETE FROM task WHERE id = ?", (task_id,))
        now = int(time())
        if task["is_temp"]:
            reschedule_after_parent(conn, get_task(conn, task["parent_id"]), now)
        _audit(conn, task_id, "delete", dict(task), actor, now)
        return {"ok": True}
