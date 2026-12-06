from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock

import db
from config import app_config
from services.attachments import MAX_UPLOAD_BYTES, PART_SIZE
from services.cos_storage import UploadMissing
from test_scheduling import login, setup


MULTIPART = "/api/attachments/multipart"
DIGEST = "a" * 64


class FakeStorage:
    def __init__(self):
        self.uploads = {}
        self.objects = {}
        self.barrier = None
        self.lock = Lock()

    def create(self, key, session_id, sha256):
        upload_id = "upload-" + session_id
        self.uploads[upload_id] = {"metadata": {"session_id": session_id, "sha256": sha256}, "parts": []}
        return upload_id

    def put(self, session_id, number, size):
        self.uploads["upload-" + session_id]["parts"].append({
            "number": number, "size": size, "etag": f'"part-{number}"',
        })

    def list_parts(self, key, upload_id):
        if upload_id not in self.uploads:
            raise UploadMissing()
        return list(self.uploads[upload_id]["parts"])

    def sign_part(self, key, upload_id, number):
        return f"https://fake-cos.example/{key}?uploadId={upload_id}&partNumber={number}"

    def complete(self, key, upload_id, parts):
        if self.barrier:
            self.barrier.wait(timeout=5)
        with self.lock:
            if upload_id not in self.uploads:
                raise UploadMissing()
            upload = self.uploads.pop(upload_id)
            self.objects[key] = {**upload["metadata"], "size": sum(part["size"] for part in parts)}

    def head(self, key):
        return self.objects.get(key)

    def abort(self, key, upload_id):
        self.uploads.pop(upload_id, None)

    def download(self, key, filename):
        return f"https://fake-cos.example/{key}?download=1"

    def delete(self, key):
        self.objects.pop(key, None)


def _start(client, headers, *, owner_type="course", owner_id=1, size=PART_SIZE + 11):
    return client.post(MULTIPART, headers=headers, json={
        "owner_type": owner_type, "owner_id": owner_id, "filename": "试录.mp4", "size": size,
        "sha256": DIGEST,
    })


def _assign_reader(app):
    with app.app_context(), db.tx() as conn:
        person_id = conn.execute(
            "INSERT INTO resource (name, kind, member_id, created_at) VALUES ('摄像成员', 'person', 2, 0)",
        ).lastrowid
        conn.execute(
            "INSERT INTO task_assignee (task_id, skill_id, resource_id, role) VALUES (1, 1, ?, 'primary')",
            (person_id,),
        )
        conn.execute(
            "INSERT INTO task_assignee (task_id, skill_id, resource_id, role) VALUES (2, 1, ?, 'participant')",
            (person_id,),
        )


def test_attachment_permissions_and_link_validation(setup):
    app, client, headers = setup
    _assign_reader(app)
    reader = app.test_client()
    reader_headers = login(reader, "reader")
    link = {"owner_type": "task", "owner_id": 1, "name": "资料", "url": "https://example.com/file"}
    assert reader.post("/api/attachments/link", headers=reader_headers, json={
        **link, "owner_id": 2,
    }).status_code == 403
    assert reader.post("/api/attachments/link", headers=reader_headers, json={
        **link, "owner_type": "course",
    }).status_code == 403
    assert reader.post("/api/attachments/link", headers=reader_headers, json={
        **link, "url": "javascript:alert(1)",
    }).status_code == 400
    assert _start(reader, reader_headers, owner_type="task", owner_id=2).status_code == 403
    response = reader.post("/api/attachments/link", headers=reader_headers, json=link)
    assert response.status_code == 201, response.json
    attachment_id = response.json["attachment"]["id"]
    assert client.get("/api/attachments?owner_type=task&owner_id=1").json["attachments"][0]["url"] == link["url"]
    assert reader.delete(f"/api/attachments/{attachment_id}", headers=reader_headers).status_code == 403
    assert client.delete(f"/api/attachments/{attachment_id}", headers=headers).json == {"ok": True}


def test_resume_file_identity_and_current_owner_permission(setup):
    app, client, headers = setup
    storage = FakeStorage()
    app.config["COS_STORAGE"] = storage
    _assign_reader(app)
    reader = app.test_client()
    reader_headers = login(reader, "reader")
    session = _start(reader, reader_headers, owner_type="task").json
    assert session["status"] == "active"
    session_id = session["session_id"]
    endpoint = f"{MULTIPART}/{session_id}"
    storage.put(session_id, 1, PART_SIZE)
    assert [item["session_id"] for item in reader.get(MULTIPART).json["sessions"]] == [session_id]
    assert client.get(MULTIPART).json["sessions"] == []
    assert client.get(f"{endpoint}/part?number=1").status_code == 403
    assert reader.get(f"{endpoint}/part?number=3").status_code == 409
    assert reader.post(f"{endpoint}/resume", headers=reader_headers, json={
        "size": session["size"], "sha256": "b" * 64,
    }).status_code == 409
    resumed = reader.post(f"{endpoint}/resume", headers=reader_headers, json={
        "size": session["size"], "sha256": DIGEST,
    })
    assert resumed.json["parts"] == [{"number": 1, "size": PART_SIZE, "etag": '"part-1"'}]
    storage.put(session_id, 2, 12)
    assert reader.post(f"{endpoint}/complete", headers=reader_headers).status_code == 409
    with app.app_context(), db.tx() as conn:
        conn.execute("DELETE FROM task_assignee WHERE task_id = 1")
    assert reader.get(MULTIPART).json["sessions"] == []
    assert reader.get(f"{endpoint}/part?number=2").status_code == 403
    assert reader.post(f"{endpoint}/complete", headers=reader_headers).status_code == 403


def test_concurrent_completion_and_download(setup):
    app, client, headers = setup
    storage = FakeStorage()
    app.config["COS_STORAGE"] = storage
    assert _start(client, headers, size=MAX_UPLOAD_BYTES + 1).status_code == 400
    assert _start(client, headers, size=MAX_UPLOAD_BYTES).status_code == 201
    created = _start(client, headers)
    assert created.status_code == 201, created.json
    session_id = created.json["session_id"]
    storage.put(session_id, 1, PART_SIZE)
    storage.put(session_id, 2, 11)
    storage.barrier = Barrier(2)
    endpoint = f"{MULTIPART}/{session_id}/complete"

    def complete():
        with app.test_client() as concurrent_client:
            auth = login(concurrent_client, "admin")
            response = concurrent_client.post(endpoint, headers=auth)
            assert response.status_code == 200, response.json
            return response.json["attachment"]["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda unused: complete(), range(2)))
    assert first == second
    assert complete() == first
    response = client.get("/api/attachments?owner_type=course&owner_id=1")
    assert [row["id"] for row in response.json["attachments"]] == [first]
    reader = app.test_client()
    login(reader, "reader")
    download = reader.get(f"/api/attachments/{first}/download")
    assert download.status_code == 302
    assert download.location.startswith("https://fake-cos.example/omniplan/course/1/")
    assert client.delete(f"/api/attachments/{first}", headers=headers).status_code == 200
    assert client.post(endpoint, headers=headers).status_code == 410
    assert storage.objects == {}


def test_completed_cos_upload_recovers_before_local_publish(setup):
    app, client, headers = setup
    storage = FakeStorage()
    app.config["COS_STORAGE"] = storage
    created = _start(client, headers, size=4).json
    session_id = created["session_id"]
    endpoint = f"{MULTIPART}/{session_id}"
    storage.put(session_id, 1, 4)
    with app.app_context(), db.read() as conn:
        session = conn.execute("SELECT * FROM upload_session WHERE id = ?", (session_id,)).fetchone()
    storage.complete(session["object_key"], session["upload_id"], storage.list_parts(session["object_key"], session["upload_id"]))
    storage.objects[session["object_key"]]["session_id"] = "different-session"
    assert client.post(f"{endpoint}/complete", headers=headers).status_code == 502
    storage.objects[session["object_key"]]["session_id"] = session_id

    response = client.post(f"{endpoint}/resume", headers=headers, json={"size": 4, "sha256": DIGEST})
    assert response.status_code == 200, response.json
    assert response.json["status"] == "completed"
    attachment_id = response.json["attachment_id"]
    assert client.post(f"{endpoint}/complete", headers=headers).json["attachment"]["id"] == attachment_id


def test_cos_prefix_applies_to_new_sessions_and_preserves_old_keys(setup, monkeypatch):
    app, client, headers = setup
    storage = FakeStorage()
    app.config.update(COS_STORAGE=storage, COS_PREFIX="")
    old = _start(client, headers, size=4)
    assert old.status_code == 201, old.json
    old_id = old.json["session_id"]

    monkeypatch.setenv("COS_PREFIX", "/production/omniplan/")
    app.config["COS_PREFIX"] = app_config()["COS_PREFIX"]
    new = _start(client, headers, size=4)
    assert new.status_code == 201, new.json
    new_id = new.json["session_id"]
    signed = client.get(f"{MULTIPART}/{new_id}/part?number=1")
    assert signed.json["url"].startswith(f"https://fake-cos.example/production/omniplan/course/1/{new_id}?")

    signed = client.get(f"{MULTIPART}/{old_id}/part?number=1")
    assert signed.json["url"].startswith(f"https://fake-cos.example/omniplan/course/1/{old_id}?")
    storage.put(old_id, 1, 4)
    completed = client.post(f"{MULTIPART}/{old_id}/complete", headers=headers)
    assert completed.status_code == 200, completed.json
    assert list(storage.objects) == [f"omniplan/course/1/{old_id}"]
