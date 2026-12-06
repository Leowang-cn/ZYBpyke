"""Task list queries and workflow skill display data."""


def task_page(conn, *, course_id=None, segment_id=None, status=None, unscheduled=None,
              offset=0, limit=51, step_id=None, task_id=None):
    conditions = []
    parameters = []
    for column, value in (
        ("t.course_id", course_id),
        ("t.segment_id", segment_id),
        ("t.step_id", step_id),
        ("t.id", task_id),
        ("t.status", status),
    ):
        if value is not None:
            conditions.append(f"{column} = ?")
            parameters.append(value)
    if unscheduled == "1":
        conditions.append("(t.plan_start_at IS NULL OR t.plan_end_at IS NULL)")
    if unscheduled == "0":
        conditions.append("(t.plan_start_at IS NOT NULL AND t.plan_end_at IS NOT NULL)")

    filters = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    records = [dict(row) for row in conn.execute(
        f"""
        SELECT t.*, s.title AS segment_title, c.title AS course_title, step.needs_room,
               room.name AS room_name, parent.name AS parent_name,
               (SELECT r.name FROM task_assignee AS a
                JOIN resource AS r ON r.id = a.resource_id
                WHERE a.task_id = t.id AND a.role = 'primary'
                ORDER BY a.id LIMIT 1) AS primary_assignee_name
        FROM task AS t
        JOIN segment AS s ON s.id = t.segment_id
        JOIN course AS c ON c.id = t.course_id
        JOIN workflow_step AS step ON step.id = t.step_id
        LEFT JOIN resource AS room ON room.id = t.room_id
        LEFT JOIN task AS parent ON parent.id = t.parent_id
        {filters}
        ORDER BY t.course_id, s.sort, s.id, step.sort, step.id, t.is_temp, t.id
        LIMIT ? OFFSET ?
        """,
        (*parameters, limit, offset),
    )]
    if not records:
        return records

    skills_by_step = {record["step_id"]: [] for record in records}
    placeholders = ", ".join("?" for _ in skills_by_step)
    for skill in conn.execute(
        f"""
        SELECT ws.step_id, ws.role, s.id, s.name
        FROM workflow_step_skill AS ws
        JOIN skill AS s ON s.id = ws.skill_id
        WHERE ws.step_id IN ({placeholders})
        ORDER BY s.sort, s.id
        """,
        tuple(skills_by_step),
    ):
        skills_by_step[skill["step_id"]].append(skill)

    for record in records:
        skills = skills_by_step[record["step_id"]]
        primary = next((skill for skill in skills if skill["role"] == "primary"), None)
        participants = [skill for skill in skills if skill["role"] == "participant"]
        record.update(
            needs_room=bool(record["needs_room"]),
            is_temp=bool(record["is_temp"]),
            primary_skill_id=primary["id"] if primary is not None else None,
            primary_skill_name=primary["name"] if primary is not None else None,
            participant_skill_ids=[skill["id"] for skill in participants],
            participant_skill_names=[skill["name"] for skill in participants],
        )
    return records
