"""First-use lock and edit guard for a workflow."""

import json

from werkzeug.exceptions import Conflict


def assert_workflow_editable(workflow):
    if workflow["locked"]:
        raise Conflict("工作流已被段使用，配置已锁定")


def lock_workflow(conn, workflow_id, segment_id, actor_id, now):
    updated = conn.execute(
        "UPDATE workflow SET locked = 1 WHERE id = ? AND locked = 0",
        (workflow_id,),
    )
    if updated.rowcount:
        conn.execute(
            """
            INSERT INTO audit_log (entity, entity_id, action, detail, actor_id, created_at)
            VALUES ('workflow', ?, 'lock', ?, ?, ?)
            """,
            (workflow_id, json.dumps({"segment_id": segment_id}), actor_id, now),
        )
