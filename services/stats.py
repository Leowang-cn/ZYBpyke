"""Summarize the board's task states and course completion dates."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from werkzeug.exceptions import NotFound

import db
from services.task_status import TRANSITIONS


SHANGHAI = ZoneInfo("Asia/Shanghai")
SCOPES = {
    "subject": ("SELECT name FROM subject WHERE id = ?", "c.subject_id", "学科"),
    "course": ("SELECT title AS name FROM course WHERE id = ?", "t.course_id", "课程"),
    "segment": ("SELECT title AS name FROM segment WHERE id = ?", "t.segment_id", "段"),
}
UNSCHEDULED = "(t.plan_start_at IS NULL OR t.plan_end_at IS NULL)"


def _days_late(timestamp, launch_date):
    if timestamp is None or launch_date is None:
        return None
    return max(0, (date.fromisoformat(timestamp[:10]) - date.fromisoformat(launch_date)).days)


def _course_schedule(conn, course_id, total, done, unscheduled, plan_completed_at):
    launch_date = conn.execute("SELECT launch_date FROM course WHERE id = ?", (course_id,)).fetchone()[0]
    actual_completed_at = None
    if total and done == total:
        actual = conn.execute(
            """
            SELECT MAX(completed_at) AS completed_at, COUNT(completed_at) AS completed_count
            FROM (
                SELECT (SELECT MAX(log.changed_at) FROM task_status_log AS log
                        WHERE log.task_id = t.id AND log.status = 'done') AS completed_at
                FROM task AS t WHERE t.course_id = ?
            )
            """,
            (course_id,),
        ).fetchone()
        if actual["completed_count"] == total:
            actual_completed_at = actual["completed_at"]

    return {
        "launch_date": launch_date,
        "plan_completed_at": plan_completed_at,
        "actual_completed_at": actual_completed_at,
        "unscheduled": bool(unscheduled),
        "in_progress": done < total,
        "delay_days": _days_late(plan_completed_at, launch_date),
        "overdue_days": _days_late(actual_completed_at, launch_date),
    }


def get_stats(scope, scope_id):
    entity_query, condition, label = SCOPES[scope]
    now = datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    with db.read() as conn:
        entity = conn.execute(entity_query, (scope_id,)).fetchone()
        if entity is None:
            raise NotFound(label + "不存在")

        rows = conn.execute(
            f"""
            SELECT t.status, COUNT(*) AS count,
                   COUNT(*) FILTER (WHERE {UNSCHEDULED}) AS unscheduled,
                   COUNT(*) FILTER (
                       WHERE t.status <> 'done' AND NOT {UNSCHEDULED} AND t.plan_end_at < ?
                   ) AS overdue,
                   MAX(t.plan_end_at) AS plan_completed_at
            FROM task AS t
            JOIN course AS c ON c.id = t.course_id
            WHERE {condition} = ?
            GROUP BY t.status
            """,
            (now, scope_id),
        ).fetchall()
        counts = dict.fromkeys(TRANSITIONS, 0)
        counts.update((row["status"], row["count"]) for row in rows)
        total = sum(counts.values())
        overdue_count = sum(row["overdue"] for row in rows)

        schedule = None
        if scope == "course":
            unscheduled = sum(row["unscheduled"] for row in rows)
            plan_completed_at = None
            if total and not unscheduled:
                plan_completed_at = max(row["plan_completed_at"] for row in rows)
            schedule = _course_schedule(
                conn, scope_id, total, counts["done"], unscheduled, plan_completed_at,
            )

    return {
        "scope": scope,
        "id": scope_id,
        "name": entity["name"],
        "counts": counts,
        "total": total,
        "completion_rate": counts["done"] / total if total else 0,
        "overdue_count": overdue_count,
        "schedule": schedule,
    }
