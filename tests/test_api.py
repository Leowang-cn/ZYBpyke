import pytest
from werkzeug.security import generate_password_hash

import db
from app import create_app


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "DATABASE_PATH": tmp_path / "app.sqlite",
        "SECRET_KEY": "test-key",
        "TESTING": True,
    })
    with app.app_context(), db.tx() as conn:
        conn.execute(
            "INSERT INTO member (username, password_hash, display_name, role, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("admin", generate_password_hash("test-password"), "管理员", "admin", 0),
        )
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def log_in(client, password="test-password"):
    return client.post("/api/login", json={"username": "admin", "password": password})


def test_health_and_login_required(client):
    assert client.get("/api/health").json == {"status": "ok"}
    assert client.get("/").location == "/login"
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/logout").status_code == 401
    assert client.post("/api/register").status_code == 404


@pytest.mark.parametrize("payload", [[], {"username": "admin", "password": 123}])
def test_login_rejects_malformed_input(client, payload):
    assert client.post("/api/login", json=payload).status_code == 400


def test_login_and_logout(client):
    assert log_in(client, password="wrong").status_code == 401
    response = log_in(client)
    assert response.status_code == 200
    assert response.json["user"]["role"] == "admin"
    assert "password_hash" not in response.json["user"]
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=Lax" in response.headers["Set-Cookie"]
    token = response.json["csrf_token"]

    assert client.get("/api/me").json["csrf_token"] == token
    assert client.get("/login").location == "/#/courses"
    shell = client.get("/")
    assert shell.status_code == 200
    assert shell.cache_control.no_store
    assert client.post("/api/logout").status_code == 403
    assert client.post("/api/logout", headers={"X-CSRF-Token": token}).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_disabled_member_cannot_reuse_session(app, client):
    assert log_in(client).status_code == 200
    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE member SET active = 0 WHERE username = 'admin'")
    assert client.get("/api/me").status_code == 401
    assert log_in(client).status_code == 401


def test_change_password_revokes_other_sessions(app, client):
    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE member SET role = 'member' WHERE username = 'admin'")

    token = log_in(client).json["csrf_token"]
    other_client = app.test_client()
    assert log_in(other_client).status_code == 200
    change = {"current_password": "test-password", "new_password": "changed-password"}

    assert client.post("/api/me/password", json=change).status_code == 403
    headers = {"X-CSRF-Token": token}
    wrong = {**change, "current_password": "wrong"}
    assert client.post("/api/me/password", json=wrong, headers=headers).status_code == 400
    assert client.post("/api/me/password", json=change, headers=headers).status_code == 200
    assert client.get("/api/me").status_code == 200
    assert other_client.get("/api/me").status_code == 401
    assert log_in(other_client).status_code == 401
    assert log_in(other_client, password="changed-password").status_code == 200


def test_admin_manages_members_and_resources(app, client):
    with app.app_context(), db.tx() as conn:
        conn.executemany("INSERT INTO skill (name) VALUES (?)", [("教研",), ("主讲",)])
    headers = {"X-CSRF-Token": log_in(client).json["csrf_token"]}
    payload = {
        "username": "writer",
        "display_name": "张老师",
        "password": "start-password",
        "group_name": "语文",
        "role": "member",
        "skill_ids": [1, 2],
    }

    failed = client.post("/api/members", json={**payload, "skill_ids": [999]}, headers=headers)
    assert failed.status_code == 400
    assert client.get("/api/resources").json["resources"] == []

    created = client.post("/api/members", json=payload, headers=headers)
    assert created.status_code == 201
    member = created.json["member"]
    assert member["skill_ids"] == [1, 2]
    assert "password_hash" not in member
    assert client.post("/api/members", json=payload, headers=headers).status_code == 409
    member_url = f"/api/members/{member['id']}"
    resource_url = f"/api/resources/{member['resource_id']}"

    edit = {"group_name": "设计", "skill_ids": [2], "display_name": "张同事"}
    assert client.patch(member_url, json=edit, headers=headers).json["member"]["group_name"] == "设计"
    resource = client.patch(resource_url, json={"daily_hours": 6.5, "active": False}, headers=headers)
    assert resource.status_code == 200
    assert resource.json["resource"]["skill_ids"] == [2]
    assert resource.json["resource"]["name"] == "张同事"
    assert resource.json["resource"]["daily_hours"] == 6.5
    assert resource.json["resource"]["active"] is False

    member_client = app.test_client()
    login = member_client.post(
        "/api/login", json={"username": "writer", "password": "start-password"}
    )
    member_headers = {"X-CSRF-Token": login.json["csrf_token"]}
    assert member_client.get("/api/members").status_code == 403
    assert member_client.post("/api/members", json=payload, headers=member_headers).status_code == 403
    assert member_client.patch(member_url, json={"role": "admin"}, headers=member_headers).status_code == 403
    assert member_client.patch(resource_url, json={"daily_hours": 8}, headers=member_headers).status_code == 403
    assert member_client.get("/api/skills").status_code == 200
    assert member_client.get("/api/resources").status_code == 200

    reset = client.post(
        member_url + "/reset-password", json={"password": "reset-password"}, headers=headers
    )
    assert reset.status_code == 200
    assert member_client.get("/api/me").status_code == 401
    assert member_client.post(
        "/api/login", json={"username": "writer", "password": "reset-password"}
    ).status_code == 200
    assert client.patch(member_url, json={"active": False}, headers=headers).status_code == 200
    assert member_client.get("/api/me").status_code == 401


def test_admin_cannot_disable_last_active_admin(client):
    login = log_in(client).json
    result = client.patch(
        f"/api/members/{login['user']['id']}",
        json={"active": False},
        headers={"X-CSRF-Token": login["csrf_token"]},
    )
    assert result.status_code == 409
    assert client.get("/api/me").json["user"]["role"] == "admin"


def test_admin_renames_skill_without_losing_assignments(app, client):
    headers = {"X-CSRF-Token": log_in(client).json["csrf_token"]}
    created = client.post("/api/skills", json={"name": " 摄像 "}, headers=headers)
    assert created.status_code == 201
    skill = created.json["skill"]
    assert skill["name"] == "摄像"
    path = f"/api/skills/{skill['id']}"
    second = client.post("/api/skills", json={"name": "导演"}, headers=headers).json["skill"]
    assert second["sort"] > skill["sort"]
    assert client.post("/api/skills", json={"name": "摄像"}, headers=headers).status_code == 409
    assert client.patch(path, json={"name": "导演"}, headers=headers).status_code == 409
    assert client.patch(path, json={"name": " "}, headers=headers).status_code == 400
    assert client.patch("/api/skills/999", json={"name": "摄制"}, headers=headers).status_code == 404

    member = client.post("/api/members", headers=headers, json={
        "username": "camera", "display_name": "摄像师", "group_name": "制作",
        "password": "test-password", "skill_ids": [skill["id"]],
    }).json["member"]
    workflow_id = client.post("/api/workflows", json={"name": "录制流程"}, headers=headers).json["workflow"]["id"]
    workflow_path = f"/api/workflows/{workflow_id}"
    assert client.post(workflow_path + "/steps", headers=headers, json={
        "name": "录制", "primary_skill_id": skill["id"], "duration_hours": 1,
    }).status_code == 201

    viewer = app.test_client()
    login = viewer.post("/api/login", json={"username": "camera", "password": "test-password"})
    viewer_headers = {"X-CSRF-Token": login.json["csrf_token"]}
    assert viewer.post("/api/skills", json={"name": "摄制"}, headers=viewer_headers).status_code == 403
    assert viewer.patch(path, json={"name": "摄制"}, headers=viewer_headers).status_code == 403

    renamed = client.patch(path, json={"name": "摄制"}, headers=headers)
    assert renamed.status_code == 200
    assert renamed.json["skill"] == {**skill, "name": "摄制"}
    assert viewer.get("/api/skills").json["skills"] == [renamed.json["skill"], second]
    resource = viewer.get("/api/resources").json["resources"][0]
    assert resource["id"] == member["resource_id"] and resource["skill_ids"] == [skill["id"]]
    assert viewer.get(workflow_path).json["workflow"]["steps"][0]["primary_skill_id"] == skill["id"]
