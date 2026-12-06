"""Task statistics for the selected subject, course, or segment."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from blueprints.auth import login_required
from services.stats import SCOPES, get_stats


stats = Blueprint("stats", __name__, url_prefix="/api")
SQLITE_MAX_INTEGER = 2**63 - 1


@stats.get("/stats")
@login_required
def report():
    scope = request.args.get("scope")
    if scope not in SCOPES:
        raise BadRequest("请选择学科、课程或段统计")
    try:
        scope_id = int(request.args.get("id", ""))
    except ValueError as error:
        raise BadRequest("统计对象 ID 须为正整数") from error
    if not 0 < scope_id <= SQLITE_MAX_INTEGER:
        raise BadRequest("统计对象 ID 超出范围")
    return jsonify(get_stats(scope, scope_id))
