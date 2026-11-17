"""arXiv 抓取：export API（Atom），按最近回看窗口取候选池。"""

from __future__ import annotations

import logging
import random
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx

from app.config import settings

_NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
log = logging.getLogger("kb.arxiv")
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0


class ArxivUnavailable(RuntimeError):
    """arXiv 暂时不可用；调用方应把它记录为来源失败，而不是当成空结果。"""


def _throttle() -> None:
    """串行化同一进程内的 arXiv 请求，避免并发任务触发共享出口限流。"""
    global _LAST_REQUEST_AT
    interval = max(0.0, float(settings.arxiv_min_interval))
    with _REQUEST_LOCK:
        wait = interval - (time.monotonic() - _LAST_REQUEST_AT)
        if wait > 0:
            time.sleep(wait)
        _LAST_REQUEST_AT = time.monotonic()


def _retry_after(value: str) -> float | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return max(0.0, (dt.astimezone(UTC) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _backoff(attempt: int, status: int, headers: dict) -> float:
    """计算带抖动的退避；Retry-After 优先，避免 429 时快速连打。"""
    retry = _retry_after(str(headers.get("retry-after", ""))) if status == 429 else None
    if retry is None:
        base = 30.0 if status == 429 else 5.0
        retry = base * (2**attempt) + random.uniform(0.0, min(10.0, base))
    return min(max(0.0, float(settings.arxiv_retry_max_delay)), max(3.0, retry))


def _request(url: str, *, headers: dict | None = None, timeout: float = 60) -> httpx.Response:
    """统一 arXiv 请求：限速、显式代理和可控退避重试。"""
    attempts = max(1, int(settings.arxiv_retry_attempts))
    proxy = (settings.arxiv_proxy or "").strip() or None
    retryable = {408, 425, 429, 500, 502, 503, 504}
    last_error: Exception | None = None
    for attempt in range(attempts):
        _throttle()
        try:
            r = httpx.get(
                url,
                headers=headers,
                timeout=timeout,
                follow_redirects=True,
                proxy=proxy,
                # 配置了显式代理时不再叠加 HTTP(S)_PROXY；未配置时保留 httpx 默认行为。
                trust_env=not bool(proxy),
            )
        except httpx.TransportError as e:
            last_error = e
            if attempt >= attempts - 1:
                raise ArxivUnavailable(f"network error after {attempts} attempts: {e}") from e
            delay = _backoff(attempt, 503, {})
            log.warning("arXiv network error; retry %d/%d in %.1fs: %s", attempt + 1, attempts - 1, delay, e)
            time.sleep(delay)
            continue

        status = int(getattr(r, "status_code", 200))
        if status in retryable:
            if attempt >= attempts - 1:
                try:
                    r.raise_for_status()
                except Exception as e:
                    raise ArxivUnavailable(f"HTTP {status} after {attempts} attempts: {e}") from e
                raise ArxivUnavailable(f"HTTP {status} after {attempts} attempts")
            headers_ = getattr(r, "headers", {}) or {}
            delay = _backoff(attempt, status, headers_)
            log.warning("arXiv HTTP %s; retry %d/%d in %.1fs", status, attempt + 1, attempts - 1, delay)
            time.sleep(delay)
            continue
        try:
            r.raise_for_status()
        except Exception as e:
            raise ArxivUnavailable(f"HTTP error: {e}") from e
        return r
    raise ArxivUnavailable(f"request failed: {last_error or 'unknown error'}")


def parse_atom(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall("a:entry", _NS):
        raw_id = e.findtext("a:id", default="", namespaces=_NS) or ""
        m = re.search(r"abs/([^v]+(?:\.\d+)?)(v(\d+))?", raw_id)
        aid = m.group(1) if m else raw_id
        latest_version = int(m.group(3)) if (m and m.group(3)) else 1
        title = " ".join((e.findtext("a:title", default="", namespaces=_NS) or "").split())
        summary = " ".join((e.findtext("a:summary", default="", namespaces=_NS) or "").split())
        authors = "; ".join(
            (a.findtext("a:name", default="", namespaces=_NS) or "") for a in e.findall("a:author", _NS)
        )
        published = (e.findtext("a:published", default="", namespaces=_NS) or "")[:10]
        primary = e.findtext("arxiv:primary_category", default="", namespaces=_NS) or ""
        out.append({
            "external_id": aid, "title": title, "authors": authors, "abstract": summary,
            "url": f"https://arxiv.org/abs/{aid}", "pdf_url": f"https://arxiv.org/pdf/{aid}",
            "published": published, "venue": "arXiv", "category": primary,
            "latest_version": latest_version,
        })
    return out


def fetch(categories: list[str], limit: int = 40) -> list[dict]:
    category_q = " OR ".join(f"cat:{c}" for c in categories)
    days = max(1, int(settings.radar_lookback_days))
    today = datetime.now(UTC).date()
    start = (today - timedelta(days=days - 1)).strftime("%Y%m%d0000")
    end = today.strftime("%Y%m%d2359")
    headers = {"User-Agent": settings.arxiv_user_agent}

    def request(search_query: str) -> list[dict]:
        url = (
            "https://export.arxiv.org/api/query?"
            f"search_query={quote(search_query)}&sortBy=submittedDate&sortOrder=descending&max_results={limit}"
        )
        return parse_atom(_request(url, headers=headers, timeout=60).text)

    window_q = f"({category_q}) AND submittedDate:[{start} TO {end}]" if category_q else f"submittedDate:[{start} TO {end}]"
    rows = request(window_q)
    if rows or not category_q:
        return rows
    # 周末、节假日或 arXiv 数据延迟时窗口可能为空；回退到最新候选，避免整页无内容。
    return request(category_q)


def version_info(arxiv_id: str) -> dict:
    """取某论文最新版本号（P2 版本跟踪）。尽力而为，失败返回 {}。"""
    try:
        entries = fetch_by_id(arxiv_id)
    except Exception:
        return {}
    if not entries:
        return {}
    e = entries[0]
    return {"external_id": e["external_id"], "latest_version": int(e.get("latest_version") or 1),
            "published": e["published"], "title": e["title"]}


def fetch_by_id(arxiv_id: str) -> list[dict]:
    url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
    r = _request(url, headers={"User-Agent": settings.arxiv_user_agent}, timeout=30)
    return parse_atom(r.text)
