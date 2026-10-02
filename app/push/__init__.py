"""推送渠道扩展点（P2）：飞书机器人 / SMTP 邮件；未配置时仅记录事件（应用内雷达仍是主渠道）。"""

from __future__ import annotations

import logging
import smtplib
from email.header import Header
from email.mime.text import MIMEText

import httpx

from app.config import settings
from app.core import db

log = logging.getLogger("kb.push")


def _log(channel: str, title: str, status: str, detail: str = "") -> None:
    db.record_event("push", f"push-{channel}", title, {"status": status, "detail": detail[:300]})


def send_feishu(title: str, body: str) -> bool:
    url = settings.push_feishu_webhook
    if not url:
        return False
    try:
        r = httpx.post(
            url,
            json={"msg_type": "text", "content": {"text": f"{title}\n{body[:1500]}"}},
            timeout=15,
        )
        ok = r.status_code == 200
        _log("feishu", title, "ok" if ok else f"http-{r.status_code}", r.text[:200])
        return ok
    except Exception as e:
        _log("feishu", title, "error", str(e))
        return False


def send_email(title: str, body: str) -> bool:
    s = settings
    if not (s.smtp_host and s.smtp_to and s.smtp_user):
        return False
    msg = MIMEText(body[:4000], "plain", "utf-8")
    # 先转 str（RFC 2047 编码），与 email.generator 序列化 Header 的行为一致
    msg["Subject"] = str(Header(title, "utf-8"))
    msg["From"] = s.smtp_user
    msg["To"] = s.smtp_to
    try:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=30) as srv:
            srv.login(s.smtp_user, s.smtp_password)
            srv.sendmail(s.smtp_user, [s.smtp_to], msg.as_string())
        _log("email", title, "ok")
        return True
    except Exception as e:
        _log("email", title, "error", str(e))
        return False


def send(title: str, body: str) -> dict:
    """按配置分发；至少记录一次事件。"""
    sent = []
    if settings.push_feishu_webhook and send_feishu(title, body):
        sent.append("feishu")
    if settings.smtp_host and settings.smtp_to and send_email(title, body):
        sent.append("email")
    if not sent and not settings.push_feishu_webhook and not (settings.smtp_host and settings.smtp_to):
        _log("none", title, "skipped", "no channel configured")
    return {"sent": sent}
