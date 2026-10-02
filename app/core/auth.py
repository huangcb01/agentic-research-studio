"""极简鉴权：单密码 → HMAC token。绑定非环回地址时必须启用。

Token 按 30 天时间桶签名：当前桶与上一桶（宽限期）内的 token 均有效，
避免滚动换 secret 或时钟微差导致全员会话突然失效。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from app.config import settings
from app.core import paths

_BUCKET_SECS = 30 * 86400


def _secret() -> bytes:
    p = paths.state_dir() / ".auth_secret"
    if not p.exists():
        p.write_text(secrets.token_hex(32))
    return p.read_bytes()


def _bucket_now() -> int:
    return int(time.time()) // _BUCKET_SECS


def _sign(password: str, bucket: int) -> str:
    return hmac.new(_secret(), f"{password}|{bucket}".encode(), hashlib.sha256).hexdigest()


def issue_token(password: str) -> str:
    return _sign(password, _bucket_now())


def is_valid_token(token: str | None) -> bool:
    if not token or not settings.auth_password:
        return False
    b = _bucket_now()
    return any(hmac.compare_digest(_sign(settings.auth_password, bb), token) for bb in (b, b - 1))


def login(password: str) -> str | None:
    if not settings.auth_enabled:
        return "disabled"
    if password and hmac.compare_digest(password, settings.auth_password):
        return issue_token(password)
    return None
