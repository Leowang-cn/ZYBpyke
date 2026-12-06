"""Allocate and persist task plans against the global work calendar."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from math import isfinite
from time import time as unix_time

from werkzeug.exceptions import BadRequest, Conflict, NotFound

import db


MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)
DEFAULT_SETTINGS = {
    "work_start": "09:00",
    "work_end": "18:00",
    "lunch_start": "12:00",
    "lunch_end": "13:00",
    "weekday_hours": "8",
    "weekend_hours": "0",
}


def load_calendar_settings(conn):
    return DEFAULT_SETTINGS | {
        row["key"]: row["value"]
        for row in conn.execute("SELECT key, value FROM setting")
        if row["key"] in DEFAULT_SETTINGS
    }


class SchedulingConflict(Conflict):
    def __init__(self, description, *, blocker=None, batch_task_id=None):
        super().__init__(description)
        self.blocker_task_id = blocker["id"] if blocker is not None else None
        self.blocker_task_name = blocker["name"] if blocker is not None else None
        self.batch_task_id = batch_task_id


def _minutes(hours, *, capacity=False):
    try:
        # SQLite stores hours as REAL. Normalize input to whole minutes before scheduling.
        numeric = float(hours)
        if not isfinite(numeric) or numeric < 0:
            raise ValueError
        if capacity:
            return int(min(numeric, 24) * 60 + 1e-9)
        minutes = numeric * 60
        rounded = round(minutes)
        if abs(minutes - rounded) > 1e-9 or (numeric > 0 and not rounded):
            raise ValueError
        return rounded
    except (TypeError, ValueError, OverflowError) as error:
        if capacity:
            raise SchedulingConflict("工作日历的日容量须为有效的非负小时数") from error
        raise BadRequest("理论用时须为有效的非负数，并精确到分钟") from error


class WorkCalendar:
    """A snapshot of recurring work windows and per-date capacity overrides."""

    def __init__(self, settings=None, overrides=None):
        settings = DEFAULT_SETTINGS | (settings or {})
        try:
            work_start, lunch_start, lunch_end, work_end = (
                time.fromisoformat(settings[key])
                for key in ("work_start", "lunch_start", "lunch_end", "work_end")
            )
            if not work_start <= lunch_start <= lunch_end <= work_end or work_start == work_end:
                raise ValueError
            if any(
                value.tzinfo is not None or value.second or value.microsecond
                for value in (work_start, lunch_start, lunch_end, work_end)
            ):
                raise ValueError
        except (TypeError, ValueError) as error:
            raise SchedulingConflict("工作时段的设置无效") from error

        windows = [(work_start, lunch_start), (lunch_end, work_end)]
        self.windows = (
            [(work_start, work_end)]
            if lunch_start == lunch_end
            else [(start, end) for start, end in windows if start < end]
        )
        self.window_minutes = sum(
            (datetime.combine(date.min, end) - datetime.combine(date.min, start)) // MINUTE
            for start, end in self.windows
        )
        self.weekday_minutes = _minutes(settings["weekday_hours"], capacity=True)
        self.weekend_minutes = _minutes(settings["weekend_hours"], capacity=True)
        self.overrides = {
            day: _minutes(hours, capacity=True) for day, hours in (overrides or {}).items()
        }
        self.available_overrides = sorted(
            day for day, minutes in self.overrides.items() if minutes > 0
        )

    @classmethod
    def from_db(cls, conn):
        settings = load_calendar_settings(conn)
        try:
            overrides = {
                date.fromisoformat(row["date"]): row["hours"]
                for row in conn.execute("SELECT date, hours FROM day_capacity")
            }
        except ValueError as error:
            raise SchedulingConflict("工作日历包含无效的容量日期") from error
        return cls(settings, overrides)

    def day_capacity(self, day):
        """Return the day's configured capacity in minutes."""
        default = self.weekday_minutes if day.weekday() < 5 else self.weekend_minutes
        return self.overrides.get(day, default)

    def work_windows(self, day):
        remaining = self.day_capacity(day)
        windows = []
        for start, end in self.windows:
            if remaining <= 0:
                break
            start_at = datetime.combine(day, start)
            length = (datetime.combine(day, end) - start_at) // MINUTE
            occupied = min(remaining, length)
            windows.append((start_at, start_at + occupied * MINUTE))
            remaining -= occupied
        return windows

    def _days(self, first):
        if not self.windows:
            return
        if not (self.weekday_minutes or self.weekend_minutes):
            index = bisect_left(self.available_overrides, first)
            yield from self.available_overrides[index:]
            return

        day = first
        while True:
            yield day
            if day == date.max:
                break
            day += DAY

    def available_windows(self, requested_start):
        for day in self._days(requested_start.date()):
            for start, end in self.work_windows(day):
                start = max(start, requested_start)
                if start < end:
                    yield start, end

    def advance(self, requested_start, hours):
        remaining = _minutes(hours) or 60
        if remaining > self.window_minutes * ((date.max - requested_start.date()).days + 1):
            raise SchedulingConflict("工作日历在起点之后没有足够的可用工时")
        slices = []
        for start, window_end in self.available_windows(requested_start):
            occupied = min(remaining, (window_end - start) // MINUTE)
            end = start + occupied * MINUTE
            slices.append((start, end))
            remaining -= occupied
            if not remaining:
                return slices[0][0], end, slices
        raise SchedulingConflict("工作日历在起点之后没有足够的可用工时")


def advance(requested_start, hours, calendar=None):
    """Return the first start, final end, and half-open work slices."""
    return (calendar or WorkCalendar()).advance(requested_start, hours)


def _task(conn, task_id):
    task = conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise NotFound("环节任务不存在")
    return task


def _main_task(task):
    if task["is_temp"]:
        raise BadRequest("请选择主环节，临时环节随所属主环节排期")
    return task


def _segment_tasks(conn, segment_id):
    tasks = conn.execute(
        """
        SELECT t.* FROM task AS t JOIN workflow_step AS s ON s.id = t.step_id
        WHERE t.segment_id = ?
        ORDER BY s.sort, s.id, t.id
        """,
        (segment_id,),
    )
    mains = []
    temporary = defaultdict(list)
    for task in tasks:
        if task["is_temp"]:
            temporary[task["parent_id"]].append(task)
        else:
            mains.append(task)
    return mains, temporary


def _check_predecessors(predecessors, start):
    for task in predecessors:
        if task["plan_start_at"] is None or task["plan_end_at"] is None:
            raise SchedulingConflict(f"前序环节尚未排期：{task['name']}", blocker=task)

    if predecessors:
        latest = max(predecessors, key=lambda task: task["plan_end_at"])
        if start < datetime.fromisoformat(latest["plan_end_at"]):
            raise SchedulingConflict(
                f"计划开始时间早于前序环节结束时间：{latest['name']}", blocker=latest,
            )


def _format(value):
    return value.isoformat(sep=" ", timespec="minutes")


def _save_plan(conn, task, plan, now):
    start, end, slices = plan
    start_at, end_at = _format(start), _format(end)
    conn.execute(
        "UPDATE task SET plan_start_at = ?, plan_end_at = ?, updated_at = ? WHERE id = ?",
        (start_at, end_at, now, task["id"]),
    )
    conn.execute("DELETE FROM task_plan_slice WHERE task_id = ?", (task["id"],))
    conn.executemany(
        """
        INSERT INTO task_plan_slice (task_id, work_date, start_at, end_at)
        VALUES (?, ?, ?, ?)
        """,
        (
            (task["id"], first.date().isoformat(), _format(first), _format(last))
            for first, last in slices
        ),
    )
    return {
        "id": task["id"],
        "segment_id": task["segment_id"],
        "plan_start_at": start_at,
        "plan_end_at": end_at,
    }


def _schedule_children(conn, calendar, children, parent_end, now):
    updated = []
    latest_end = parent_end
    for child in children:
        plan = calendar.advance(parent_end, child["duration_hours"])
        updated.append(_save_plan(conn, child, plan, now))
        latest_end = max(latest_end, plan[1])
    return updated, latest_end


def _schedule_chain(conn, calendar, mains, temporary, cursor, now):
    updated = []
    first_end = None
    for main in mains:
        plan = calendar.advance(cursor, main["duration_hours"])
        updated.append(_save_plan(conn, main, plan, now))
        if first_end is None:
            first_end = plan[1]
        children, cursor = _schedule_children(conn, calendar, temporary[main["id"]], plan[1], now)
        updated.extend(children)
    return updated, first_end


def _recompute_segment(conn, calendar, segment_id, anchor_task_id, requested_start):
    mains, temporary = _segment_tasks(conn, segment_id)
    if not mains:
        raise SchedulingConflict("该段没有可排期的主环节")
    if anchor_task_id is None:
        anchor_task_id = mains[0]["id"]
    anchor_index = next(
        index for index, task in enumerate(mains) if task["id"] == anchor_task_id
    )
    # Validate the effective start after skipping non-working time.
    first_window = next(calendar.available_windows(requested_start), None)
    if first_window is None:
        raise SchedulingConflict("工作日历在起点之后没有可用工作时段")
    predecessors = [
        task
        for main in mains[:anchor_index]
        for task in [main, *temporary[main["id"]]]
    ]
    actual_start = first_window[0]
    _check_predecessors(predecessors, actual_start)

    return _schedule_chain(conn, calendar, mains[anchor_index:], temporary, actual_start, int(unix_time()))


def reschedule_after_parent(conn, parent, now):
    """Replan temporary children and later steps from the parent's saved finish."""
    if parent["plan_end_at"] is None:
        return
    mains, temporary = _segment_tasks(conn, parent["segment_id"])
    parent_index = next(index for index, main in enumerate(mains) if main["id"] == parent["id"])
    following = mains[parent_index + 1:]
    children = temporary[parent["id"]]
    if not children and not following:
        return
    calendar = WorkCalendar.from_db(conn)
    _, cursor = _schedule_children(
        conn, calendar, children, datetime.fromisoformat(parent["plan_end_at"]), now,
    )
    _schedule_chain(conn, calendar, following, temporary, cursor, now)


def schedule_segment(segment_id, start):
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM segment WHERE id = ?", (segment_id,)).fetchone() is None:
            raise NotFound("段不存在")
        updated, _ = _recompute_segment(conn, WorkCalendar.from_db(conn), segment_id, None, start)
        return updated


def schedule_task(task_id, start):
    with db.tx() as conn:
        task = _main_task(_task(conn, task_id))
        updated, _ = _recompute_segment(
            conn, WorkCalendar.from_db(conn), task["segment_id"], task_id, start,
        )
        return updated


def batch_schedule(task_ids, start):
    if not task_ids:
        raise BadRequest("请选择需要批量排期的环节")
    with db.tx() as conn:
        tasks = [_main_task(_task(conn, task_id)) for task_id in task_ids]
        step_id = tasks[0]["step_id"]
        if any(task["step_id"] != step_id for task in tasks):
            raise BadRequest("批量排期须选择同一工作流步骤生成的环节")
        if len({task["segment_id"] for task in tasks}) != len(tasks):
            raise BadRequest("批量排期须选择不同段中的环节")

        calendar = WorkCalendar.from_db(conn)
        updated = []
        cursor = start
        for task in tasks:
            try:
                planned, cursor = _recompute_segment(
                    conn, calendar, task["segment_id"], task["id"], cursor,
                )
            except SchedulingConflict as error:
                error.batch_task_id = task["id"]
                raise
            updated.extend(planned)
        return updated


def update_task_duration(task_id, hours):
    _minutes(hours)
    with db.tx() as conn:
        task = _main_task(_task(conn, task_id))
        conn.execute(
            "UPDATE task SET duration_hours = ?, updated_at = ? WHERE id = ?",
            (hours, int(unix_time()), task_id),
        )
        if task["plan_start_at"] is not None:
            _recompute_segment(
                conn, WorkCalendar.from_db(conn), task["segment_id"], task_id,
                datetime.fromisoformat(task["plan_start_at"]),
            )
        return dict(_task(conn, task_id))
