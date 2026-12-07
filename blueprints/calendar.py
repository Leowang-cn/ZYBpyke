"""Calendar and capacity API endpoints."""

from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest, NotFound

import db
from blueprints.auth import admin_required, login_required
from services import calendar as service, settings
from services.capacity import capacity_report
from services.scheduling import DEFAULT_SETTINGS


calendar = Blueprint("calendar", __name__, url_prefix="/api")
SQLITE_MAX_INTEGER = 2**63 - 1
MAX_HOLIDAY_DATES = 366
SHANGHAI = ZoneInfo("Asia/Shanghai")


def _date(value):
    try:
        day = date.fromisoformat(value)
        if value != day.isoformat():
            raise ValueError
        return day
    except (TypeError, ValueError) as error:
        raise BadRequest("日期须采用 YYYY-MM-DD") from error


def _range():
    start_text = request.args.get("from")
    end_text = request.args.get("to")
    if start_text is None and end_text is None:
        today = datetime.now(SHANGHAI).date()
        return today, today + timedelta(days=6)
    start, end = _date(start_text), _date(end_text)
    if start > end:
        raise BadRequest("结束日期须等于或晚于开始日期")
    return start, end


def _hours(value):
    if type(value) not in (int, float) or not 0 <= value <= 24:
        raise BadRequest("可用工时须在 0 到 24 小时之间")
    return value


def _resource_id(value):
    if not 0 < value <= SQLITE_MAX_INTEGER:
        raise NotFound("资源不存在")
    return value


def _day_change():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not {"date", "hours"} <= data.keys() <= {"date", "hours", "note"}:
        raise BadRequest("请提交日期和可用工时")
    day = _date(data["date"]).isoformat()
    hours = None if data["hours"] is None else _hours(data["hours"])
    note = data.get("note", "")
    if not isinstance(note, str) or "\0" in note:
        raise BadRequest("请填写有效的备注")
    try:
        note.encode("utf-8")
    except UnicodeEncodeError as error:
        raise BadRequest("备注包含无效字符") from error
    return day, hours, note.strip()


@calendar.get("/calendar/days")
@login_required
def list_days():
    return jsonify(service.calendar_days(*_range()))


@calendar.put("/calendar/days")
@admin_required
def set_day():
    service.update_day(*_day_change())
    return jsonify(ok=True)


@calendar.put("/calendar/holidays")
@admin_required
def set_holidays():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() != {"ranges"}:
        raise BadRequest("请提交要设为节日的日期")
    ranges = data["ranges"]
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= MAX_HOLIDAY_DATES:
        raise BadRequest("请提交要设为节日的日期")
    days = set()
    for item in ranges:
        if not isinstance(item, dict) or item.keys() != {"from", "to"}:
            raise BadRequest("请提交节日的开始和结束日期")
        first, last = _date(item["from"]).toordinal(), _date(item["to"]).toordinal()
        if last < first:
            raise BadRequest("结束日期须等于或晚于开始日期")
        if last - first + 1 > MAX_HOLIDAY_DATES:
            raise BadRequest(f"每次最多设置 {MAX_HOLIDAY_DATES} 天节日")
        days.update(range(first, last + 1))
        if len(days) > MAX_HOLIDAY_DATES:
            raise BadRequest(f"每次最多设置 {MAX_HOLIDAY_DATES} 天节日")
    service.set_holidays(date.fromordinal(day).isoformat() for day in sorted(days))
    return jsonify(count=len(days))


@calendar.get("/calendar/resources/<int:resource_id>")
@login_required
def list_resource_days(resource_id):
    return jsonify(service.calendar_days(*_range(), resource_id=_resource_id(resource_id)))


@calendar.put("/calendar/resources/<int:resource_id>")
@admin_required
def set_resource_day(resource_id):
    service.update_day(*_day_change(), resource_id=_resource_id(resource_id))
    return jsonify(ok=True)


@calendar.get("/settings")
@admin_required
def get_settings():
    response = jsonify(settings.global_settings())
    response.cache_control.no_store = True
    return response


@calendar.patch("/settings")
@admin_required
def update_settings():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or data.keys() - (DEFAULT_SETTINGS.keys() | {"max_upload_gb"}):
        raise BadRequest("请提交工作窗口、默认日容量或上传上限")
    changes = {}
    for key, value in data.items():
        if key == "max_upload_gb":
            if type(value) not in (int, float) or not 1 / settings.GIB <= value <= settings.MAX_UPLOAD_GB:
                raise BadRequest("上传上限必须大于 0 且不超过 5 GB")
            changes[key] = value
        elif key in settings.CAPACITY_FIELDS:
            changes[key] = _hours(value)
        elif isinstance(value, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            changes[key] = value
        else:
            raise BadRequest("工作时段须采用 HH:MM")
    return jsonify(settings.update_settings(changes))


@calendar.get("/capacity")
@login_required
def get_capacity():
    first, last = _range()
    value = request.args.get("resource_id")
    resource_id = None
    if value is not None:
        try:
            resource_id = int(value)
        except ValueError as error:
            raise BadRequest("资源 ID 须为正整数") from error
        if not 0 < resource_id <= SQLITE_MAX_INTEGER:
            raise BadRequest("资源 ID 超出范围")
    with db.read() as conn:
        return jsonify(capacity_report(conn, first, last, resource_id))
