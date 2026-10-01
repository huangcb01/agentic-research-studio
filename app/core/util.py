"""ids + small shared helpers."""

import json
import uuid


def new_id(prefix: str = "") -> str:
    v = uuid.uuid4().hex[:12]
    return f"{prefix}{v}" if prefix else v


def jloads(s: str | None, default):
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)