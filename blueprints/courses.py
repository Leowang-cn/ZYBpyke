"""Course management HTTP endpoints."""

from datetime import date

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound

from blueprints.auth import admin_required, current_member, login_required
from services import courses as service


courses = Blueprint("courses", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
COURSE_FIELDS = {"subject_id", "title", "launch_date", "notes"}


def _valid_id(value):
    return type(value) is int and 0 < value <= SQLITE_MAX_INTEGER


def _text(value, label, *, allow_empty=False):
    if not isinstance(value, str) or "\0" in value or (not allow_empty and not value.strip()):
        raise BadRequest(f"请填写有效的{label}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest(f"{label}包含无效字符") from error
    return value if allow_empty else value.strip()


def _course_fields(allowed, required=()):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or data.keys() - allowed:
        raise BadRequest("提交的课程字段不正确")
    if not data.keys() >= set(required):
        raise BadRequest("请填写学科、课程名称和目标上架日")
    if "subject_id" in data and not _valid_id(data["subject_id"]):
        raise BadRequest("请选择有效的学科")
    if "title" in data:
        data["title"] = _text(data["title"], "课程名称")
    if "notes" in data:
        data["notes"] = _text(data["notes"], "备注", allow_empty=True)
    if "launch_date" in data:
        value = data["launch_date"]
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError) as error:
            raise BadRequest("目标上架日须为有效的 YYYY-MM-DD 日期") from error
        if parsed.isoformat() != value:
            raise BadRequest("目标上架日须为有效的 YYYY-MM-DD 日期")
    return data


def _search_filters():
    subject_id = request.args.get("subject_id")
    if subject_id is not None:
        try:
            subject_id = int(subject_id)
        except ValueError as error:
            raise BadRequest("请选择有效的学科") from error
        if not _valid_id(subject_id):
            raise BadRequest("请选择有效的学科")
    keyword = _text(request.args.get("q", ""), "搜索关键词", allow_empty=True).strip()
    return subject_id, keyword


@courses.get("/courses")
@login_required
def list_courses():
    try:
        page = int(request.args.get("page", "1"))
    except ValueError as error:
        raise BadRequest("页码无效") from error
    if not 1 <= page <= SQLITE_MAX_INTEGER // PAGE_SIZE:
        raise BadRequest("页码超出范围")
    subject_id, keyword = _search_filters()
    rows = service.course_page(subject_id, (page - 1) * PAGE_SIZE, PAGE_SIZE + 1, keyword=keyword)
    return jsonify(courses=rows[:PAGE_SIZE], page=page, has_more=len(rows) > PAGE_SIZE)


@courses.get("/courses/selection")
@admin_required
def select_courses():
    subject_id, keyword = _search_filters()
    if subject_id is None:
        raise BadRequest("请选择有效的学科")
    return jsonify(course_ids=service.matching_course_ids(subject_id, keyword))


@courses.post("/courses")
@admin_required
def create_course():
    fields = _course_fields(COURSE_FIELDS, ("subject_id", "title", "launch_date"))
    course, = service.create_courses(
        fields["subject_id"], [fields["title"]], fields["launch_date"], fields.get("notes", "")
    )
    return jsonify(course=course), 201


@courses.post("/courses/batch")
@admin_required
def create_batch():
    fields = _course_fields(
        COURSE_FIELDS | {"count"}, ("subject_id", "title", "launch_date", "count"),
    )
    count = fields["count"]
    if type(count) is not int or not 1 <= count <= 100:
        raise BadRequest("批量建课数量须为 1 到 100 的整数")
    title = fields["title"]
    titles = [f"{title} {number}" for number in range(1, count + 1)] if count > 1 else [title]
    return jsonify(courses=service.create_courses(
        fields["subject_id"], titles, fields["launch_date"], fields.get("notes", "")
    )), 201


@courses.get("/courses/<int:course_id>")
@login_required
def get_course(course_id):
    if not _valid_id(course_id):
        raise NotFound("课程不存在")
    return jsonify(course=service.get_course(course_id))


@courses.patch("/courses/<int:course_id>")
@admin_required
def update_course(course_id):
    if not _valid_id(course_id):
        raise NotFound("课程不存在")
    return jsonify(course=service.update_course(course_id, _course_fields(COURSE_FIELDS)))


@courses.delete("/courses/<int:course_id>")
@admin_required
def delete_course(course_id):
    if not _valid_id(course_id):
        raise NotFound("课程不存在")
    service.delete_course(course_id, current_member()["id"])
    return "", 204
