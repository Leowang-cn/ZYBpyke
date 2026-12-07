import sqlite3

import pytest

import db
from test_courses import make_course, setup


COMMON = "/api/segments/batch/common"
BATCH = "/api/segments/batch"


def test_common_segments_only_include_unique_title_and_type_matches(setup):
    app, client, headers = setup
    first = make_course(client, headers)
    second = make_course(client, headers)
    with app.app_context(), db.tx() as conn:
        conn.execute(
            "INSERT INTO course (subject_id, title, created_at, updated_at) VALUES (2, '英语课', 0, 0)"
        )
        conn.execute("INSERT INTO workflow (name, created_at) VALUES ('录制流程', 0)")
        conn.execute("""
            INSERT INTO segment_type (subject_id, name, workflow_id)
            VALUES (1, '录制', 1), (1, '复核', 1)
        """)
        conn.executemany("""
            INSERT INTO segment (course_id, segment_type_id, title, sort, notes, created_at)
            VALUES (?, ?, ?, ?, ?, 0)
        """, [
            (first, 1, "共同段", 1, "第一门备注"), (second, 1, "共同段", 3, "第二门备注"),
            (first, 1, "重复段", 2, ""), (first, 1, "重复段", 3, ""), (second, 1, "重复段", 5, ""),
            (first, 1, "不同类型", 4, ""), (second, 2, "不同类型", 4, ""),
            (first, 1, "单门课段", 6, ""),
            (first, 2, "复核段", 7, "共用备注"), (second, 2, "复核段", 7, "共用备注"),
        ])

    request = {"course_ids": [second, first]}
    response = client.post(COMMON, headers=headers, json=request)
    assert response.status_code == 200
    assert response.json["segments"] == [
        {"title": "共同段", "segment_type_id": 1, "segment_type_name": "录制",
         "segment_ids": [2, 1], "sort": None, "notes": None},
        {"title": "复核段", "segment_type_id": 2, "segment_type_name": "复核",
         "segment_ids": [10, 9], "sort": 7, "notes": "共用备注"},
    ]

    matching = request | {"segment_ids": [2, 1], "match": {"title": "共同段", "segment_type_id": 1}}
    member = app.test_client()
    login = member.post("/api/login", json={"username": "reader", "password": "local-course-test"})
    member_headers = {"X-CSRF-Token": login.json["csrf_token"]}
    assert member.post(COMMON, headers=member_headers, json=request).status_code == 403
    assert member.patch(BATCH, headers=member_headers, json=matching | {"notes": ""}).status_code == 403
    assert client.post(COMMON, headers=headers, json={"course_ids": [first, 3]}).status_code == 400
    assert client.patch(BATCH, headers=headers, json=matching).status_code == 400
    assert client.patch(BATCH, headers=headers, json=matching | {"segment_ids": [2, 3], "sort": 9}).status_code == 409

    with app.app_context(), db.tx() as conn:
        conn.execute("""
            CREATE TRIGGER deny_common_update BEFORE UPDATE ON segment
            WHEN OLD.id = 1 AND NEW.notes = ''
            BEGIN SELECT RAISE(ABORT, 'test rollback'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
        client.patch(BATCH, headers=headers, json=matching | {"notes": ""})
    with app.app_context(), db.tx() as conn:
        assert [tuple(row) for row in conn.execute("SELECT sort, notes FROM segment WHERE id IN (1, 2) ORDER BY id")] == [
            (1, "第一门备注"), (3, "第二门备注"),
        ]
        conn.execute("DROP TRIGGER deny_common_update")

    saved = client.patch(BATCH, headers=headers, json=matching | {"title": "共同段改名", "notes": ""})
    assert saved.status_code == 200 and saved.json["updated_count"] == 2
    with app.app_context(), db.read() as conn:
        assert [tuple(row) for row in conn.execute("SELECT title, sort, notes FROM segment WHERE id IN (1, 2) ORDER BY id")] == [
            ("共同段改名", 1, ""), ("共同段改名", 3, ""),
        ]
    assert client.patch(BATCH, headers=headers, json=matching | {"sort": 9}).status_code == 409


def test_segment_batches_accept_course_selections_beyond_sqlite_parameter_limit(setup):
    app, client, headers = setup
    course_ids = list(range(1, 1002))
    with app.app_context(), db.tx() as conn:
        conn.executemany("""
            INSERT INTO course (id, subject_id, title, created_at, updated_at)
            VALUES (?, 1, '数学课', 0, 0)
        """, [(course_id,) for course_id in course_ids])
        conn.execute("INSERT INTO workflow (name, created_at) VALUES ('录制流程', 0)")
        conn.execute("""
            INSERT INTO workflow_step (workflow_id, name, duration_hours, sort)
            VALUES (1, '录制', 3, 0)
        """)
        conn.execute("INSERT INTO workflow_step_skill (step_id, skill_id, role) VALUES (1, 1, 'primary')")
        conn.execute("INSERT INTO segment_type (subject_id, name, workflow_id) VALUES (1, '录制', 1)")

    selection = {"course_ids": course_ids}
    match = {"segment_type_id": 1, "title": "录制段"}
    created = client.post(BATCH, headers=headers, json=selection | match)
    assert created.status_code == 201
    assert [segment["course_id"] for segment in created.json["segments"]] == course_ids

    common = client.post(COMMON, headers=headers, json=selection)
    assert common.status_code == 200
    segment_ids = [segment["id"] for segment in created.json["segments"]]
    assert common.json["segments"][0]["segment_ids"] == segment_ids
    edited = client.patch(BATCH, headers=headers, json=selection | {
        "match": match, "segment_ids": segment_ids, "sort": 2,
    })
    assert edited.status_code == 200 and edited.json["updated_count"] == len(course_ids)
