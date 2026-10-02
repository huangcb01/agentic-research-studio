"""公网地址校验（SSRF 护栏）：拒绝非 http(s)、不可解析、以及私网/环回/链路本地/保留地址。

所有"按外部 URL 下载内容"的入口（sources/url、research pdf_url 等）统一走这里，
校验规则只在一处实现，避免各端点各写一份而漏掉某类地址。
注意：DNS 解析后校验，仍有 rebinding TOCTOU 窗口；要完全堵死需固定解析器（请求时锁同一 IP）。
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def assert_public_url(url: str) -> None:
    """URL 不可安全地从公网抓取时抛 ValueError（消息可直接作为对用户的 400 文案）。"""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs are supported")
    host = u.hostname
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80))
    except socket.gaierror as e:
        raise ValueError(f"host not resolvable: {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified:
            raise ValueError(f"refusing to fetch non-public address: {host}")
