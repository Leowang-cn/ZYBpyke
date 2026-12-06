"""Report resource load and inspect plans against the current work calendar."""

from collections import defaultdict
from datetime import date, datetime
from itertools import batched

from werkzeug.exceptions import NotFound

from services.scheduling import MINUTE, WorkCalendar


# Leave room for two bindings per row on SQLite builds with a 999-variable limit.
QUERY_BATCH_SIZE = 400
TASK_COLUMNS = "t.id, t.name, t.course_id, c.title AS course_title, t.segment_id, s.title AS segment_title"
TASK_FIELDS = ("id", "name", "course_id", "course_title", "segment_id", "segment_title")


def _slices(conn, *, first=None, last=None, task_ids=None):
    source = f"""
        SELECT {TASK_COLUMNS}, p.work_date, p.start_at, p.end_at
        FROM task_plan_slice AS p
        JOIN task AS t ON t.id = p.task_id
        JOIN course AS c ON c.id = t.course_id
        JOIN segment AS s ON s.id = t.segment_id
        WHERE t.status <> 'done'
    """
    if task_ids is None:
        yield from conn.execute(
            source + "AND p.work_date BETWEEN ? AND ?", (first.isoformat(), last.isoformat()),
        )
        return
    for batch in batched(task_ids, QUERY_BATCH_SIZE):
        placeholders = ", ".join("?" for _ in batch)
        yield from conn.execute(source + f"AND p.task_id IN ({placeholders})", batch)


def _assignments(conn, slices, resource_id=None):
    resource_ids = defaultdict(set)
    for batch in batched({row["id"] for row in slices}, QUERY_BATCH_SIZE):
        placeholders = ", ".join("?" for _ in batch)
        for row in conn.execute(
            f"""
            SELECT task_id, resource_id FROM task_assignee WHERE task_id IN ({placeholders})
            UNION ALL
            SELECT id, room_id FROM task WHERE id IN ({placeholders}) AND room_id IS NOT NULL
            """,
            (*batch, *batch),
        ):
            if resource_id is None or row["resource_id"] == resource_id:
                resource_ids[row["task_id"]].add(row["resource_id"])
    return resource_ids


def _reschedule_tasks(calendar, slices):
    result = {}
    windows = {}
    for row in slices:
        day = row["work_date"]
        if day not in windows:
            windows[day] = calendar.work_windows(date.fromisoformat(day))
        start = datetime.fromisoformat(row["start_at"])
        end = datetime.fromisoformat(row["end_at"])
        if any(first <= start and end <= last for first, last in windows[day]):
            continue
        if row["id"] not in result:
            result[row["id"]] = {field: row[field] for field in TASK_FIELDS}
            result[row["id"]]["dates"] = set()
        result[row["id"]]["dates"].add(day)
    return {
        task_id: {**task, "dates": sorted(task["dates"])}
        for task_id, task in sorted(result.items())
    }


def range_reschedule_tasks(conn, calendar, first, last):
    return list(_reschedule_tasks(calendar, _slices(conn, first=first, last=last)).values())


def _daily_row(calendar, day, resource, override, slices, needs_reschedule):
    tasks = {}
    task_minutes = defaultdict(int)
    overlaps = set()
    active_slices = []
    for row in sorted(slices, key=lambda row: (row["start_at"], row["id"])):
        task_id = row["id"]
        start, end = row["start_at"], row["end_at"]
        active_slices = [(other, last) for other, last in active_slices if last > start]
        for other, _ in active_slices:
            if other != task_id:
                overlaps.add(tuple(sorted((other, task_id))))
        active_slices.append((task_id, end))

        if task_id not in tasks:
            tasks[task_id] = {field: row[field] for field in TASK_FIELDS}
            tasks[task_id].update(
                start=start, end=end, slices=[],
                needs_reschedule=day in needs_reschedule.get(task_id, {}).get("dates", ()),
            )
        task = tasks[task_id]
        task["end"] = max(task["end"], end)
        task["slices"].append({"start": start, "end": end})
        task_minutes[task_id] += (datetime.fromisoformat(end) - datetime.fromisoformat(start)) // MINUTE

    for task_id, minutes in task_minutes.items():
        tasks[task_id]["hours"] = minutes / 60

    global_hours = calendar.day_capacity(date.fromisoformat(day)) / 60
    capacity = min(global_hours, resource["daily_hours"], override) if resource["resource_active"] else 0
    load = sum(task_minutes.values()) / 60
    return {
        "date": day,
        "resource_id": resource["resource_id"],
        "resource_name": resource["resource_name"],
        "kind": resource["kind"],
        "resource_active": bool(resource["resource_active"]),
        "capacity": capacity,
        "load": load,
        "overload": max(0, load - capacity),
        "tasks": list(tasks.values()),
        "overlaps": [list(pair) for pair in sorted(overlaps)],
        "needs_reschedule_task_ids": sorted(task["id"] for task in tasks.values() if task["needs_reschedule"]),
    }


def capacity_report(conn, first, last, resource_id=None):
    """Return per-resource daily rows and globally affected tasks for the date range."""
    resources = conn.execute(
        """
        SELECT id AS resource_id, name AS resource_name, kind, daily_hours, active AS resource_active
        FROM resource
        WHERE ? IS NULL OR id = ?
        ORDER BY kind, id
        """,
        (resource_id, resource_id),
    ).fetchall()
    if resource_id is not None and not resources:
        raise NotFound("资源不存在")

    calendar = WorkCalendar.from_db(conn)
    slices = list(_slices(conn, first=first, last=last))
    needs_reschedule = _reschedule_tasks(calendar, slices)
    assignments = _assignments(conn, slices, resource_id)
    by_resource_day = defaultdict(list)
    for row in slices:
        for assigned_id in assignments.get(row["id"], ()):
            by_resource_day[assigned_id, row["work_date"]].append(row)

    overrides = {
        (row["resource_id"], row["date"]): row["hours"]
        for row in conn.execute(
            """
            SELECT resource_id, date, hours FROM resource_day
            WHERE date BETWEEN ? AND ? AND (? IS NULL OR resource_id = ?)
            """,
            (first.isoformat(), last.isoformat(), resource_id, resource_id),
        )
    }
    days = []
    for ordinal in range(first.toordinal(), last.toordinal() + 1):
        day = date.fromordinal(ordinal).isoformat()
        for resource in resources:
            key = resource["resource_id"], day
            days.append(_daily_row(
                calendar, day, resource, overrides.get(key, float("inf")),
                by_resource_day.get(key, ()), needs_reschedule,
            ))
    return {"days": days, "needs_reschedule_tasks": list(needs_reschedule.values())}


def _peer_slices(conn, resource_days):
    # Scope the peer lookup to dates and resources occupied by the requested tasks.
    for batch in batched(resource_days, QUERY_BATCH_SIZE):
        placeholders = ", ".join("(?, ?)" for _ in batch)
        yield from conn.execute(
            f"""
            WITH requested_days(resource_id, work_date) AS (VALUES {placeholders}),
            bookings AS (
                SELECT d.resource_id, p.task_id, p.work_date, p.start_at, p.end_at
                FROM requested_days AS d
                JOIN task_assignee AS a ON a.resource_id = d.resource_id
                JOIN task_plan_slice AS p ON p.task_id = a.task_id AND p.work_date = d.work_date
                UNION
                SELECT d.resource_id, p.task_id, p.work_date, p.start_at, p.end_at
                FROM requested_days AS d
                JOIN task AS room_task ON room_task.room_id = d.resource_id
                JOIN task_plan_slice AS p ON p.task_id = room_task.id AND p.work_date = d.work_date
            )
            SELECT {TASK_COLUMNS}, b.work_date, b.start_at, b.end_at,
                   r.id AS resource_id, r.name AS resource_name, r.kind, r.daily_hours,
                   r.active AS resource_active, rd.hours AS override_hours
            FROM bookings AS b
            JOIN task AS t ON t.id = b.task_id
            JOIN course AS c ON c.id = t.course_id
            JOIN segment AS s ON s.id = t.segment_id
            JOIN resource AS r ON r.id = b.resource_id
            LEFT JOIN resource_day AS rd ON rd.resource_id = r.id AND rd.date = b.work_date
            WHERE t.status <> 'done'
            """,
            tuple(value for pair in batch for value in pair),
        )


def _task_days(conn, calendar, target_slices):
    assignments = _assignments(conn, target_slices)
    requested_days = {
        (resource_id, row["work_date"])
        for row in target_slices
        for resource_id in assignments.get(row["id"], ())
    }
    by_resource_day = defaultdict(list)
    for row in _peer_slices(conn, requested_days):
        by_resource_day[row["work_date"], row["resource_id"]].append(row)
    needs_reschedule = _reschedule_tasks(calendar, (
        row for slices in by_resource_day.values() for row in slices
    ))
    for (day, _), slices in sorted(by_resource_day.items()):
        resource = slices[0]
        override = resource["override_hours"]
        yield _daily_row(
            calendar, day, resource, float("inf") if override is None else override,
            slices, needs_reschedule,
        )


def task_alerts(conn, task_ids):
    """Return flags for each task, including conflicts with tasks in other courses."""
    alerts = {
        task_id: {"overload": False, "overlap": False, "needs_reschedule": False, "needs_reschedule_dates": []}
        for task_id in task_ids
    }
    slices = list(_slices(conn, task_ids=alerts))
    if not slices:
        return alerts

    calendar = WorkCalendar.from_db(conn)
    for task_id, task in _reschedule_tasks(calendar, slices).items():
        alerts[task_id]["needs_reschedule"] = True
        alerts[task_id]["needs_reschedule_dates"] = task["dates"]

    for day in _task_days(conn, calendar, slices):
        if day["overload"]:
            for task in day["tasks"]:
                if task["id"] in alerts:
                    alerts[task["id"]]["overload"] = True
        for pair in day["overlaps"]:
            for task_id in pair:
                if task_id in alerts:
                    alerts[task_id]["overlap"] = True
    return alerts


def task_capacity(conn, task_id):
    """Return resource-day details covering a task's scheduled work slices."""
    slices = list(_slices(conn, task_ids=(task_id,)))
    if not slices:
        return []
    return list(_task_days(conn, WorkCalendar.from_db(conn), slices))
