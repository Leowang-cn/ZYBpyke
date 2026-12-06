"""Store task notes as sanitized rich text while preserving older plain text."""

from html import unescape
from time import time

import nh3
from markupsafe import escape
from werkzeug.exceptions import BadRequest

import db
from services.task_status import get_task, require_primary


# Before rich-text editing, deliverable values were displayed as literal text.
HTML_PREFIX = "<!-- omniplan:rich-text -->"
REMOVE_CONTENT = {"script", "style", "iframe", "object", "embed", "svg", "math", "template"}
HTML_CLEANER = nh3.Cleaner(
    tags={"a", "b", "blockquote", "br", "code", "div", "em", "i", "li", "ol", "p",
          "pre", "s", "strong", "u", "ul"},
    clean_content_tags=REMOVE_CONTENT,
    attributes={"a": {"href"}},
    set_tag_attribute_values={"a": {"target": "_blank"}},
    url_schemes={"http", "https", "mailto"},
    url_relative="deny",
)
TEXT_CLEANER = nh3.Cleaner(tags=set(), clean_content_tags=REMOVE_CONTENT, attributes={})


def deliverable_html(value):
    if value.startswith(HTML_PREFIX):
        return HTML_CLEANER.clean(value.removeprefix(HTML_PREFIX))
    return str(escape(value)).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _clean_content(content):
    if not isinstance(content, str) or "\0" in content:
        raise BadRequest("请提交有效的交付物内容")
    try:
        content.encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest("交付物包含无效字符") from error
    cleaned = HTML_CLEANER.clean(content).strip()
    if not unescape(TEXT_CLEANER.clean(cleaned)).replace("\u200b", "").strip():
        return ""
    return cleaned


def _store(content):
    return HTML_PREFIX + content if content else ""


def update_deliverable(task_id, content, actor):
    cleaned = _clean_content(content)
    with db.tx() as conn:
        task = get_task(conn, task_id)
        require_primary(conn, task, actor)
        conn.execute(
            "UPDATE task SET deliverable = ?, updated_at = ? WHERE id = ?",
            (_store(cleaned), int(time()), task_id),
        )
        return {**dict(get_task(conn, task_id)), "deliverable": cleaned}


def batch_update_deliverables(task_ids, mode, content, actor):
    cleaned = _clean_content(content)
    if mode == "append" and not cleaned:
        raise BadRequest("请填写要追加的交付物")

    with db.tx() as conn:
        tasks = [get_task(conn, task_id) for task_id in task_ids]
        for task in tasks:
            require_primary(conn, task, actor)
        if any(task["is_temp"] for task in tasks):
            raise BadRequest("批量交付物须选择主环节")
        if len({task["segment_id"] for task in tasks}) != len(tasks):
            raise BadRequest("请选择不同段的同一环节")
        if len({task["step_id"] for task in tasks}) != 1:
            raise BadRequest("请选择同一工作流环节")
        now = int(time())
        updates = []
        for task in tasks:
            current = task["deliverable"]
            updated = cleaned
            if mode == "append" and current.strip():
                updated = deliverable_html(current) + "<br>" + cleaned
            updates.append((_store(updated), now, task["id"]))
        conn.executemany("UPDATE task SET deliverable = ?, updated_at = ? WHERE id = ?", updates)
    return {"updated": len(task_ids), "task_ids": task_ids}
