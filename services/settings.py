"""Manage global work windows and upload configuration."""

import re

from flask import current_app
from werkzeug.exceptions import BadRequest

import db
from services.scheduling import SchedulingConflict, WorkCalendar, load_calendar_settings


GIB = 1024**3
MAX_UPLOAD_GB = 5
MAX_UPLOAD_BYTES = MAX_UPLOAD_GB * GIB
CAPACITY_FIELDS = {"weekday_hours", "weekend_hours"}
COS_PARAMETERS = (
    "COS_SECRET_ID",
    "COS_SECRET_KEY",
    "COS_REGION",
    "COS_BUCKET",
)
COS_FORMATS = {
    "COS_REGION": re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+"),
    "COS_BUCKET": re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?-[0-9]+"),
}


def load_upload_limit_gb(conn):
    row = conn.execute("SELECT value FROM setting WHERE key = 'max_upload_gb'").fetchone()
    if row is not None:
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            return MAX_UPLOAD_GB
        if 1 / GIB <= value <= MAX_UPLOAD_GB:
            return value
    return MAX_UPLOAD_GB


def upload_limit_bytes(conn):
    return int(load_upload_limit_gb(conn) * GIB)


def _cos_status(config):
    missing = []
    invalid = []
    for name in COS_PARAMETERS:
        value = config.get(name, "")
        if not value or (isinstance(value, str) and not value.strip()):
            missing.append(name)
        elif (
            not isinstance(value, str)
            or any(character.isspace() for character in value)
            or (name in COS_FORMATS and not COS_FORMATS[name].fullmatch(value))
        ):
            invalid.append(name)
    return {
        "configured": not missing and not invalid,
        "region": config.get("COS_REGION", ""),
        "bucket": config.get("COS_BUCKET", ""),
        "missing": missing,
        "invalid": invalid,
    }


def _settings_payload(conn, calendar_settings):
    return {
        **calendar_settings,
        **{key: float(calendar_settings[key]) for key in CAPACITY_FIELDS},
        "max_upload_gb": load_upload_limit_gb(conn),
    }


def global_settings():
    with db.read() as conn:
        settings = _settings_payload(conn, load_calendar_settings(conn))
    return {"settings": settings, "cos": _cos_status(current_app.config)}


def update_settings(changes):
    with db.tx() as conn:
        normalized = {key: str(value) for key, value in changes.items()}
        calendar_settings = load_calendar_settings(conn)
        calendar_settings.update({
            key: value for key, value in normalized.items() if key in calendar_settings
        })
        try:
            WorkCalendar(calendar_settings)
        except SchedulingConflict as error:
            raise BadRequest(error.description) from error
        conn.executemany(
            """
            INSERT INTO setting (key, value) VALUES (?, ?)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value
            """,
            normalized.items(),
        )
        settings = _settings_payload(conn, calendar_settings)
    return {"settings": settings, "cos": _cos_status(current_app.config)}
