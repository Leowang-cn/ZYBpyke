"""Task lists, resource details, and administrator configuration."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import db
from blueprints.auth import admin_required, current_member, login_required
from blueprints.scheduling import schedule_conflict
from services.capacity import task_alerts, task_capacity
from services.deliverables import HTML_PREFIX, batch_update_deliverables, deliverable_html, update_deliverable
from services.scheduling import SchedulingConflict, update_task_duration
from services.task_resources import batch_assign_tasks, task_assignees, update_task_resources
from services.task_status import TaskConflict, can_change_status, change_status, get_task as load_task
from services.tasks import task_page
from services.temp_tasks import create_temp_task, delete_task, update_temp_task


tasks = Blueprint("tasks", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
STATUSES = {"pending", "in_progress", "blocked", "done"}
MAX_DURATION_HOURS = 2**53 - 1

tasks.register_error_handler(SchedulingConflict, schedule_conflict)


@tasks.errorhandler(TaskConflict)
def status_conflict(error):
    return jsonify(error=error.description, **error.payload), 409


def _check_task_id(task_id):
    if not 0 < task_id <= SQLITE_MAX_INTEGER:
        raise NotFound("任务不存在")


def _add_status_fields(conn, task, actor):
    task["can_change_status"] = can_change_status(conn, task, actor)
    task["has_deliverable"] = bool(task["deliverable"].strip())


def _deliverable_fields(task, *, include_html=False):
    if include_html:
        task["deliverable_html"] = deliverable_html(task["deliverable"])
    task["deliverable"] = task["deliverable"].removeprefix(HTML_PREFIX)


def _query_integer(name, label, default=None, maximum=SQLITE_MAX_INTEGER):
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise BadRequest(f"{label}须为正整数") from error
    if not 0 < value <= maximum:
        raise BadRequest(f"{label}超出范围")
    return value


@tasks.get("/tasks")
@login_required
def list_tasks():
    course_id = _query_integer("course_id", "课程 ID")
    segment_id = _query_integer("segment_id", "段 ID")
    step_id = _query_integer("step_id", "工作流步骤 ID")
    status = request.args.get("status")
    if status is not None and status not in STATUSES:
        raise BadRequest("任务状态无效")
    unscheduled = request.args.get("unscheduled")
    if unscheduled not in (None, "0", "1"):
        raise BadRequest("未排期筛选须为 0 或 1")

    page = _query_integer("page", "页码", default=1, maximum=SQLITE_MAX_INTEGER // PAGE_SIZE)
    actor = current_member()
    with db.read() as conn:
        records = task_page(
            conn,
            course_id=course_id,
            segment_id=segment_id,
            step_id=step_id,
            status=status,
            unscheduled=unscheduled,
            offset=(page - 1) * PAGE_SIZE,
            limit=PAGE_SIZE + 1,
        )
        visible = records[:PAGE_SIZE]
        alerts = task_alerts(conn, [record["id"] for record in visible])
        for record in visible:
            record.update(alerts[record["id"]])
            _add_status_fields(conn, record, actor)
            _deliverable_fields(record)
    return jsonify(tasks=visible, page=page, has_more=len(records) > PAGE_SIZE)


@tasks.get("/tasks/<int:task_id>")
@login_required
def get_task(task_id):
    _check_task_id(task_id)
    actor = current_member()
    with db.read() as conn:
        records = task_page(conn, task_id=task_id, limit=1)
        if not records:
            raise NotFound("任务不存在")
        task = records[0]
        task.update(task_alerts(conn, [task_id])[task_id])
        _add_status_fields(conn, task, actor)
        _deliverable_fields(task, include_html=True)
        task["assignees"] = task_assignees(conn, task_id)
        task["can_add_temp"] = not task["is_temp"] and task["can_change_status"]
        task["can_edit_temp"] = task["is_temp"] and (
            actor["role"] == "admin" or can_change_status(conn, {"id": task["parent_id"]}, actor)
        )
        task["can_assign"] = actor["role"] == "admin" and not task["is_temp"]
        task["can_delete"] = actor["role"] == "admin"
        status_log = [dict(row) for row in conn.execute(
            """
            SELECT l.id, l.status, l.changed_at, l.actor_id, l.note,
                   COALESCE(NULLIF(m.display_name, ''), m.username) AS actor_name
            FROM task_status_log AS l
            LEFT JOIN member AS m ON m.id = l.actor_id
            WHERE l.task_id = ?
            ORDER BY l.id DESC
            """,
            (task_id,),
        )]
        capacity = task_capacity(conn, task_id)
    return jsonify(task=task, capacity=capacity, status_log=status_log,
                   needs_reschedule_dates=task["needs_reschedule_dates"])


def _valid_resource_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


def _resource_fields(data):
    if data.keys() - {"assignees", "room_id"}:
        raise BadRequest("请选择房间或按工种指派人员")
    if "room_id" in data and data["room_id"] is not None and not _valid_resource_id(data["room_id"]):
        raise BadRequest("请选择有效的录制棚")
    if "assignees" not in data:
        return data
    if not isinstance(data["assignees"], list):
        raise BadRequest("请按工种提交指派人员")
    assignees = {}
    for item in data["assignees"]:
        if not isinstance(item, dict) or item.keys() != {"skill_id", "resource_id"}:
            raise BadRequest("请按工种提交指派人员")
        skill_id, resource_id = item["skill_id"], item["resource_id"]
        if (
            not _valid_resource_id(skill_id) or skill_id in assignees
            or (resource_id is not None and not _valid_resource_id(resource_id))
        ):
            raise BadRequest("请选择有效且各不重复的工种和人员")
        assignees[skill_id] = resource_id
    return {**data, "assignees": assignees}


def _request_body(*, allow_empty=False):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or (not allow_empty and not data):
        raise BadRequest("请提交有效的任务字段")
    return data


def _confirmation_fields(data):
    preview = data.pop("preview", False)
    confirmation_token = data.pop("confirmation_token", None)
    if type(preview) is not bool or (
        confirmation_token is not None
        and (not isinstance(confirmation_token, str) or not confirmation_token)
    ) or (preview and confirmation_token is not None):
        raise BadRequest("请提交有效的预览或确认参数")
    return preview, confirmation_token


def _duration(hours):
    if (
        type(hours) not in (int, float) or not 0 <= hours <= MAX_DURATION_HOURS
        or hours != int(hours)
    ):
        raise BadRequest("理论用时须为非负整数小时")
    return int(hours)


@tasks.post("/tasks/<int:task_id>/status")
@login_required
def set_status(task_id):
    _check_task_id(task_id)
    data = _request_body()
    preview, token = _confirmation_fields(data)
    status = data.get("status")
    if data.keys() != {"status"} or not isinstance(status, str) or status not in STATUSES:
        raise BadRequest("请选择有效的任务状态")
    return jsonify(change_status(task_id, status, current_member(),
                                 preview=preview, confirmation_token=token))


def _temp_fields(data):
    if data.keys() - {"name", "duration_hours", "assignees", "room_id"}:
        raise BadRequest("请提交临时环节的名称、用时或资源")
    fields = _resource_fields({
        field: data[field] for field in ("room_id", "assignees") if field in data
    })
    if "name" in data:
        name = data["name"]
        if not isinstance(name, str) or not name.strip() or "\0" in name:
            raise BadRequest("请填写临时环节名称")
        try:
            name.encode("utf-8")
        except UnicodeEncodeError as error:
            raise BadRequest("临时环节名称包含无效字符") from error
        fields["name"] = name.strip()
    if "duration_hours" in data:
        fields["duration_hours"] = _duration(data["duration_hours"])
    return fields


@tasks.post("/tasks/<int:task_id>/temp")
@login_required
def create_temp(task_id):
    _check_task_id(task_id)
    data = _request_body(allow_empty=True)
    preview, token = _confirmation_fields(data)
    result = create_temp_task(task_id, _temp_fields(data), current_member(),
                              preview=preview, confirmation_token=token)
    return jsonify(result), 200 if preview else 201


@tasks.delete("/tasks/<int:task_id>")
@admin_required
def remove_task(task_id):
    _check_task_id(task_id)
    return jsonify(delete_task(task_id, current_member()))


@tasks.patch("/tasks/<int:task_id>")
@login_required
def update_task(task_id):
    _check_task_id(task_id)
    data = _request_body()
    actor = current_member()
    if data.keys() == {"deliverable"}:
        return jsonify(task=update_deliverable(task_id, data["deliverable"], actor))
    if load_task(db.get_db(), task_id)["is_temp"]:
        return jsonify(update_temp_task(task_id, _temp_fields(data), actor))
    if actor["role"] != "admin":
        raise Forbidden("仅管理员可编辑主环节")
    if "duration_hours" not in data:
        return jsonify(task=update_task_resources(task_id, _resource_fields(data)))
    if data.keys() != {"duration_hours"}:
        raise BadRequest("请单独提交任务的理论用时")
    return jsonify(task=update_task_duration(task_id, _duration(data["duration_hours"])))


def _batch_task_ids(task_ids):
    if (
        not isinstance(task_ids, list) or len(task_ids) < 2
        or not all(_valid_resource_id(task_id) for task_id in task_ids)
        or len(set(task_ids)) != len(task_ids)
    ):
        raise BadRequest("请至少选择两个不同的任务")
    return task_ids


@tasks.post("/tasks/batch/assign")
@admin_required
def batch_assign():
    data = _request_body()
    if data.keys() != {"task_ids", "assignees"}:
        raise BadRequest("请提交任务和人员指派")
    task_ids = _batch_task_ids(data["task_ids"])
    assignees = _resource_fields({"assignees": data["assignees"]})["assignees"]
    if not assignees:
        raise BadRequest("请至少设置一个工种的人员指派")
    return jsonify(batch_assign_tasks(task_ids, assignees))


@tasks.post("/tasks/batch/deliverable")
@login_required
def batch_deliverable():
    data = _request_body()
    if data.keys() != {"task_ids", "mode", "content"}:
        raise BadRequest("请提交任务、写入模式和交付物内容")
    task_ids = _batch_task_ids(data["task_ids"])
    mode = data["mode"]
    if mode not in ("overwrite", "append"):
        raise BadRequest("请选择覆盖或追加")
    return jsonify(batch_update_deliverables(task_ids, mode, data["content"], current_member()))
