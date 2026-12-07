"""Course records and audited deletion."""

import json
import time

from werkzeug.exceptions import Conflict, NotFound

import db


COURSE_SOURCE = " FROM course AS c JOIN subject AS s ON s.id = c.subject_id"
COURSE_SELECT = """
    SELECT c.id, c.subject_id, s.name AS subject_name, c.title, c.launch_date,
           c.notes, c.created_at, c.updated_at
""" + COURSE_SOURCE


def _search_filter(subject_id, keyword):
    conditions = []
    params = []
    if subject_id is not None:
        conditions.append("c.subject_id = ?")
        params.append(subject_id)
    if keyword:
        conditions.append("instr(lower(c.title), lower(?)) > 0")
        params.append(keyword)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    return where + " ORDER BY c.id DESC", params


def course_page(subject_id, offset, limit, *, keyword=""):
    filters, params = _search_filter(subject_id, keyword)
    return [
        dict(row)
        for row in db.get_db().execute(COURSE_SELECT + filters + " LIMIT ? OFFSET ?", (*params, limit, offset))
    ]


def matching_course_ids(subject_id, keyword):
    filters, params = _search_filter(subject_id, keyword)
    return [row[0] for row in db.get_db().execute("SELECT c.id" + COURSE_SOURCE + filters, params)]


def get_course(course_id):
    row = db.get_db().execute(COURSE_SELECT + " WHERE c.id = ?", (course_id,)).fetchone()
    if row is None:
        raise NotFound("课程不存在")
    return dict(row)


def _require_subject(conn, subject_id):
    if conn.execute("SELECT 1 FROM subject WHERE id = ?", (subject_id,)).fetchone() is None:
        raise NotFound("学科不存在")


def create_courses(subject_id, titles, launch_date, notes):
    now = int(time.time())
    with db.tx() as conn:
        _require_subject(conn, subject_id)
        courses = []
        for title in titles:
            course_id = conn.execute(
                """
                INSERT INTO course (subject_id, title, launch_date, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (subject_id, title, launch_date, notes, now, now),
            ).lastrowid
            courses.append(get_course(course_id))
        return courses


def update_course(course_id, fields):
    with db.tx() as conn:
        original = get_course(course_id)
        course = original | fields
        if course["subject_id"] != original["subject_id"]:
            _require_subject(conn, course["subject_id"])
            if conn.execute(
                "SELECT 1 FROM segment WHERE course_id = ? LIMIT 1", (course_id,)
            ).fetchone():
                raise Conflict("课程已有段，无法更改学科")
        conn.execute(
            """
            UPDATE course SET subject_id = :subject_id, title = :title,
                launch_date = :launch_date, notes = :notes, updated_at = :updated_at
            WHERE id = :id
            """,
            course | {"updated_at": int(time.time())},
        )
        return get_course(course_id)


def delete_course(course_id, actor_id):
    with db.tx() as conn:
        course = get_course(course_id)
        conn.execute(
            """
            DELETE FROM attachment
            WHERE (owner_type = 'course' AND owner_id = ?)
               OR (owner_type = 'task' AND owner_id IN (
                   SELECT id FROM task WHERE course_id = ?
               ))
            """,
            (course_id, course_id),
        )
        conn.execute("DELETE FROM course WHERE id = ?", (course_id,))
        conn.execute(
            """
            INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
            VALUES ('course', ?, 'delete', ?, ?, ?)
            """,
            (course_id, json.dumps(course, ensure_ascii=False), actor_id, int(time.time())),
        )
