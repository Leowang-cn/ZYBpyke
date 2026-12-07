"""Member and resource records, including their shared skill assignments."""

import time

from werkzeug.exceptions import BadRequest, Conflict, NotFound
from werkzeug.security import generate_password_hash

import db


GROUPS = ("语文", "数学", "英语", "设计", "制作")

MEMBERS_WITH_RESOURCES = """
    SELECT m.id, m.username, m.display_name, m.group_name, m.role, m.active,
           r.id AS resource_id,
           (SELECT GROUP_CONCAT(skill_id) FROM resource_skill WHERE resource_id = r.id)
               AS skills
    FROM member AS m
    LEFT JOIN resource AS r ON r.member_id = m.id AND r.kind = 'person'
"""
RESOURCES_WITH_SKILLS = """
    SELECT r.id, r.name, r.kind, r.member_id, r.daily_hours, r.active,
           (SELECT GROUP_CONCAT(skill_id) FROM resource_skill WHERE resource_id = r.id)
               AS skills
    FROM resource AS r
"""


def _record(row):
    record = dict(row)
    skills = record.pop("skills")
    record["skill_ids"] = sorted(map(int, skills.split(","))) if skills else []
    record["active"] = bool(record["active"])
    return record


def member_page(offset, limit):
    rows = db.get_db().execute(
        MEMBERS_WITH_RESOURCES + " ORDER BY m.id LIMIT ? OFFSET ?", (limit, offset)
    )
    return [_record(row) for row in rows]


def skill_list():
    rows = db.get_db().execute("SELECT id, name, sort FROM skill ORDER BY sort, id")
    return [dict(row) for row in rows]


def _check_skill_name(conn, name, skill_id=None):
    if conn.execute(
        "SELECT 1 FROM skill WHERE name = ? AND id IS NOT ?", (name, skill_id)
    ).fetchone():
        raise Conflict("该工种名称已存在")


def create_skill(name):
    with db.tx() as conn:
        _check_skill_name(conn, name)
        sort = conn.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM skill").fetchone()[0]
        skill_id = conn.execute(
            "INSERT INTO skill (name, sort) VALUES (?, ?)", (name, sort)
        ).lastrowid
    return {"id": skill_id, "name": name, "sort": sort}


def update_skill(skill_id, name):
    with db.tx() as conn:
        skill = conn.execute("SELECT id, name, sort FROM skill WHERE id = ?", (skill_id,)).fetchone()
        if skill is None:
            raise NotFound("工种不存在")
        if name != skill["name"]:
            _check_skill_name(conn, name, skill_id)
            conn.execute("UPDATE skill SET name = ? WHERE id = ?", (name, skill_id))
        return {**skill, "name": name}


def resource_page(offset, limit, kind):
    rows = db.get_db().execute(
        RESOURCES_WITH_SKILLS
        + " WHERE (? IS NULL OR r.kind = ?) ORDER BY r.kind DESC, r.id LIMIT ? OFFSET ?",
        (kind, kind, limit, offset),
    )
    return [_record(row) for row in rows]


def _get_member_record(conn, member_id):
    row = conn.execute(
        MEMBERS_WITH_RESOURCES + " WHERE m.id = ?", (member_id,)
    ).fetchone()
    if row is None:
        raise NotFound("成员不存在")
    return _record(row)


def _get_resource_record(conn, resource_id):
    row = conn.execute(
        RESOURCES_WITH_SKILLS + " WHERE r.id = ?", (resource_id,)
    ).fetchone()
    if row is None:
        raise NotFound("资源不存在")
    return _record(row)


def _create_person(conn, member_id, name, now):
    return conn.execute(
        "INSERT INTO resource (kind, member_id, name, created_at) VALUES ('person', ?, ?, ?)",
        (member_id, name, now),
    ).lastrowid


def _replace_skills(conn, resource_id, skill_ids):
    valid_skill_ids = {row["id"] for row in conn.execute("SELECT id FROM skill")}
    if not valid_skill_ids.issuperset(skill_ids):
        raise BadRequest("选择的工种不存在")
    conn.execute("DELETE FROM resource_skill WHERE resource_id = ?", (resource_id,))
    conn.executemany(
        "INSERT INTO resource_skill (resource_id, skill_id) VALUES (?, ?)",
        [(resource_id, skill_id) for skill_id in skill_ids],
    )


def create_member(fields, password, skill_ids):
    password_hash = generate_password_hash(password)
    now = int(time.time())
    with db.tx() as conn:
        if conn.execute(
            "SELECT 1 FROM member WHERE username = ?", (fields["username"],)
        ).fetchone():
            raise Conflict("用户名已存在")
        member_id = conn.execute(
            """
            INSERT INTO member (username, display_name, group_name, role, active,
                                password_hash, created_at)
            VALUES (:username, :display_name, :group_name, :role, :active,
                    :password_hash, :created_at)
            """,
            {**fields, "password_hash": password_hash, "created_at": now},
        ).lastrowid
        resource_id = _create_person(conn, member_id, fields["display_name"], now)
        _replace_skills(conn, resource_id, skill_ids)
        return _get_member_record(conn, member_id)


def update_member(member_id, fields):
    with db.tx() as conn:
        original = _get_member_record(conn, member_id)
        updated = {**original, **fields}
        # Older seed databases can contain an administrator with no group.
        if not updated["group_name"] and (original["group_name"] or updated["role"] != "admin"):
            raise BadRequest("请选择成员所属的组")

        if (
            original["role"] == "admin"
            and original["active"]
            and (updated["role"] != "admin" or not updated["active"])
            and conn.execute(
                "SELECT 1 FROM member WHERE role = 'admin' AND active = 1 AND id != ? LIMIT 1",
                (member_id,),
            ).fetchone() is None
        ):
            raise Conflict("系统至少需要一位启用的管理员")

        conn.execute(
            """
            UPDATE member
            SET display_name = :display_name, group_name = :group_name,
                role = :role, active = :active
            WHERE id = :id
            """,
            updated,
        )
        resource_id = updated["resource_id"]
        if resource_id is None and fields.get("skill_ids"):
            resource_id = _create_person(
                conn, member_id, updated["display_name"] or updated["username"], int(time.time())
            )
        if resource_id is not None:
            if "display_name" in fields:
                conn.execute(
                    "UPDATE resource SET name = ? WHERE id = ?",
                    (fields["display_name"], resource_id),
                )
            if "skill_ids" in fields:
                _replace_skills(conn, resource_id, fields["skill_ids"])
        return _get_member_record(conn, member_id)


def reset_password(member_id, password):
    password_hash = generate_password_hash(password)
    with db.tx() as conn:
        updated = conn.execute(
            "UPDATE member SET password_hash = ? WHERE id = ?", (password_hash, member_id)
        )
        if updated.rowcount == 0:
            raise NotFound("成员不存在")


def update_resource(resource_id, fields):
    with db.tx() as conn:
        original = _get_resource_record(conn, resource_id)
        conn.execute(
            "UPDATE resource SET daily_hours = :daily_hours, active = :active WHERE id = :id",
            {**original, **fields},
        )
        return _get_resource_record(conn, resource_id)
