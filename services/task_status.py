"""Validate task state transitions and commit confirmed downstream rollbacks."""

import hmac
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import current_app
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound

import db
from services.scheduling import _segment_tasks


TRANSITIONS = {
    "pending": ("in_progress",),
    "in_progress": ("done", "blocked"),
    "blocked": ("in_progress",),
    "done": ("in_progress",),
}
SHANGHAI = ZoneInfo("Asia/Shanghai")


class TaskConflict(Conflict):
    def __init__(self, description, *, blocker=None, preview=None):
        super().__init__(description)
        self.payload = {}
        if blocker is not None:
            self.payload.update(blocker_task_id=blocker["id"], blocker_task_name=blocker["name"])
        if preview is not None:
            self.payload.update(requires_confirmation=True, affected_tasks=preview["affected_tasks"])


def get_task(conn, task_id):
    task = conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise NotFound("环节任务不存在")
    return task


def can_change_status(conn, task, actor):
    return actor["role"] == "admin" or conn.execute(
        """
        SELECT 1 FROM task_assignee AS assignment
        JOIN resource AS person ON person.id = assignment.resource_id
        WHERE assignment.task_id = ? AND assignment.role = 'primary'
          AND person.kind = 'person' AND person.member_id = ?
        """,
        (task["id"], actor["id"]),
    ).fetchone() is not None


def require_primary(conn, task, actor):
    if not can_change_status(conn, task, actor):
        raise Forbidden("仅管理员或该环节的主责成员可执行此操作")


def _phase_tasks(conn, task):
    mains, temporary = _segment_tasks(conn, task["segment_id"])
    main_id = task["parent_id"] if task["is_temp"] else task["id"]
    before = []
    after = []
    current = before
    for main in mains:
        if main["id"] == main_id:
            current = after
            continue
        current.extend((main, *temporary[main["id"]]))
    return before, after, temporary[main_id]


def _status_revision(conn, task_id):
    return conn.execute(
        "SELECT MAX(id) FROM task_status_log WHERE task_id = ?", (task_id,)
    ).fetchone()[0]


def rollback_preview(conn, task, actor, operation, params):
    """Return the currently affected successors and sign this exact preview."""
    _, successors, siblings = _phase_tasks(conn, task)
    affected_tasks = [
        {
            "id": successor["id"],
            "name": successor["name"],
            "status": successor["status"],
            "to_status": "pending",
            "parent_id": successor["parent_id"],
            "is_temp": bool(successor["is_temp"]),
        }
        for successor in successors
        if successor["status"] != "pending"
    ]
    state = {
        "operation": operation,
        "params": params,
        "actor_id": actor["id"],
        "trigger": (task["id"], task["status"], _status_revision(conn, task["id"])),
        "affected_tasks": [
            (successor, _status_revision(conn, successor["id"]))
            for successor in affected_tasks
        ],
    }
    if operation == "create_temp":
        # A child insertion changes the preview even if it rolls back no tasks.
        state["existing_children"] = [sibling["id"] for sibling in siblings]
    payload = json.dumps(state, ensure_ascii=False, sort_keys=True).encode()
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    token = hmac.digest(key, b"task-rollback:" + payload, "sha256").hex()
    return {"affected_tasks": affected_tasks, "confirmation_token": token}


def require_confirmation(preview_data, token):
    expected = preview_data["confirmation_token"]
    if token is None and expected is None:
        return
    if expected and isinstance(token, str) and token.isascii() and hmac.compare_digest(
        token, expected
    ):
        return
    if token is None:
        raise TaskConflict("请先预览并确认后继环节的回退范围", preview=preview_data)
    raise TaskConflict("回退影响已变化，请重新预览并确认", preview=preview_data)


def _record_status(conn, task, status, actor, trigger, reason, now):
    detail = json.dumps({
        "from_status": task["status"],
        "to_status": status,
        "trigger_task_id": trigger["id"],
        "trigger_task_name": trigger["name"],
        "reason": reason,
    }, ensure_ascii=False)
    updated_at = int(now.timestamp())
    conn.execute(
        "UPDATE task SET status = ?, updated_at = ? WHERE id = ?",
        (status, updated_at, task["id"]),
    )
    conn.execute(
        """
        INSERT INTO task_status_log (task_id, status, changed_at, actor_id, note)
        VALUES (?, ?, ?, ?, ?)
        """,
        (task["id"], status, now.strftime("%Y-%m-%d %H:%M"), actor["id"], detail),
    )
    conn.execute(
        """
        INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
        VALUES ('task', ?, ?, ?, ?, ?)
        """,
        (task["id"], "rollback" if status == "pending" else "status", detail, actor["id"], updated_at),
    )


def apply_rollback(conn, task, actor, affected_tasks, reason, *, now=None):
    if now is None:
        now = datetime.now(SHANGHAI)
    for successor in affected_tasks:
        _record_status(conn, successor, "pending", actor, task, reason, now)


def change_status(task_id, status, actor, *, preview=False, confirmation_token=None):
    if not isinstance(status, str) or status not in TRANSITIONS:
        raise BadRequest("请选择有效的任务状态")
    transaction = db.read if preview else db.tx
    with transaction() as conn:
        task = get_task(conn, task_id)
        require_primary(conn, task, actor)
        if confirmation_token is not None and task["status"] != "done":
            raise TaskConflict("任务状态已变化，请重新预览并确认")
        if status not in TRANSITIONS[task["status"]]:
            raise TaskConflict("当前状态不能流转到所选状态")

        predecessors, _, _ = _phase_tasks(conn, task)
        for predecessor in predecessors:
            if predecessor["status"] != "done":
                raise TaskConflict(
                    f"前序环节尚未完成：{predecessor['name']}", blocker=predecessor,
                )

        rework = task["status"] == "done"
        impact = {"affected_tasks": [], "confirmation_token": None}
        if rework:
            impact = rollback_preview(conn, task, actor, "status", {"status": status})
        if preview:
            return impact
        if rework:
            require_confirmation(impact, confirmation_token)

        now = datetime.now(SHANGHAI)
        reason = "rework" if rework else "manual_status"
        _record_status(conn, task, status, actor, task, reason, now)
        apply_rollback(conn, task, actor, impact["affected_tasks"], reason, now=now)
        return {"task": dict(get_task(conn, task_id)), "affected_tasks": impact["affected_tasks"]}
