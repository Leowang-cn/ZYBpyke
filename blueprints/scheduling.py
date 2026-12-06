"""Scheduling requests use the site's local wall clock."""

from datetime import datetime

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from blueprints.auth import admin_required
from services import scheduling as service


scheduling = Blueprint("scheduling", __name__, url_prefix="/api")
SQLITE_MAX_INTEGER = 2**63 - 1


@scheduling.errorhandler(service.SchedulingConflict)
def schedule_conflict(error):
    result = {"error": error.description}
    if error.blocker_task_id is not None:
        result["blocker_task_id"] = error.blocker_task_id
        result["blocker_task_name"] = error.blocker_task_name
    if error.batch_task_id is not None:
        result["batch_task_id"] = error.batch_task_id
    return jsonify(result), 409


def _schedule_request(target):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() != {target, "start"}:
        raise BadRequest("请提交排期对象和开始时间")
    value = data["start"]
    try:
        start = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except (ValueError, TypeError) as error:
        raise BadRequest("开始时间须采用 YYYY-MM-DD HH:MM") from error
    if len(value) != 16 or value != start.isoformat(sep=" ", timespec="minutes"):
        raise BadRequest("开始时间须采用 YYYY-MM-DD HH:MM")
    if start.minute:
        raise BadRequest("开始时间须选择整点")
    return data[target], start


def _valid_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


@scheduling.post("/schedule/segment")
@admin_required
def schedule_segment():
    segment_id, start = _schedule_request("segment_id")
    if not _valid_id(segment_id):
        raise BadRequest("请选择有效的段")
    return jsonify(tasks=service.schedule_segment(segment_id, start))


@scheduling.post("/schedule/task")
@admin_required
def schedule_task():
    task_id, start = _schedule_request("task_id")
    if not _valid_id(task_id):
        raise BadRequest("请选择有效的任务")
    return jsonify(tasks=service.schedule_task(task_id, start))


@scheduling.post("/tasks/batch/schedule")
@admin_required
def schedule_batch():
    task_ids, start = _schedule_request("task_ids")
    if not isinstance(task_ids, list) or not task_ids or not all(map(_valid_id, task_ids)):
        raise BadRequest("请选择有效的任务")
    if len(set(task_ids)) != len(task_ids):
        raise BadRequest("批量排期的任务不能重复")
    return jsonify(tasks=service.batch_schedule(task_ids, start))
