"""Flask 和种子脚本共用的环境配置。"""

import os
import secrets
from pathlib import Path


DEFAULT_DATABASE_URL = "sqlite:///./data/app.sqlite"
SQLITE_URL_PREFIX = "sqlite:///"
DEFAULT_COS_PREFIX = "omniplan"
PROCESS_SECRET_KEY = secrets.token_urlsafe(32)


def database_path() -> Path:
    url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL).strip()
    prefix, separator, path = url.partition(SQLITE_URL_PREFIX)
    if prefix or not separator or not path or path == ":memory:":
        raise ValueError("DATABASE_URL 必须使用 sqlite:/// 加文件路径")
    return Path(path).resolve()


def app_config() -> dict:
    return {
        "DATABASE_PATH": database_path(),
        "HOST": os.environ.get("HOST") or "127.0.0.1",
        "PORT": int(os.environ.get("PORT", "8000")),
        "PROJECT_NAME": os.environ.get("PROJECT_NAME") or "OmniPlan",
        "SECRET_KEY": os.environ.get("SECRET_KEY") or PROCESS_SECRET_KEY,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "COS_SECRET_ID": os.environ.get("COS_SECRET_ID", ""),
        "COS_SECRET_KEY": os.environ.get("COS_SECRET_KEY", ""),
        "COS_REGION": os.environ.get("COS_REGION", ""),
        "COS_BUCKET": os.environ.get("COS_BUCKET", ""),
        "COS_PREFIX": os.environ.get("COS_PREFIX", DEFAULT_COS_PREFIX),
    }
