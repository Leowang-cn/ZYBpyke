"""Persistence rules for reusable workflows and their ordered steps."""

import json
import time

from werkzeug.exceptions import BadRequest, Conflict, NotFound

import db
from services.workflow_lock import assert_workflow_editable


MAX_STEP_INTEGER = 2**53 - 1
STEP_COLUMNS = """
    s.id, s.workflow_id, s.name, s.sort, s.duration_hours, s.needs_room,
    (SELECT skill_id FROM workflow_step_skill WHERE step_id = s.id AND role = 'primary')
        AS primary_skill_id,
    (SELECT GROUP_CONCAT(skill_id) FROM workflow_step_skill
         WHERE step_id = s.id AND role = 'participant') AS participant_ids
"""


def _workflow_payload(row):
    return {"id": row["id"], "name": row["name"], "locked": bool(row["locked"])}


def _step_payload(row):
    participant_ids = row["participant_ids"]
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "name": row["name"],
        "sort": row["sort"],
        "duration_hours": row["duration_hours"],
        "needs_room": bool(row["needs_room"]),
        "primary_skill_id": row["primary_skill_id"],
        "participant_skill_ids": sorted(map(int, participant_ids.split(","))) if participant_ids else [],
    }


def workflow_page(offset, limit):
    rows = db.get_db().execute(
        "SELECT id, name, locked FROM workflow ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
    )
    return [_workflow_payload(row) for row in rows]


def _workflow_row(conn, workflow_id):
    row = conn.execute(
        "SELECT id, name, locked FROM workflow WHERE id = ?", (workflow_id,)
    ).fetchone()
    if row is None:
        raise NotFound("工作流不存在")
    return row


def _step_row(conn, step_id):
    row = conn.execute(
        f"SELECT {STEP_COLUMNS} FROM workflow_step AS s WHERE s.id = ?", (step_id,)
    ).fetchone()
    if row is None:
        raise NotFound("环节不存在")
    return row


def get_workflow(workflow_id):
    rows = db.get_db().execute(
        f"""
        SELECT w.name AS workflow_name, w.locked, {STEP_COLUMNS}
        FROM workflow AS w
        LEFT JOIN workflow_step AS s ON s.workflow_id = w.id
        WHERE w.id = ?
        ORDER BY s.sort, s.id
        """,
        (workflow_id,),
    ).fetchall()
    if not rows:
        raise NotFound("工作流不存在")

    return {
        "id": workflow_id,
        "name": rows[0]["workflow_name"],
        "locked": bool(rows[0]["locked"]),
        "steps": [_step_payload(row) for row in rows if row["id"] is not None],
    }


def create_workflow(name):
    with db.tx() as conn:
        workflow_id = conn.execute(
            "INSERT INTO workflow (name, created_at) VALUES (?, ?)", (name, int(time.time()))
        ).lastrowid
        return _workflow_payload(_workflow_row(conn, workflow_id))


def update_workflow(workflow_id, name):
    with db.tx() as conn:
        assert_workflow_editable(_workflow_row(conn, workflow_id))
        conn.execute("UPDATE workflow SET name = ? WHERE id = ?", (name, workflow_id))
        return get_workflow(workflow_id)


def _check_sort(conn, workflow_id, sort, step_id=0):
    duplicate = conn.execute(
        "SELECT 1 FROM workflow_step WHERE workflow_id = ? AND sort = ? AND id != ? LIMIT 1",
        (workflow_id, sort, step_id),
    ).fetchone()
    if duplicate is not None:
        raise Conflict("此工作流已有相同顺序的环节")


def _replace_step_skills(conn, step_id, primary_skill_id, participant_skill_ids):
    if primary_skill_id in participant_skill_ids:
        raise BadRequest("主责工种与参与工种不能重复")
    skill_ids = {row["id"] for row in conn.execute("SELECT id FROM skill")}
    if primary_skill_id not in skill_ids or not skill_ids.issuperset(participant_skill_ids):
        raise BadRequest("选择的工种不存在")
    conn.execute("DELETE FROM workflow_step_skill WHERE step_id = ?", (step_id,))
    assignments = [(step_id, primary_skill_id, "primary")]
    assignments.extend((step_id, skill_id, "participant") for skill_id in participant_skill_ids)
    conn.executemany(
        "INSERT INTO workflow_step_skill (step_id, skill_id, role) VALUES (?, ?, ?)", assignments
    )


def create_step(workflow_id, fields):
    with db.tx() as conn:
        assert_workflow_editable(_workflow_row(conn, workflow_id))
        sort = fields.get("sort")
        if sort is None:
            max_sort = conn.execute(
                "SELECT COALESCE(MAX(sort), 0) FROM workflow_step WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()[0]
            sort = max_sort + 1
            if sort > MAX_STEP_INTEGER:
                raise Conflict("环节顺序已达上限，请指定可用顺序")
        _check_sort(conn, workflow_id, sort)
        step_id = conn.execute(
            """
            INSERT INTO workflow_step (workflow_id, name, sort, duration_hours, needs_room)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                workflow_id,
                fields["name"],
                sort,
                fields.get("duration_hours", 0),
                fields.get("needs_room", False),
            ),
        ).lastrowid
        _replace_step_skills(
            conn, step_id, fields["primary_skill_id"], fields.get("participant_skill_ids", [])
        )
        return _step_payload(_step_row(conn, step_id))


def update_step(step_id, fields):
    with db.tx() as conn:
        original = _step_payload(_step_row(conn, step_id))
        workflow_id = original["workflow_id"]
        assert_workflow_editable(_workflow_row(conn, workflow_id))
        updated = {**original, **fields}
        if "sort" in fields:
            _check_sort(conn, workflow_id, updated["sort"], step_id)
        conn.execute(
            """
            UPDATE workflow_step
            SET name = :name, sort = :sort, duration_hours = :duration_hours, needs_room = :needs_room
            WHERE id = :id
            """,
            updated,
        )
        if {"primary_skill_id", "participant_skill_ids"} & fields.keys():
            _replace_step_skills(
                conn, step_id, updated["primary_skill_id"], updated["participant_skill_ids"]
            )
        return _step_payload(_step_row(conn, step_id))


def delete_step(step_id, actor_id):
    with db.tx() as conn:
        step = _step_payload(_step_row(conn, step_id))
        assert_workflow_editable(_workflow_row(conn, step["workflow_id"]))
        conn.execute("DELETE FROM workflow_step WHERE id = ?", (step_id,))
        conn.execute(
            """
            INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
            VALUES ('workflow_step', ?, 'delete', ?, ?, ?)
            """,
            (step_id, json.dumps(step, ensure_ascii=False), actor_id, int(time.time())),
        )
