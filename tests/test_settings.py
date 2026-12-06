from services.attachments import MAX_UPLOAD_BYTES
from test_attachments import FakeStorage, MULTIPART, _start
from test_scheduling import login, setup


def test_settings_apply_upload_limit_without_interrupting_existing_sessions(setup):
    app, client, headers = setup
    app.config["COS_STORAGE"] = FakeStorage()
    initial = client.get("/api/settings").json
    assert initial["settings"]["max_upload_gb"] == 5
    assert client.get(MULTIPART).json["max_upload_bytes"] == MAX_UPLOAD_BYTES
    existing = _start(client, headers, size=2 * 1024**3)
    assert existing.status_code == 201

    result = client.patch("/api/settings", headers=headers, json={"max_upload_gb": 1})
    assert result.status_code == 200, result.json
    assert result.json["settings"]["max_upload_gb"] == 1
    assert client.get(MULTIPART).json["max_upload_bytes"] == 1024**3
    assert _start(client, headers, size=1024**3 + 1).status_code == 400
    assert _start(client, headers, size=1024**3).status_code == 201

    session = existing.json
    path = f"{MULTIPART}/{session['session_id']}/resume"
    resumed = client.post(path, headers=headers, json={"size": session["size"], "sha256": "a" * 64})
    assert resumed.status_code == 200
    assert resumed.json["size"] == 2 * 1024**3

    response = client.patch("/api/settings", headers=headers, json={
        "work_start": "13:00", "max_upload_gb": 2,
    })
    assert response.status_code == 400
    assert client.get("/api/settings").json["settings"]["max_upload_gb"] == 1
    for value in (0, 6, "2", True):
        response = client.patch("/api/settings", headers=headers, json={"max_upload_gb": value})
        assert response.status_code == 400


def test_cos_settings_report_parameter_status_without_exposing_credentials(setup):
    app, client, headers = setup
    app.config.update(
        COS_SECRET_ID="config-secret-id", COS_SECRET_KEY="config-secret-key",
        COS_REGION="ap-shanghai", COS_BUCKET="sample-1250000000",
    )
    result = client.get("/api/settings")
    assert result.json["cos"] == {
        "configured": True, "region": "ap-shanghai", "bucket": "sample-1250000000",
        "missing": [], "invalid": [],
    }
    assert "config-secret-" not in result.text
    assert result.cache_control.no_store

    app.config.update(COS_SECRET_KEY="", COS_BUCKET="wrong-bucket")
    result = client.get("/api/settings")
    assert result.json["cos"]["configured"] is False
    assert result.json["cos"]["missing"] == ["COS_SECRET_KEY"]
    assert result.json["cos"]["invalid"] == ["COS_BUCKET"]
    assert client.patch("/api/settings", headers=headers, json={"COS_SECRET_KEY": "replacement"}).status_code == 400
    reader = app.test_client()
    reader_headers = login(reader, "reader")
    assert reader.get("/api/settings").status_code == 403
    assert reader.patch("/api/settings", headers=reader_headers, json={"max_upload_gb": 2}).status_code == 403
