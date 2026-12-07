"""Segment records and workflow task expansion."""

import json
import time
from collections import defaultdict
from itertools import batched

from werkzeug.exceptions import BadRequest, Conflict, NotFound

import db
from services.workflow_lock import lock_workflow


MAX_SORT = 2**63 - 1
MAX_SEGMENTS_PER_COURSE = 100
QUERY_BATCH_SIZE = 400
SEGMENT_FIELDS = """
    SELECT s.id, s.course_id, s.segment_type_id, s.title, s.sort, s.notes,
           s.created_at, st.name AS segment_type_name
    FROM segment AS s
    JOIN segment_type AS st ON st.id = s.segment_type_id
"""
UPDATE_SEGMENT = "UPDATE segment SET title = :title, sort = :sort, notes = :notes WHERE id = :id"


def segment_page(course_id, offset, limit):
    sql = SEGMENT_FIELDS
    parameters = []
    if course_id is not None:
        sql += " WHERE s.course_id = ?"
        parameters.append(course_id)
    sql += " ORDER BY s.course_id, s.sort, s.id LIMIT ? OFFSET ?"
    return [dict(row) for row in db.get_db().execute(sql, (*parameters, limit, offset))]


def _get_segment(conn, segment_id):
    row = conn.execute(SEGMENT_FIELDS + " WHERE s.id = ?", (segment_id,)).fetchone()
    if row is None:
        raise NotFound("段不存在")
    return dict(row)


def _selected_subject(conn, course_ids):
    subjects = []
    for batch in batched(course_ids, QUERY_BATCH_SIZE):
        placeholders = ", ".join("?" for _ in batch)
        subjects.extend(row["subject_id"] for row in conn.execute(
            f"SELECT subject_id FROM course WHERE id IN ({placeholders})", batch,
        ))
    if len(subjects) != len(course_ids):
        raise NotFound("课程不存在")
    if len(set(subjects)) != 1:
        raise BadRequest("请选择同一学科的课程")
    return subjects[0]


def _common_groups(conn, course_ids, match=None):
    groups = defaultdict(list)
    match_sql = ""
    match_params = ()
    if match is not None:
        match_sql = " AND s.title = ? AND s.segment_type_id = ?"
        match_params = (match["title"], match["segment_type_id"])
    for batch in batched(course_ids, QUERY_BATCH_SIZE):
        placeholders = ", ".join("?" for _ in batch)
        rows = conn.execute(
            SEGMENT_FIELDS + f" WHERE s.course_id IN ({placeholders})" + match_sql,
            (*batch, *match_params),
        )
        for row in rows:
            groups[row["title"], row["segment_type_id"]].append(row)

    for rows in groups.values():
        by_course = {row["course_id"]: row for row in rows}
        if len(rows) == len(by_course) == len(course_ids):
            yield [by_course[course_id] for course_id in course_ids]


def common_segments(course_ids):
    with db.read() as conn:
        _selected_subject(conn, course_ids)
        candidates = []
        for rows in _common_groups(conn, course_ids):
            first = rows[0]
            candidate = {key: first[key] for key in ("title", "segment_type_id", "segment_type_name")}
            candidate["segment_ids"] = [row["id"] for row in rows]
            for field in ("sort", "notes"):
                candidate[field] = first[field] if all(row[field] == first[field] for row in rows) else None
            candidates.append(candidate)
        return sorted(candidates, key=lambda item: (item["title"], item["segment_type_id"]))


def update_common_segments(course_ids, segment_ids, match, fields):
    with db.tx() as conn:
        _selected_subject(conn, course_ids)
        rows = next(_common_groups(conn, course_ids, match), [])
        if {row["id"] for row in rows} != set(segment_ids):
            raise Conflict("共同段已发生变化，请重新选择后再保存")
        conn.executemany(UPDATE_SEGMENT, (dict(row) | fields for row in rows))
        return len(rows)


def create_segment(*, course_id, segment_type_id, title, sort, notes, actor_id):
    return _create_segments(
        [course_id], segment_type_id, [title], sort, notes, actor_id,
    )[0]


def create_segment_batch(*, course_ids, segment_type_id, title, count, notes, actor_id):
    titles = [title] if count == 1 else [f"{title} {number}" for number in range(1, count + 1)]
    return _create_segments(course_ids, segment_type_id, titles, None, notes, actor_id)


def _create_segments(course_ids, segment_type_id, titles, sort, notes, actor_id):
    now = int(time.time())
    with db.tx() as conn:
        subject_id = _selected_subject(conn, course_ids)

        segment_type = conn.execute(
            "SELECT subject_id, workflow_id FROM segment_type WHERE id = ?",
            (segment_type_id,),
        ).fetchone()
        if segment_type is None:
            raise NotFound("段类型不存在")
        if subject_id != segment_type["subject_id"]:
            raise BadRequest("段类型必须与课程属于同一学科")

        workflow_id = segment_type["workflow_id"]
        steps = conn.execute(
            """
            SELECT s.id, s.sort, s.name, s.duration_hours,
                   EXISTS (
                       SELECT 1 FROM workflow_step_skill
                       WHERE step_id = s.id AND role = 'primary'
                   ) AS has_primary
            FROM workflow_step AS s
            WHERE s.workflow_id = ?
            ORDER BY s.sort, s.id
            """,
            (workflow_id,),
        ).fetchall()
        if not steps:
            raise Conflict("工作流至少需要一个环节才能建段")
        if any(not step["has_primary"] for step in steps):
            raise Conflict("工作流的每个环节都需要一个负责工种")

        created = []
        for course_id in course_ids:
            created.extend(_insert_segments(
                conn, course_id, segment_type_id, titles, sort, notes, steps, now,
            ))
        lock_workflow(conn, workflow_id, created[0]["id"], actor_id, now)
        return created


def _insert_segments(conn, course_id, segment_type_id, titles, sort, notes, steps, now):
    if sort is None:
        sort = conn.execute(
            "SELECT COALESCE(MAX(sort), -1) FROM segment WHERE course_id = ?",
            (course_id,),
        ).fetchone()[0] + 1
    if sort + len(titles) - 1 > MAX_SORT:
        raise Conflict("段顺序已达上限，请指定顺序")

    for position, title in enumerate(titles, start=sort):
        segment_id = conn.execute(
            """
            INSERT INTO segment (course_id, segment_type_id, title, sort, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (course_id, segment_type_id, title, position, notes, now),
        ).lastrowid
        conn.executemany(
            """
            INSERT INTO task (course_id, segment_id, step_id, name, duration_hours,
                              sort, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (course_id, segment_id, step["id"], step["name"], step["duration_hours"],
                 step["sort"], now, now)
                for step in steps
            ],
        )
        yield _get_segment(conn, segment_id)


def update_segment(segment_id, fields):
    with db.tx() as conn:
        segment = _get_segment(conn, segment_id)
        segment.update(fields)
        conn.execute(UPDATE_SEGMENT, segment)
        return segment


def delete_segment(segment_id, actor_id):
    with db.tx() as conn:
        segment = _get_segment(conn, segment_id)
        conn.execute(
            """
            DELETE FROM attachment
            WHERE owner_type = 'task' AND owner_id IN (
                SELECT id FROM task WHERE segment_id = ?
            )
            """,
            (segment_id,),
        )
        conn.execute("DELETE FROM segment WHERE id = ?", (segment_id,))
        conn.execute(
            """
            INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
            VALUES ('segment', ?, 'delete', ?, ?, ?)
            """,
            (segment_id, json.dumps(segment, ensure_ascii=False), actor_id, int(time.time())),
        )
