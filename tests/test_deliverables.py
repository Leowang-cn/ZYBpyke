from test_scheduling import login, setup

import db


def _patch(client, headers, task_id, content):
    return client.patch(f"/api/tasks/{task_id}", headers=headers, json={"deliverable": content})


def _batch(client, headers, ids, mode, content):
    return client.post("/api/tasks/batch/deliverable", headers=headers, json={
        "task_ids": ids, "mode": mode, "content": content,
    })


def _deliverable(client, task_id):
    return client.get(f"/api/tasks/{task_id}").json["task"]["deliverable_html"]


def test_rich_text_and_legacy_text_survive_append(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE task SET deliverable = ? WHERE id = 1", ("初稿 <片头>\n第二行",))

    assert _deliverable(client, 1) == "初稿 &lt;片头&gt;<br>第二行"
    result = _patch(
        client, headers, 4,
        '<p><strong>复核</strong><em>说明</em><a href="https://example.test/">材料</a></p>'
        '<script>ignored</script><p style="color:red">备注</p>',
    )
    assert result.status_code == 200
    assert '<strong>复核</strong><em>说明</em>' in _deliverable(client, 4)
    assert 'href="https://example.test/"' in _deliverable(client, 4)
    assert 'script' not in _deliverable(client, 4)
    assert 'style' not in _deliverable(client, 4)

    result = _batch(client, headers, [1, 4], "append", "<ul><li>待复核</li></ul>")
    assert result.json == {"task_ids": [1, 4], "updated": 2}
    assert _deliverable(client, 1) == "初稿 &lt;片头&gt;<br>第二行<br><ul><li>待复核</li></ul>"
    assert _deliverable(client, 4).endswith("<ul><li>待复核</li></ul>")

    result = _batch(client, headers, [1, 4], "overwrite", "<p>定稿</p>")
    assert result.status_code == 200
    assert _deliverable(client, 1) == _deliverable(client, 4) == "<p>定稿</p>"
    assert _patch(client, headers, 4, "<div><br></div>").status_code == 200
    assert not client.get("/api/tasks/4").json["task"]["has_deliverable"]


def test_member_batch_checks_all_assignments_before_updating(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        resource = conn.execute(
            "INSERT INTO resource (name, kind, member_id, created_at) VALUES ('成员', 'person', 2, 0)"
        ).lastrowid
        conn.executemany(
            "INSERT INTO task_assignee (task_id, skill_id, resource_id, role) VALUES (?, 1, ?, ?)",
            [(1, resource, "primary"), (4, resource, "participant")],
        )

    reader = app.test_client()
    member_headers = login(reader, "reader")
    assert _patch(reader, member_headers, 1, "<p>旧交付物</p>").status_code == 200
    assert _patch(reader, member_headers, 4, "<p>参与者写入</p>").status_code == 403
    assert _batch(reader, member_headers, [1, 4], "overwrite", "<p>误改</p>").status_code == 403
    assert _deliverable(reader, 1) == "<p>旧交付物</p>"
    assert _deliverable(reader, 4) == ""
    assert _batch(client, headers, [1, 5], "append", "环节不同").status_code == 400

    with app.app_context(), db.tx() as conn:
        conn.execute("UPDATE task_assignee SET role = 'primary' WHERE task_id = 4")
    assert _batch(reader, member_headers, [1, 4], "overwrite", "<b>主责获准</b>").status_code == 200
    assert _deliverable(reader, 1) == _deliverable(reader, 4) == "<b>主责获准</b>"


def test_temporary_deliverables_use_the_temporary_tasks_primary_assignment(setup):
    app, client, headers = setup
    with app.app_context(), db.tx() as conn:
        resource = conn.execute(
            "INSERT INTO resource (name, kind, member_id, created_at) VALUES ('成员', 'person', 2, 0)"
        ).lastrowid
        conn.execute(
            "INSERT INTO task_assignee (task_id, skill_id, resource_id, role) VALUES (1, 1, ?, 'primary')",
            (resource,),
        )
        conn.execute("INSERT INTO resource_skill (resource_id, skill_id) VALUES (?, 1)", (resource,))
    reader = app.test_client()
    member_headers = login(reader, "reader")
    response = reader.post("/api/tasks/1/temp", headers=member_headers, json={"name": "补拍"})
    assert response.status_code == 201
    child = response.json["task"]["id"]
    assert _patch(reader, member_headers, child, "当前主责不能写").status_code == 403

    response = reader.patch(f"/api/tasks/{child}", headers=member_headers, json={
        "assignees": [{"skill_id": 1, "resource_id": resource}],
    })
    assert response.status_code == 200
    assert _patch(reader, member_headers, child, "<strong>补拍交付物</strong>").status_code == 200
    assert _deliverable(client, child) == "<strong>补拍交付物</strong>"
