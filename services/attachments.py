"""Manage attachment ownership and persist direct-to-COS upload sessions."""

import hmac
import json
import time
from uuid import uuid4

from flask import current_app
from werkzeug.exceptions import BadGateway, BadRequest, Conflict, Forbidden, Gone, HTTPException, NotFound

import db
from config import DEFAULT_COS_PREFIX
from services import cos_storage, settings
from services.task_status import require_primary


PART_SIZE = 8 * 1024**2
MAX_UPLOAD_BYTES = settings.MAX_UPLOAD_BYTES
PAGE_SIZE = 50
ATTACHMENTS = """
    SELECT a.id, a.owner_type, a.owner_id, a.kind, a.name, a.url, a.size_bytes,
           a.uploader_id, a.created_at, a.object_key,
           COALESCE(NULLIF(m.display_name, ''), m.username) AS uploader_name
    FROM attachment AS a
    LEFT JOIN member AS m ON m.id = a.uploader_id
"""


def _owner(conn, owner_type, owner_id, actor, *, write=False):
    if owner_type == "course":
        course = conn.execute("SELECT id FROM course WHERE id = ?", (owner_id,)).fetchone()
        if course is None:
            raise NotFound("课程不存在")
        if write and actor["role"] != "admin":
            raise Forbidden("仅管理员可添加课程附件")
        return

    task = conn.execute("SELECT id FROM task WHERE id = ?", (owner_id,)).fetchone()
    if task is None:
        raise NotFound("环节任务不存在")
    if write:
        require_primary(conn, task, actor)


def _attachment(conn, attachment_id):
    row = conn.execute(ATTACHMENTS + " WHERE a.id = ?", (attachment_id,)).fetchone()
    if row is None:
        raise NotFound("附件不存在")
    return row


def _attachment_payload(attachment):
    payload = dict(attachment)
    payload.pop("object_key")
    return payload


def list_attachments(owner_type, owner_id, actor, page):
    with db.read() as conn:
        _owner(conn, owner_type, owner_id, actor)
        rows = conn.execute(
            ATTACHMENTS + " WHERE a.owner_type = ? AND a.owner_id = ? "
            "ORDER BY a.id DESC LIMIT ? OFFSET ?",
            (owner_type, owner_id, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
        ).fetchall()
    return {
        "attachments": [_attachment_payload(row) for row in rows[:PAGE_SIZE]],
        "has_more": len(rows) > PAGE_SIZE,
    }


def create_link(owner_type, owner_id, name, url, actor):
    with db.tx() as conn:
        _owner(conn, owner_type, owner_id, actor, write=True)
        attachment_id = conn.execute(
            """
            INSERT INTO attachment (owner_type, owner_id, kind, name, url, uploader_id, created_at)
            VALUES (?, ?, 'link', ?, ?, ?, ?)
            """,
            (owner_type, owner_id, name, url, actor["id"], int(time.time())),
        ).lastrowid
        return _attachment_payload(_attachment(conn, attachment_id))


def attachment_download(attachment_id, actor):
    with db.read() as conn:
        attachment = _attachment(conn, attachment_id)
        _owner(conn, attachment["owner_type"], attachment["owner_id"], actor)
    if attachment["kind"] != "file":
        raise NotFound("文件附件不存在")
    return cos_storage.storage().download(attachment["object_key"], attachment["name"])


def delete_attachment(attachment_id, actor):
    with db.read() as conn:
        attachment = _attachment(conn, attachment_id)
        _owner(conn, attachment["owner_type"], attachment["owner_id"], actor)
    if attachment["kind"] == "file":
        cos_storage.storage().delete(attachment["object_key"])
    with db.tx() as conn:
        deleted = conn.execute("DELETE FROM attachment WHERE id = ?", (attachment_id,))
        if deleted.rowcount:
            conn.execute(
                """
                INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
                VALUES ('attachment', ?, 'delete', ?, ?, ?)
                """,
                (attachment_id, json.dumps(_attachment_payload(attachment), ensure_ascii=False),
                 actor["id"], int(time.time())),
            )


def _session_payload(session):
    return {
        "session_id": session["id"],
        "owner_type": session["owner_type"],
        "owner_id": session["owner_id"],
        "filename": session["filename"],
        "size": session["size_bytes"],
        "part_size": session["part_size"],
        "status": session["status"],
        "attachment_id": session["attachment_id"],
    }


def list_sessions(actor):
    visible = []
    with db.read() as conn:
        max_upload_bytes = settings.upload_limit_bytes(conn)
        for session in conn.execute(
            """
            SELECT * FROM upload_session
            WHERE uploader_id = ? AND (status = 'active' OR attachment_id IS NOT NULL)
            ORDER BY created_at DESC, id DESC
            """,
            (actor["id"],),
        ):
            try:
                _owner(conn, session["owner_type"], session["owner_id"], actor, write=True)
            except (NotFound, Forbidden):
                continue
            visible.append(_session_payload(session))
    return {"sessions": visible, "max_upload_bytes": max_upload_bytes}


def _session(conn, session_id, actor):
    session = conn.execute("SELECT * FROM upload_session WHERE id = ?", (session_id,)).fetchone()
    if session is None:
        raise NotFound("上传会话不存在")
    if session["uploader_id"] != actor["id"]:
        raise Forbidden("仅上传账号可继续此会话")
    _owner(conn, session["owner_type"], session["owner_id"], actor, write=True)
    if session["status"] == "completed" and session["attachment_id"] is None:
        raise Gone("此上传会话的附件已删除")
    return session


def _check_upload_limit(conn, size):
    limit = settings.load_upload_limit_gb(conn)
    if size > int(limit * settings.GIB):
        raise BadRequest(f"文件大小超过当前上传上限 {limit:g} GB")


def create_session(owner_type, owner_id, filename, size, sha256, actor):
    with db.read() as conn:
        _owner(conn, owner_type, owner_id, actor, write=True)
        _check_upload_limit(conn, size)

    session_id = uuid4().hex
    prefix = current_app.config["COS_PREFIX"].strip().strip("/") or DEFAULT_COS_PREFIX
    key = f"{prefix}/{owner_type}/{owner_id}/{session_id}"
    storage = cos_storage.storage()
    upload_id = storage.create(key, session_id, sha256)
    try:
        with db.tx() as conn:
            _owner(conn, owner_type, owner_id, actor, write=True)
            _check_upload_limit(conn, size)
            conn.execute(
                """
                INSERT INTO upload_session (id, uploader_id, owner_type, owner_id, object_key,
                                            upload_id, filename, size_bytes, sha256, part_size, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, actor["id"], owner_type, owner_id, key, upload_id,
                 filename, size, sha256, PART_SIZE, int(time.time())),
            )
            return _session_payload(_session(conn, session_id, actor))
    except Exception:
        try:
            storage.abort(key, upload_id)
        except HTTPException:
            current_app.logger.warning("Could not abort COS upload for session %s", session_id)
        raise


def _expected_parts(session):
    size, part_size = session["size_bytes"], session["part_size"]
    count = (size + part_size - 1) // part_size
    return {number: min(part_size, size - (number - 1) * part_size) for number in range(1, count + 1)}


def _valid_parts(session, parts):
    expected = _expected_parts(session)
    return sorted(
        (part for part in parts if expected.get(part["number"]) == part["size"] and part["etag"]),
        key=lambda part: part["number"],
    )


def _publish_attachment(session_id, actor):
    with db.tx() as conn:
        session = _session(conn, session_id, actor)
        if session["status"] == "active":
            conn.execute(
                """
                INSERT INTO attachment (owner_type, owner_id, kind, name, object_key, size_bytes,
                                        uploader_id, created_at)
                VALUES (?, ?, 'file', ?, ?, ?, ?, ?)
                ON CONFLICT (object_key) WHERE kind = 'file' DO NOTHING
                """,
                (session["owner_type"], session["owner_id"], session["filename"], session["object_key"],
                 session["size_bytes"], session["uploader_id"], int(time.time())),
            )
            attachment_id = conn.execute(
                "SELECT id FROM attachment WHERE kind = 'file' AND object_key = ?",
                (session["object_key"],),
            ).fetchone()["id"]
            conn.execute(
                "UPDATE upload_session SET status = 'completed', attachment_id = ? WHERE id = ?",
                (attachment_id, session_id),
            )
            session = _session(conn, session_id, actor)
        attachment = _attachment_payload(_attachment(conn, session["attachment_id"]))
        return session, attachment


def _recover_object(storage, session):
    metadata = storage.head(session["object_key"])
    if metadata is None:
        return False
    if not (
        metadata["size"] == session["size_bytes"]
        and metadata["session_id"] == session["id"]
        and metadata["sha256"] == session["sha256"]
    ):
        raise BadGateway("COS 文件与上传会话不符。")
    return True


def resume_session(session_id, size, sha256, actor):
    with db.read() as conn:
        session = _session(conn, session_id, actor)
    if session["size_bytes"] != size or not hmac.compare_digest(session["sha256"], sha256):
        raise Conflict("所选文件与原文件不一致，请重新选择原文件。")
    parts = []
    if session["status"] == "active":
        storage = cos_storage.storage()
        try:
            parts = _valid_parts(session, storage.list_parts(session["object_key"], session["upload_id"]))
        except cos_storage.UploadMissing:
            if not _recover_object(storage, session):
                raise Gone("COS 上传会话已失效，请重新上传。")
            session, _ = _publish_attachment(session_id, actor)
    return {**_session_payload(session), "parts": parts}


def sign_part(session_id, number, actor):
    with db.read() as conn:
        session = _session(conn, session_id, actor)
    if session["status"] != "active":
        raise Conflict("该文件已上传完成。")
    if number not in _expected_parts(session):
        raise Conflict("分片编号不在此上传会话范围内。")
    return cos_storage.storage().sign_part(session["object_key"], session["upload_id"], number)


def complete_session(session_id, actor):
    with db.read() as conn:
        session = _session(conn, session_id, actor)
        if session["status"] == "completed":
            return _attachment_payload(_attachment(conn, session["attachment_id"]))

    storage = cos_storage.storage()
    try:
        parts = _valid_parts(session, storage.list_parts(session["object_key"], session["upload_id"]))
        if {part["number"]: part["size"] for part in parts} != _expected_parts(session):
            raise Conflict("文件分片尚未上传完整，请重试缺失分片。")
        storage.complete(session["object_key"], session["upload_id"], parts)
    except (cos_storage.UploadMissing, BadGateway):
        # A concurrent completion or a lost COS response can leave only the finished object.
        if not _recover_object(storage, session):
            raise
    _, attachment = _publish_attachment(session_id, actor)
    return attachment
