"""Members, skills, and personnel and studio resource APIs."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from blueprints.auth import admin_required, login_required, validate_new_password
from services import members as service


members = Blueprint("members", __name__, url_prefix="/api")
PAGE_SIZE = 50
SQLITE_MAX_INTEGER = 2**63 - 1
MEMBER_FIELDS = {"display_name", "group_name", "role", "active", "skill_ids"}


@members.errorhandler(BadRequest)
@members.errorhandler(Conflict)
@members.errorhandler(NotFound)
def request_error(error):
    return jsonify(error=error.description), error.code


def _json_fields(allowed):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or data.keys() - allowed:
        raise BadRequest("提交的字段不正确")
    return data


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise BadRequest(f"请填写{label}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest(f"{label}包含无效字符") from error
    return value.strip()


def _bool(value, label):
    if not isinstance(value, bool):
        raise BadRequest(f"{label}应为布尔值")
    return value


def _member_fields(data):
    fields = {key: data[key] for key in MEMBER_FIELDS if key in data}
    if "display_name" in fields:
        fields["display_name"] = _text(fields["display_name"], "姓名")
    if "group_name" in fields and fields["group_name"] not in (*service.GROUPS, ""):
        raise BadRequest("请选择成员所属的组")
    if "role" in fields and fields["role"] not in ("admin", "member"):
        raise BadRequest("请选择有效的角色")
    if "active" in fields:
        fields["active"] = _bool(fields["active"], "账号状态")
    if "skill_ids" in fields:
        skill_ids = fields["skill_ids"]
        if not isinstance(skill_ids, list) or not all(
            type(skill_id) is int and 0 < skill_id <= SQLITE_MAX_INTEGER
            for skill_id in skill_ids
        ):
            raise BadRequest("请选择有效的工种")
        fields["skill_ids"] = sorted(set(skill_ids))
    return fields


def _password(data):
    try:
        return validate_new_password(data.get("password"))
    except ValueError as error:
        raise BadRequest(str(error)) from error


def _page_number():
    try:
        page = int(request.args.get("page", 1))
    except ValueError as error:
        raise BadRequest("页码必须是正整数") from error
    if not 1 <= page <= SQLITE_MAX_INTEGER // PAGE_SIZE:
        raise BadRequest("页码超出范围")
    return page


def _id_in_range(record_id, label):
    if not 0 < record_id <= SQLITE_MAX_INTEGER:
        raise NotFound(f"{label}不存在")


@members.get("/members")
@admin_required
def list_members():
    page = _page_number()
    records = service.member_page((page - 1) * PAGE_SIZE, PAGE_SIZE + 1)
    return jsonify(members=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@members.post("/members")
@admin_required
def create_member():
    data = _json_fields(MEMBER_FIELDS | {"username", "password"})
    fields = _member_fields(data)
    fields["username"] = _text(data.get("username"), "用户名")
    if not fields.get("display_name"):
        raise BadRequest("请填写姓名")
    if not fields.get("group_name"):
        raise BadRequest("请选择成员所属的组")
    fields.setdefault("role", "member")
    fields.setdefault("active", True)
    skill_ids = fields.pop("skill_ids", [])
    member = service.create_member(fields, _password(data), skill_ids)
    return jsonify(member=member), 201


@members.patch("/members/<int:member_id>")
@admin_required
def update_member(member_id):
    _id_in_range(member_id, "成员")
    fields = _member_fields(_json_fields(MEMBER_FIELDS))
    return jsonify(member=service.update_member(member_id, fields))


@members.post("/members/<int:member_id>/reset-password")
@admin_required
def reset_password(member_id):
    _id_in_range(member_id, "成员")
    service.reset_password(member_id, _password(_json_fields({"password"})))
    return jsonify(ok=True)


@members.get("/skills")
@login_required
def list_skills():
    return jsonify(skills=service.skill_list())


@members.post("/skills")
@admin_required
def create_skill():
    name = _text(_json_fields({"name"})["name"], "工种名称")
    return jsonify(skill=service.create_skill(name)), 201


@members.patch("/skills/<int:skill_id>")
@admin_required
def update_skill(skill_id):
    _id_in_range(skill_id, "工种")
    name = _text(_json_fields({"name"})["name"], "工种名称")
    return jsonify(skill=service.update_skill(skill_id, name))


@members.get("/resources")
@login_required
def list_resources():
    page = _page_number()
    kind = request.args.get("kind")
    if kind not in (None, "person", "equipment"):
        raise BadRequest("资源类型必须是人员或录制棚")
    records = service.resource_page((page - 1) * PAGE_SIZE, PAGE_SIZE + 1, kind)
    return jsonify(resources=records[:PAGE_SIZE], page=page, has_more=len(records) > PAGE_SIZE)


@members.patch("/resources/<int:resource_id>")
@admin_required
def update_resource(resource_id):
    _id_in_range(resource_id, "资源")
    fields = _json_fields({"active", "daily_hours"})
    if "active" in fields:
        fields["active"] = _bool(fields["active"], "资源状态")
    if "daily_hours" in fields:
        hours = fields["daily_hours"]
        if type(hours) not in (int, float) or not 0 <= hours <= 24:
            raise BadRequest("日可用工时须在 0 到 24 小时之间")
    return jsonify(resource=service.update_resource(resource_id, fields))
