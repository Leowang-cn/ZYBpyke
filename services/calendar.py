"""Read and update the global work calendar and resource day overrides."""

from datetime import timedelta

from werkzeug.exceptions import NotFound

import db
from services.capacity import range_reschedule_tasks
from services.scheduling import WorkCalendar


def _resource(conn, resource_id):
    resource = conn.execute(
        "SELECT id, name, kind, daily_hours, active FROM resource WHERE id = ?",
        (resource_id,),
    ).fetchone()
    if resource is None:
        raise NotFound("资源不存在")
    return dict(resource)


def _overrides(conn, start, end, resource_id):
    if resource_id is None:
        rows = conn.execute(
            "SELECT date, hours, note FROM day_capacity WHERE date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
    else:
        rows = conn.execute(
            """
            SELECT date, hours, note FROM resource_day
            WHERE resource_id = ? AND date BETWEEN ? AND ?
            """,
            (resource_id, start.isoformat(), end.isoformat()),
        )
    return {row["date"]: dict(row) for row in rows}


def calendar_days(start, end, resource_id=None):
    with db.read() as conn:
        resource = _resource(conn, resource_id) if resource_id is not None else None
        overrides = _overrides(conn, start, end, resource_id)
        if resource is not None:
            return {"resource": resource, "days": [overrides[key] for key in sorted(overrides)]}

        calendar = WorkCalendar.from_db(conn)
        days = []
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            key = day.isoformat()
            override = overrides.get(key)
            windows = calendar.work_windows(day)
            days.append({
                "date": key,
                "hours": calendar.day_capacity(day) / 60,
                "override_hours": override["hours"] if override is not None else None,
                "note": override["note"] if override is not None else "",
                "windows": [
                    {"start": beginning.strftime("%H:%M"), "end": finish.strftime("%H:%M")}
                    for beginning, finish in windows
                ],
            })
        return {
            "days": days,
            "needs_reschedule_tasks": range_reschedule_tasks(conn, calendar, start, end),
        }


def update_day(day, hours, note, resource_id=None):
    with db.tx() as conn:
        if resource_id is None:
            if hours is None:
                conn.execute("DELETE FROM day_capacity WHERE date = ?", (day,))
            else:
                conn.execute(
                    """
                    INSERT INTO day_capacity (date, hours, note) VALUES (?, ?, ?)
                    ON CONFLICT (date) DO UPDATE SET hours = excluded.hours, note = excluded.note
                    """,
                    (day, hours, note),
                )
        else:
            _resource(conn, resource_id)
            if hours is None:
                conn.execute(
                    "DELETE FROM resource_day WHERE resource_id = ? AND date = ?",
                    (resource_id, day),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO resource_day (resource_id, date, hours, note) VALUES (?, ?, ?, ?)
                    ON CONFLICT (resource_id, date)
                    DO UPDATE SET hours = excluded.hours, note = excluded.note
                    """,
                    (resource_id, day, hours, note),
                )


def set_holidays(days):
    with db.tx() as conn:
        conn.executemany(
            """
            INSERT INTO day_capacity (date, hours, note) VALUES (?, 0, '节日')
            ON CONFLICT (date) DO UPDATE SET hours = excluded.hours
            """,
            ((day,) for day in days),
        )
