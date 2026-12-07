from werkzeug.security import generate_password_hash

import db
from app import create_app


def test_course_search_and_selection_use_same_subject_and_literal_keyword(tmp_path):
    app = create_app({
        "TESTING": True,
        "DATABASE_PATH": tmp_path / "courses.sqlite",
        "SECRET_KEY": "course-search-tests",
    })
    password_hash = generate_password_hash("course-search-test")
    with app.app_context(), db.tx() as conn:
        conn.executemany(
            "INSERT INTO member (username, password_hash, role, created_at) VALUES (?, ?, ?, 0)",
            [("admin", password_hash, "admin"), ("reader", password_hash, "member")],
        )
        conn.executemany("INSERT INTO subject (name) VALUES (?)", [("数学",), ("英语",)])
        rows = [(1, f"小测 Quiz_% 第{number}课") for number in range(51)]
        rows.extend([(1, "小测 QuizA% 补充"), (1, "小测 Quiz_A 补充"), (2, "小测 Quiz_% 英语课")])
        conn.executemany(
            """
            INSERT INTO course (subject_id, title, launch_date, created_at, updated_at)
            VALUES (?, ?, '2026-12-20', 0, 0)
            """,
            rows,
        )

    client = app.test_client()
    assert client.get("/api/courses/selection?subject_id=1").status_code == 401
    assert client.post("/api/login", json={"username": "admin", "password": "course-search-test"}).status_code == 200
    query = {"subject_id": 1, "q": "  小测 quiz_%  "}
    first = client.get("/api/courses", query_string=query).json
    second = client.get("/api/courses", query_string=query | {"page": 2}).json
    selection = client.get("/api/courses/selection", query_string=query).json
    assert len(first["courses"]) == 50 and first["has_more"]
    assert len(second["courses"]) == 1 and not second["has_more"]
    assert selection["course_ids"] == [course["id"] for course in first["courses"] + second["courses"]]
    assert selection["course_ids"] == list(range(51, 0, -1))
    assert client.get("/api/courses/selection?subject_id=1&q=未找到").json == {"course_ids": []}
    assert client.get("/api/courses/selection").status_code == 400

    reader = app.test_client()
    assert reader.post("/api/login", json={"username": "reader", "password": "course-search-test"}).status_code == 200
    assert reader.get("/api/courses", query_string=query).json == first
    assert reader.get("/api/courses/selection", query_string=query).status_code == 403
