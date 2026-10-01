"""极简鉴权：单密码 → HMAC token。绑定非环回地址时必须启用。"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.config import settings
from app.core import paths


def _secret() -> bytes:
    p = paths.state_dir() / ".auth_secret"
    if not p.exists():
        p.write_text(secrets.token_hex(32))
    return p.read_bytes()


def issue_token(password: str) -> str:
    return hmac.new(_secret(), (password or "").encode(), hashlib.sha256).hexdigest()


def is_valid_token(token: str | None) -> bool:
    if not token or not settings.auth_password:
        return False
    return hmac.compare_digest(issue_token(settings.auth_password), token)


def login(password: str) -> str | None:
    if not settings.auth_enabled:
        return "disabled"
    if password and hmac.compare_digest(password, settings.auth_password):
        return issue_token(password)
    return None
