import db
from test_scheduling import login, setup


def test_batch_assignment_preserves_other_skills_and_rolls_back_incompatible_tasks(setup):
    app, admin, headers = setup
    with app.app_context(), db.tx() as conn:
        director_skill = conn.execute("INSERT INTO skill (name) VALUES ('导演')").lastrowid
        conn.execute("DELETE FROM workflow_step_skill WHERE step_id = 2")
        conn.execute(
            "INSERT INTO workflow_step_skill (step_id, skill_id, role) VALUES (1, ?, 'participant'), (2, ?, 'primary')",
            (director_skill, director_skill),
        )
        camera = conn.execute(
            "INSERT INTO resource (name, kind, created_at) VALUES ('摄像员', 'person', 0)"
        ).lastrowid
        director = conn.execute(
            "INSERT INTO resource (name, kind, created_at) VALUES ('导演员', 'person', 0)"
        ).lastrowid
        conn.executemany("INSERT INTO resource_skill VALUES (?, ?)", [(camera, 1), (director, director_skill)])

    endpoint = "/api/tasks/batch/assign"
    body = {"task_ids": [1, 4], "assignees": [{"skill_id": 1, "resource_id": camera}]}
    reader = app.test_client()
    assert reader.post(endpoint, headers=login(reader, "reader"), json=body).status_code == 403
    assert admin.post(endpoint, headers=headers, json={**body, "task_ids": [1, 2]}).status_code == 400
    assert admin.get("/api/tasks/1").json["task"]["assignees"] == []

    director_assignment = {"skill_id": director_skill, "resource_id": director}
    assert admin.patch("/api/tasks/1", headers=headers, json={"assignees": [director_assignment]}).status_code == 200
    result = admin.post(endpoint, headers=headers, json=body)
    assert result.status_code == 200
    assert result.json == {"task_ids": [1, 4], "updated": 2}
    for task_id in body["task_ids"]:
        assert admin.get(f"/api/tasks/{task_id}").json["task"]["primary_assignee_name"] == "摄像员"

    result = admin.post(endpoint, headers=headers, json={
        **body, "assignees": [{"skill_id": 1, "resource_id": None}],
    })
    assert result.status_code == 200
    assert [row["resource_id"] for row in admin.get("/api/tasks/1").json["task"]["assignees"]] == [director]
    assert admin.get("/api/tasks/4").json["task"]["assignees"] == []
