"""Member sessions and CSRF protection for API writes."""

import hmac
import secrets
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

import db

auth = Blueprint("auth", __name__, url_prefix="/api")


def password_stamp(password_hash):
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.digest(key, password_hash.encode(), "sha256").hex()


def current_member():
    if "member" not in g:
        member_id = session.get("member_id")
        member = db.get_member(member_id) if member_id is not None else None
        stamp = session.get("password_stamp", "")
        g.member = (
            member
            if member and member["active"]
            and hmac.compare_digest(stamp, password_stamp(member["password_hash"]))
            else None
        )
        if member_id is not None and g.member is None:
            session.clear()
    return g.member


def member_payload(member):
    return {
        "id": member["id"],
        "username": member["username"],
        "display_name": member["display_name"] or member["username"],
        "group_name": member["group_name"],
        "role": member["role"],
    }


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_member() is None:
            return jsonify(error="请先登录"), 401
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @login_required
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_member()["role"] != "admin":
            return jsonify(error="仅管理员可执行此操作"), 403
        return view(*args, **kwargs)

    return wrapped


def valid_credential(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def validate_new_password(value):
    if not valid_credential(value) or not value.strip() or len(value) > 256:
        raise ValueError("请输入有效密码，最多 256 个字符")
    return value


@auth.before_app_request
def protect_api_writes():
    if (
        not request.path.startswith("/api/")
        or request.endpoint in (None, "auth.login")
        or request.method in {"GET", "HEAD", "OPTIONS"}
    ):
        return None

    if current_member() is None:
        return jsonify(error="请先登录"), 401

    supplied_token = request.headers.get("X-CSRF-Token", "")
    session_token = session.get("csrf_token")
    if not session_token or not secrets.compare_digest(
        supplied_token.encode(), session_token.encode()
    ):
        return jsonify(error="请求校验失败，请刷新后重试"), 403
    return None


@auth.after_request
def prevent_caching(response):
    response.cache_control.no_store = True
    return response


@auth.post("/login")
def login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="请提交用户名和密码"), 400

    username = data.get("username")
    password = data.get("password")
    if not valid_credential(username) or not valid_credential(password):
        return jsonify(error="请提交用户名和密码"), 400

    username = username.strip()
    if not username:
        return jsonify(error="请输入用户名和密码"), 400

    member = db.get_member_by_username(username)
    if (
        member is None
        or not member["active"]
        or not check_password_hash(member["password_hash"], password)
    ):
        return jsonify(error="用户名或密码错误"), 401

    session.clear()
    session["member_id"] = member["id"]
    session["password_stamp"] = password_stamp(member["password_hash"])
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(ok=True, user=member_payload(member), csrf_token=session["csrf_token"])


@auth.get("/me")
@login_required
def me():
    return jsonify(user=member_payload(current_member()), csrf_token=session["csrf_token"])


@auth.post("/me/password")
@login_required
def change_password():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="请提交当前密码和新密码"), 400

    current_password = data.get("current_password")
    if not valid_credential(current_password):
        return jsonify(error="请提交当前密码"), 400
    try:
        new_password = validate_new_password(data.get("new_password"))
    except ValueError as error:
        return jsonify(error=str(error)), 400

    member = current_member()
    if not check_password_hash(member["password_hash"], current_password):
        return jsonify(error="当前密码错误"), 400

    new_hash = generate_password_hash(new_password)
    with db.tx() as conn:
        updated = conn.execute(
            "UPDATE member SET password_hash = ? "
            "WHERE id = ? AND password_hash = ? AND active = 1",
            (new_hash, member["id"], member["password_hash"]),
        )
        if updated.rowcount != 1:
            return jsonify(error="账号状态已更新，请重新登录后再试"), 409

    session["password_stamp"] = password_stamp(new_hash)
    return jsonify(ok=True)


@auth.post("/logout")
def logout():
    session.clear()
    return jsonify(ok=True)
