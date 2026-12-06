"""Attachment listing, links, downloads, and multipart upload endpoints."""

import re
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, redirect, request
from werkzeug.exceptions import BadRequest, NotFound

from blueprints.auth import admin_required, current_member, login_required
from services import attachments as service


attachments = Blueprint("attachments", __name__, url_prefix="/api/attachments")
SQLITE_MAX_INTEGER = 2**63 - 1
OWNER_FIELDS = {"owner_type", "owner_id"}


@attachments.after_request
def prevent_caching(response):
    response.cache_control.no_store = True
    return response


def _text(value, label, max_length):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise BadRequest(f"请填写有效的{label}")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise BadRequest(f"{label}含有无效字符")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest(f"{label}含有无效字符") from error
    return value.strip()


def _positive_int(value, label, *, maximum=SQLITE_MAX_INTEGER):
    if type(value) is not int or not 1 <= value <= maximum:
        raise BadRequest(f"请选择有效的{label}")
    return value


def _query_int(name, label, default=None, *, maximum=SQLITE_MAX_INTEGER):
    value = request.args.get(name)
    if value is None:
        return _positive_int(default, label, maximum=maximum)
    try:
        integer = int(value)
    except ValueError as error:
        raise BadRequest(f"请选择有效的{label}") from error
    return _positive_int(integer, label, maximum=maximum)


def _owner_type(value):
    if value not in ("course", "task"):
        raise BadRequest("请选择附件归属类型")
    return value


def _body(fields):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() != fields:
        raise BadRequest("请提交有效的附件字段")
    return data


def _file_identity(data):
    size = _positive_int(data["size"], "文件大小（上限 5 GB）", maximum=service.MAX_UPLOAD_BYTES)
    digest = data["sha256"]
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None:
        raise BadRequest("文件指纹必须是有效的 SHA-256")
    return size, digest.lower()


def _session_id(value):
    if re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise NotFound("上传会话不存在")
    return value


def _attachment_id(value):
    if not 1 <= value <= SQLITE_MAX_INTEGER:
        raise NotFound("附件不存在")
    return value


@attachments.get("")
@login_required
def list_attachments():
    owner_type = _owner_type(request.args.get("owner_type"))
    owner_id = _query_int("owner_id", "附件归属")
    page = _query_int("page", "页码", 1, maximum=SQLITE_MAX_INTEGER // service.PAGE_SIZE)
    return jsonify(service.list_attachments(owner_type, owner_id, current_member(), page))


@attachments.post("/link")
@login_required
def create_link():
    data = _body(OWNER_FIELDS | {"name", "url"})
    owner_type = _owner_type(data["owner_type"])
    owner_id = _positive_int(data["owner_id"], "附件归属")
    name = _text(data["name"], "附件名称", 255)
    url = _text(data["url"], "链接", 4096)
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            raise ValueError
        parsed.port
    except ValueError as error:
        raise BadRequest("链接必须是有效的 HTTP 或 HTTPS 地址") from error
    return jsonify(attachment=service.create_link(owner_type, owner_id, name, url, current_member())), 201


@attachments.get("/<int:attachment_id>/download")
@login_required
def download(attachment_id):
    return redirect(service.attachment_download(_attachment_id(attachment_id), current_member()))


@attachments.delete("/<int:attachment_id>")
@admin_required
def delete(attachment_id):
    service.delete_attachment(_attachment_id(attachment_id), current_member())
    return jsonify(ok=True)


@attachments.get("/multipart")
@login_required
def list_sessions():
    return jsonify(service.list_sessions(current_member()))


@attachments.post("/multipart")
@login_required
def create_session():
    data = _body(OWNER_FIELDS | {"filename", "size", "sha256"})
    owner_type = _owner_type(data["owner_type"])
    owner_id = _positive_int(data["owner_id"], "附件归属")
    filename = _text(data["filename"], "文件名", 255)
    size, sha256 = _file_identity(data)
    return jsonify(service.create_session(owner_type, owner_id, filename, size, sha256, current_member())), 201


@attachments.post("/multipart/<session_id>/resume")
@login_required
def resume(session_id):
    size, sha256 = _file_identity(_body({"size", "sha256"}))
    return jsonify(service.resume_session(_session_id(session_id), size, sha256, current_member()))


@attachments.get("/multipart/<session_id>/part")
@login_required
def part(session_id):
    number = _query_int("number", "分片编号")
    return jsonify(url=service.sign_part(_session_id(session_id), number, current_member()))


@attachments.post("/multipart/<session_id>/complete")
@login_required
def complete(session_id):
    return jsonify(attachment=service.complete_session(_session_id(session_id), current_member()))
