"""Store academic subjects and their segment types."""

from werkzeug.exceptions import Conflict, NotFound

import db


SEGMENT_TYPES = """
    SELECT st.id, st.name, st.sort, st.subject_id, subject.name AS subject_name,
           st.workflow_id, workflow.name AS workflow_name
    FROM segment_type AS st
    JOIN subject ON subject.id = st.subject_id
    JOIN workflow ON workflow.id = st.workflow_id
"""


def subject_page(offset, limit):
    rows = db.get_db().execute(
        "SELECT id, name, sort FROM subject ORDER BY sort, id LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [dict(row) for row in rows]


def create_subject(name, sort):
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM subject WHERE name = ?", (name,)).fetchone():
            raise Conflict("该学科名称已存在")

        subject_id = conn.execute(
            "INSERT INTO subject (name, sort) VALUES (?, ?)", (name, sort)
        ).lastrowid
    return {"id": subject_id, "name": name, "sort": sort}


def segment_type_page(subject_id, offset, limit):
    rows = db.get_db().execute(
        SEGMENT_TYPES
        + """
        WHERE (? IS NULL OR st.subject_id = ?)
        ORDER BY subject.sort, subject.id, st.sort, st.id LIMIT ? OFFSET ?
        """,
        (subject_id, subject_id, limit, offset),
    )
    return [dict(row) for row in rows]


def _get_segment_type(conn, segment_type_id):
    row = conn.execute(
        SEGMENT_TYPES + " WHERE st.id = ?", (segment_type_id,)
    ).fetchone()
    if row is None:
        raise NotFound("段类型不存在")
    return dict(row)


def _check_name(conn, subject_id, name, segment_type_id=0):
    duplicate = conn.execute(
        "SELECT 1 FROM segment_type WHERE subject_id = ? AND name = ? AND id != ?",
        (subject_id, name, segment_type_id),
    ).fetchone()
    if duplicate:
        raise Conflict("该学科下已有同名段类型")


def create_segment_type(subject_id, name, workflow_id, sort):
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM subject WHERE id = ?", (subject_id,)).fetchone() is None:
            raise NotFound("学科不存在")
        if conn.execute("SELECT 1 FROM workflow WHERE id = ?", (workflow_id,)).fetchone() is None:
            raise NotFound("工作流不存在")
        _check_name(conn, subject_id, name)

        segment_type_id = conn.execute(
            """
            INSERT INTO segment_type (subject_id, name, workflow_id, sort)
            VALUES (?, ?, ?, ?)
            """,
            (subject_id, name, workflow_id, sort),
        ).lastrowid
        return _get_segment_type(conn, segment_type_id)


def update_segment_type(segment_type_id, fields):
    with db.tx() as conn:
        original = _get_segment_type(conn, segment_type_id)
        if not fields:
            return original

        record = {**original, **fields}
        if record["name"] != original["name"]:
            _check_name(conn, record["subject_id"], record["name"], segment_type_id)
        conn.execute(
            "UPDATE segment_type SET name = :name, sort = :sort WHERE id = :id",
            record,
        )
        return record
