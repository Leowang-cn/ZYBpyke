"""HTTP endpoints for workflow and step configuration."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound

from blueprints.auth import admin_required, current_member, login_required, valid_credential
from services import workflows as service


workflows = Blueprint("workflows", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
STEP_FIELDS = {
    "name", "sort", "duration_hours", "needs_room", "primary_skill_id", "participant_skill_ids",
}


def _json_fields(allowed, required=()):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or data.keys() - allowed:
        raise BadRequest("提交的字段不正确")
    if not data.keys() >= set(required):
        raise BadRequest("请填写必填字段")
    return data


def _name(value):
    if not valid_credential(value) or not value.strip() or "\0" in value:
        raise BadRequest("请填写有效的名称")
    return value.strip()


def _valid_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


def _step_fields(data):
    if "name" in data:
        data["name"] = _name(data["name"])
    if "sort" in data:
        sort = data["sort"]
        if type(sort) is not int or not 0 <= sort <= service.MAX_STEP_INTEGER:
            raise BadRequest("环节顺序须为非负整数")
    if "duration_hours" in data:
        hours = data["duration_hours"]
        if (
            type(hours) not in (int, float)
            or not 0 <= hours <= service.MAX_STEP_INTEGER
            or hours != int(hours)
        ):
            raise BadRequest("理论用时须为非负整数小时")
        data["duration_hours"] = int(hours)
    if "needs_room" in data and not isinstance(data["needs_room"], bool):
        raise BadRequest("是否需要棚须为布尔值")
    if "primary_skill_id" in data and not _valid_id(data["primary_skill_id"]):
        raise BadRequest("请选择一个主责工种")
    if "participant_skill_ids" in data:
        skill_ids = data["participant_skill_ids"]
        if not isinstance(skill_ids, list) or not all(map(_valid_id, skill_ids)):
            raise BadRequest("请选择有效的参与工种")
        if len(set(skill_ids)) != len(skill_ids):
            raise BadRequest("参与工种不能重复")
    return data


@workflows.get("/workflows")
@login_required
def list_workflows():
    try:
        page = int(request.args.get("page", 1))
    except ValueError as error:
        raise BadRequest("页码必须是正整数") from error
    if not 1 <= page <= SQLITE_MAX_INTEGER // PAGE_SIZE:
        raise BadRequest("页码超出范围")
    records = service.workflow_page((page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
    return jsonify(workflows=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@workflows.post("/workflows")
@admin_required
def create_workflow():
    data = _json_fields({"name"}, {"name"})
    return jsonify(workflow=service.create_workflow(_name(data["name"]))), 201


@workflows.get("/workflows/<int:workflow_id>")
@login_required
def get_workflow(workflow_id):
    if not _valid_id(workflow_id):
        raise NotFound("工作流不存在")
    return jsonify(workflow=service.get_workflow(workflow_id))


@workflows.patch("/workflows/<int:workflow_id>")
@admin_required
def update_workflow(workflow_id):
    if not _valid_id(workflow_id):
        raise NotFound("工作流不存在")
    data = _json_fields({"name"}, {"name"})
    return jsonify(workflow=service.update_workflow(workflow_id, _name(data["name"])))


@workflows.post("/workflows/<int:workflow_id>/steps")
@admin_required
def create_step(workflow_id):
    if not _valid_id(workflow_id):
        raise NotFound("工作流不存在")
    data = _json_fields(STEP_FIELDS, {"name", "primary_skill_id"})
    return jsonify(step=service.create_step(workflow_id, _step_fields(data))), 201


@workflows.patch("/workflow-steps/<int:step_id>")
@admin_required
def update_step(step_id):
    if not _valid_id(step_id):
        raise NotFound("环节不存在")
    return jsonify(step=service.update_step(step_id, _step_fields(_json_fields(STEP_FIELDS))))


@workflows.delete("/workflow-steps/<int:step_id>")
@admin_required
def delete_step(step_id):
    if not _valid_id(step_id):
        raise NotFound("环节不存在")
    service.delete_step(step_id, current_member()["id"])
    return "", 204
