"""OmniPlan 开发种子数据。

用法:
    python seed.py

环境变量:
    DATABASE_URL    默认 sqlite:///./data/app.sqlite
    ADMIN_PASSWORD  管理员初始密码；不设则随机生成并打印
    SEED_PASSWORD   占位成员初始密码；留空时为每个新成员随机生成

说明:
    - 可重复执行，已存在的记录会跳过。
    - 仅用于开发/初始化，部署后请立即修改密码。
"""
import os
import secrets
import time
from contextlib import closing

from werkzeug.security import generate_password_hash

import db
from config import database_path

SUBJECTS = ["语文", "数学", "英语"]

# 工种固定 7 个，互相独立
SKILLS = ["教研", "主讲", "设计", "后期", "导演", "摄像", "剪辑"]

# 录制棚（设备资源）
EQUIPMENT = [
    "绿幕1", "绿幕2", "绿幕3",
    "C屏1", "C屏2",
    "209", "210", "211", "212",
]

# (用户名, 姓名, 组, 工种) —— 占位，后续由管理员替换
PLACEHOLDERS = [
    ("jiaoyan01", "教研01", "语文", "教研"),
    ("jiaoyan02", "教研02", "数学", "教研"),
    ("jiaoyan03", "教研03", "英语", "教研"),
    ("zhujiang01", "主讲01", "语文", "主讲"),
    ("zhujiang02", "主讲02", "数学", "主讲"),
    ("zhujiang03", "主讲03", "英语", "主讲"),
    ("sheji01", "设计01", "设计", "设计"),
    ("houqi01", "后期01", "设计", "后期"),
    ("daoyan01", "导演01", "制作", "导演"),
    ("shexiang01", "摄像01", "制作", "摄像"),
    ("jianji01", "剪辑01", "制作", "剪辑"),
]

SETTINGS = [
    ("weekday_hours", "8"),
    ("weekend_hours", "0"),
    ("work_start", "09:00"),
    ("work_end", "18:00"),
    ("lunch_start", "12:00"),
    ("lunch_end", "13:00"),
    ("max_upload_gb", "5"),
    ("gantt_scale", "day"),
    ("cos_region", ""),
    ("cos_bucket", ""),
]


def seed() -> None:
    path = database_path()
    with closing(db.connect(path)) as conn:
        db.init_db(conn)
        with db.tx(conn):
            now = int(time.time())

            for i, name in enumerate(SUBJECTS):
                conn.execute(
                    "INSERT OR IGNORE INTO subject (name, sort) VALUES (?, ?)", (name, i)
                )

            for i, name in enumerate(SKILLS):
                conn.execute(
                    "INSERT OR IGNORE INTO skill (name, sort) VALUES (?, ?)", (name, i)
                )
            skill_ids = {
                r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM skill")
            }

            for name in EQUIPMENT:
                exists = conn.execute(
                    "SELECT 1 FROM resource WHERE kind = 'equipment' AND name = ?", (name,)
                ).fetchone()
                if not exists:
                    conn.execute(
                        "INSERT INTO resource (name, kind, daily_hours, created_at) "
                        "VALUES (?, 'equipment', 8, ?)",
                        (name, now),
                    )

            created = []

            def ensure_member(username, display, group, role="member") -> int:
                row = conn.execute(
                    "SELECT id FROM member WHERE username = ?", (username,)
                ).fetchone()
                if row:
                    return row["id"]
                if role == "admin":
                    password = os.environ.get("ADMIN_PASSWORD")
                else:
                    password = os.environ.get("SEED_PASSWORD")
                password = password or secrets.token_urlsafe(12)
                cur = conn.execute(
                    "INSERT INTO member (username, password_hash, display_name, group_name, role, "
                    "active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    (username, generate_password_hash(password), display, group, role, now),
                )
                created.append((username, password, role))
                return cur.lastrowid

            ensure_member("admin", "管理员", "", role="admin")

            for username, display, group, skill in PLACEHOLDERS:
                member_id = ensure_member(username, display, group)
                row = conn.execute(
                    "SELECT id FROM resource WHERE member_id = ?", (member_id,)
                ).fetchone()
                if row:
                    resource_id = row["id"]
                else:
                    cur = conn.execute(
                        "INSERT INTO resource (name, kind, member_id, daily_hours, created_at) "
                        "VALUES (?, 'person', ?, 8, ?)",
                        (display, member_id, now),
                    )
                    resource_id = cur.lastrowid
                skill_id = skill_ids.get(skill)
                if skill_id is not None:
                    conn.execute(
                        "INSERT OR IGNORE INTO resource_skill (resource_id, skill_id) VALUES (?, ?)",
                        (resource_id, skill_id),
                    )

            for key, value in SETTINGS:
                conn.execute(
                    "INSERT OR IGNORE INTO setting (key, value) VALUES (?, ?)", (key, value)
                )

    print(f"数据库: {path}")
    print(
        f"学科 {len(SUBJECTS)} / 工种 {len(SKILLS)} / 场地 {len(EQUIPMENT)} / "
        f"成员 {len(PLACEHOLDERS)}"
    )
    if created:
        print("新建账号（请登录后立即修改密码）:")
        for username, password, role in created:
            print(f"  {username:12s} {password:20s} {role}")
    else:
        print("账号已存在，未新建。")


if __name__ == "__main__":
    seed()
