"""Read and manage the segments of a course."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound

from blueprints.auth import admin_required, current_member, login_required
from services import segments as service


segments = Blueprint("segments", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
EDITABLE_FIELDS = {"title", "sort", "notes"}
CREATE_FIELDS = EDITABLE_FIELDS | {"course_id", "segment_type_id"}


def _valid_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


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


def _fields(data, allowed):
    if not isinstance(data, dict) or not data or data.keys() - allowed:
        raise BadRequest("提交的段字段不正确")

    if "title" in data:
        title = data["title"]
        if not isinstance(title, str) or not title.strip() or "\0" in title:
            raise BadRequest("请填写有效的段名称")
        data["title"] = title.strip()
    if "notes" in data and not isinstance(data["notes"], str):
        raise BadRequest("段备注须为文本")
    try:
        data.get("title", "").encode("utf-8")
        data.get("notes", "").encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest("段名称或备注包含无效字符") from error

    if "sort" in data:
        sort = data["sort"]
        if type(sort) is not int or not 0 <= sort <= service.MAX_SORT:
            raise BadRequest("段顺序须为非负整数")
    return data


def _create_fields(allowed):
    data = _fields(request.get_json(silent=True), allowed)
    if not _valid_id(data.get("segment_type_id")):
        raise BadRequest("请选择有效的段类型")
    if "title" not in data:
        raise BadRequest("请填写段名称")
    data.setdefault("notes", "")
    return data


def _distinct_ids(values):
    return (
        isinstance(values, list) and len(values) >= 2
        and all(_valid_id(value) for value in values) and len(set(values)) == len(values)
    )


def _batch_course_ids(data):
    course_ids = data.pop("course_ids", None)
    if not _distinct_ids(course_ids):
        raise BadRequest("请选择至少两门不同的有效课程")
    return course_ids


@segments.get("/segments")
@login_required
def list_segments():
    course_id = _query_integer("course_id", "课程 ID")
    page = _query_integer("page", "页码", default=1, maximum=SQLITE_MAX_INTEGER // PAGE_SIZE)
    records = service.segment_page(course_id, (page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
    return jsonify(segments=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@segments.post("/segments")
@admin_required
def create():
    data = _create_fields(CREATE_FIELDS)
    if not _valid_id(data.get("course_id")):
        raise BadRequest("请选择有效的课程")
    data.setdefault("sort", None)
    segment = service.create_segment(**data, actor_id=current_member()["id"])
    return jsonify(segment=segment), 201


@segments.post("/segments/batch")
@admin_required
def create_batch():
    data = _create_fields((CREATE_FIELDS - {"sort"}) | {"course_ids", "count"})
    if "course_ids" in data:
        if "course_id" in data:
            raise BadRequest("请使用统一的课程选择方式")
        course_ids = _batch_course_ids(data)
        data.setdefault("count", 1)
    else:
        course_id = data.pop("course_id", None)
        if not _valid_id(course_id):
            raise BadRequest("请选择有效的课程")
        course_ids = [course_id]

    count = data.get("count")
    if type(count) is not int or not 1 <= count <= service.MAX_SEGMENTS_PER_COURSE:
        raise BadRequest(f"每门课的建段数量须为 1 到 {service.MAX_SEGMENTS_PER_COURSE} 的整数")
    records = service.create_segment_batch(course_ids=course_ids, **data, actor_id=current_member()["id"])
    return jsonify(segments=records), 201


@segments.post("/segments/batch/common")
@admin_required
def list_common():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() != {"course_ids"}:
        raise BadRequest("请选择至少两门不同的有效课程")
    return jsonify(segments=service.common_segments(_batch_course_ids(data)))


@segments.patch("/segments/batch")
@admin_required
def update_batch():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("提交的段字段不正确")
    course_ids = _batch_course_ids(data)
    segment_ids = data.pop("segment_ids", None)
    if not _distinct_ids(segment_ids) or len(segment_ids) != len(course_ids):
        raise BadRequest("请选择每门课程中匹配的段")
    match = data.pop("match", None)
    if (
        not isinstance(match, dict) or match.keys() != {"title", "segment_type_id"}
        or not isinstance(match["title"], str) or not _valid_id(match["segment_type_id"])
    ):
        raise BadRequest("请选择要修改的共同段")
    try:
        match["title"].encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest("共同段名称包含无效字符") from error
    fields = _fields(data, EDITABLE_FIELDS)
    count = service.update_common_segments(course_ids, segment_ids, match, fields)
    return jsonify(updated_count=count)


@segments.patch("/segments/<int:segment_id>")
@admin_required
def update(segment_id):
    if not _valid_id(segment_id):
        raise NotFound("段不存在")
    segment = service.update_segment(segment_id, _fields(request.get_json(silent=True), EDITABLE_FIELDS))
    return jsonify(segment=segment)


@segments.delete("/segments/<int:segment_id>")
@admin_required
def delete(segment_id):
    if not _valid_id(segment_id):
        raise NotFound("段不存在")
    service.delete_segment(segment_id, current_member()["id"])
    return "", 204
