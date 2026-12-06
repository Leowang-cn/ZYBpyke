"""Academic subject and segment type APIs."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound

from blueprints.auth import admin_required, login_required, valid_credential
from services import segment_types as service


segment_types = Blueprint("segment_types", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
MAX_SORT = 2**53 - 1


def _page_number():
    try:
        page = int(request.args.get("page", 1))
    except ValueError as error:
        raise BadRequest("页码必须是正整数") from error
    if not 1 <= page <= SQLITE_MAX_INTEGER // PAGE_SIZE:
        raise BadRequest("页码超出范围")
    return page


def _json_fields(allowed, required=()):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or data.keys() - allowed:
        raise BadRequest("提交的字段不正确")
    if not data.keys() >= set(required):
        raise BadRequest("请填写必填字段")
    if "name" in data:
        name = data["name"]
        if not valid_credential(name) or not name.strip() or "\0" in name:
            raise BadRequest("请填写有效的名称")
        data["name"] = name.strip()
    if "sort" in data:
        sort = data["sort"]
        if type(sort) is not int or not 0 <= sort <= MAX_SORT:
            raise BadRequest("排序须为非负整数")
    return data


def _valid_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


@segment_types.get("/subjects")
@login_required
def list_subjects():
    page = _page_number()
    records = service.subject_page((page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
    return jsonify(subjects=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@segment_types.post("/subjects")
@admin_required
def create_subject():
    data = _json_fields({"name", "sort"}, {"name"})
    return jsonify(subject=service.create_subject(data["name"], data.get("sort", 0))), 201


@segment_types.get("/segment-types")
@login_required
def list_segment_types():
    page = _page_number()
    subject_id = request.args.get("subject_id")
    if subject_id not in (None, ""):
        try:
            subject_id = int(subject_id)
        except ValueError as error:
            raise BadRequest("请选择有效的学科") from error
        if not _valid_id(subject_id):
            raise BadRequest("请选择有效的学科")
    else:
        subject_id = None

    records = service.segment_type_page(subject_id, (page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
    return jsonify(segment_types=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@segment_types.post("/segment-types")
@admin_required
def create_segment_type():
    data = _json_fields({"subject_id", "name", "workflow_id", "sort"}, {"subject_id", "name", "workflow_id"})
    if not _valid_id(data["subject_id"]) or not _valid_id(data["workflow_id"]):
        raise BadRequest("请选择有效的学科和工作流")

    record = service.create_segment_type(
        data["subject_id"], data["name"], data["workflow_id"], data.get("sort", 0)
    )
    return jsonify(segment_type=record), 201


@segment_types.patch("/segment-types/<int:segment_type_id>")
@admin_required
def update_segment_type(segment_type_id):
    if not _valid_id(segment_type_id):
        raise NotFound("段类型不存在")

    data = _json_fields({"name", "sort", "workflow_id"})
    data.pop("workflow_id", None)
    return jsonify(segment_type=service.update_segment_type(segment_type_id, data))
