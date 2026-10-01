"""ids + small shared helpers."""

import json
import uuid
from datetime import UTC, datetime


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    v = uuid.uuid4().hex[:12]
    return f"{prefix}{v}" if prefix else v


def seg_id(source_id: str, seq: int) -> str:
    return f"{source_id}-{seq}"


def jloads(s: str | None, default):
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
