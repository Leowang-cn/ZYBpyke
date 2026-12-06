from datetime import datetime

import db
from services import stats
from test_scheduling import login, setup


class _FrozenClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 7, 14, 0, tzinfo=tz)


def _get_stats(client, scope, scope_id=1):
    result = client.get("/api/stats", query_string={"scope": scope, "id": scope_id})
    assert result.status_code == 200, result.json
    return result.json


def _board_counts(client, **scope_filter):
    tasks = client.get("/api/tasks", query_string=scope_filter).json["tasks"]
    return {
        status: sum(task["status"] == status for task in tasks)
        for status in ("pending", "in_progress", "blocked", "done")
    }


def test_stats_match_board_counts_and_include_temporary_tasks(setup, monkeypatch):
    app, client, headers = setup
    monkeypatch.setattr(stats, "datetime", _FrozenClock)
    child = client.post("/api/tasks/1/temp", headers=headers, json={"name": "补录"}).json["task"]
    with app.app_context(), db.tx() as conn:
        conn.executemany(
            "UPDATE task SET status = ?, plan_start_at = ?, plan_end_at = ? WHERE id = ?",
            [
                ("done", "2026-12-07 09:00", "2026-12-07 10:00", 1),
                ("in_progress", "2026-12-07 10:00", "2026-12-07 13:00", 2),
                ("blocked", "2026-12-07 13:00", "2026-12-07 14:00", 3),
                ("pending", None, "2026-12-07 13:00", 4),
                ("pending", "2026-12-07 13:00", "2026-12-07 15:00", 5),
                ("pending", "2026-12-07 10:00", "2026-12-07 13:59", child["id"]),
            ],
        )
    new_course = client.post("/api/courses", headers=headers, json={
        "subject_id": 1, "title": "另一课程", "launch_date": "2026-12-21",
    }).json["course"]
    result = client.post("/api/segments", headers=headers, json={
        "course_id": new_course["id"], "segment_type_id": 1, "title": "未排期段",
    })
    assert result.status_code == 201

    reader = app.test_client()
    login(reader, "reader")
    for scope, filters, total in (
        ("subject", {}, 10),
        ("course", {"course_id": 1}, 7),
        ("segment", {"segment_id": 1}, 4),
    ):
        report = _get_stats(reader, scope)
        assert report["counts"] == _board_counts(reader, **filters)
        assert report["total"] == total
        assert report["completion_rate"] == 1 / total
        assert report["overdue_count"] == 2

    result = _get_stats(reader, "segment", 2)
    assert result["counts"] == _board_counts(reader, segment_id=2)
    assert result["overdue_count"] == 0


def test_course_plan_and_actual_completion_use_distinct_dates(setup):
    app, client, _ = setup
    unfinished = _get_stats(client, "course")["schedule"]
    assert unfinished["unscheduled"]
    assert unfinished["in_progress"]
    assert unfinished["plan_completed_at"] is None
    assert unfinished["actual_completed_at"] is None

    with app.app_context(), db.tx() as conn:
        conn.execute("""
            UPDATE task SET status = 'done',
                   plan_start_at = '2026-12-20 09:00', plan_end_at = '2026-12-20 10:00'
        """)
        conn.executemany(
            "INSERT INTO task_status_log (task_id, status, changed_at) VALUES (?, 'done', ?)",
            [(task_id, "2026-12-20 10:01") for task_id in range(1, 7)],
        )
        conn.executemany(
            "INSERT INTO task_status_log (task_id, status, changed_at) VALUES (1, ?, ?)",
            [("in_progress", "2026-12-22 12:00"), ("done", "2026-12-22 14:00")],
        )
    result = _get_stats(client, "course")
    assert result["counts"]["done"] == result["total"]
    assert result["schedule"] == {
        "launch_date": "2026-12-20",
        "plan_completed_at": "2026-12-20 10:00",
        "actual_completed_at": "2026-12-22 14:00",
        "unscheduled": False,
        "in_progress": False,
        "delay_days": 0,
        "overdue_days": 2,
    }


def test_empty_scope_and_validation(setup):
    app, client, headers = setup
    assert app.test_client().get("/api/stats?scope=subject&id=1").status_code == 401
    assert client.get("/api/stats?scope=all&id=1").status_code == 400
    assert client.get("/api/stats?scope=course&id=0").status_code == 400
    assert client.get("/api/stats?scope=segment&id=99999").status_code == 404

    response = client.post("/api/courses", headers=headers, json={
        "subject_id": 1, "title": "空课程", "launch_date": "2026-12-08",
    })
    assert response.status_code == 201
    summary = _get_stats(client, "course", response.json["course"]["id"])
    assert summary["counts"] == dict.fromkeys(("pending", "in_progress", "blocked", "done"), 0)
    assert summary["total"] == summary["completion_rate"] == summary["overdue_count"] == 0
    assert summary["schedule"]["plan_completed_at"] is None
    assert summary["schedule"]["actual_completed_at"] is None
