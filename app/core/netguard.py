"""公网地址校验（SSRF 护栏）：拒绝非 http(s)、不可解析、以及任何非公网（is_global=False）地址。

所有"按外部 URL 下载内容"的入口（sources/url、research pdf_url 等）统一走这里，
校验规则只在一处实现，避免各端点各写一份而漏掉某类地址。
is_global 一把覆盖 private/loopback/link-local/reserved/unspecified/CGNAT 100.64.0.0/10 等特留段；
组播在部分 Python 版本上 is_global=True，需额外判 is_multicast；
RFC 5737 文档段（192.0.2/24、198.51.100/24、203.0.113/24）部分版本被标为 private，
但 IANA 保证永不分配、公网不可路由（不可能指向内网），不作为拒绝理由。
fetch_public 在其上提供手动重定向跟随：每一跳（含相对 Location）都重新校验，最多 5 跳。
注意：DNS 解析后校验，仍有 rebinding TOCTOU 窗口；要完全堵死需固定解析器（请求时锁同一 IP）。
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

# RFC 5737 文档专用网段：IANA 保证不分配给真实网络，公网不可路由，
# 因此无法被用作 SSRF 跳板；但 Python ≥3.11 把它们标进 is_private/is_global=False，
# 需要显式放行，否则文档里常用的"公网示例 IP"会被误拒
_DOC_NETS = (
    ipaddress.ip_network("192.0.2.0/24"),    # TEST-NET-1
    ipaddress.ip_network("198.51.100.0/24"),  # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),   # TEST-NET-3
)


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.version == 4 and any(ip in n for n in _DOC_NETS):
        return True
    return ip.is_global and not ip.is_multicast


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
        # not is_global 一把覆盖 private/loopback/link_local/reserved/unspecified/CGNAT；
        # 组播在 Python 3.12 上 is_global 仍为 True，补一道；多 IP 时任一非公网即拒绝
        if not _is_public_ip(ip):
            raise ValueError(f"refusing to fetch non-public address: {host}")


def fetch_public(url: str, timeout: int = 60) -> httpx.Response:
    """抓取公网 URL；手动跟随重定向（301/302/303/307/308），每一跳都重新过公网校验。

    httpx.get(follow_redirects=True) 跟随时没有护栏——外部页面可 302 弹进内网（SSRF）。
    相对 Location 按当前跳 URL 解析（urljoin）；最多 5 跳（含首跳共 6 次请求），超出即拒。
    """
    cur = url
    for _ in range(6):
        assert_public_url(cur)
        r = httpx.get(cur, timeout=timeout, follow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("location") or ""
            if not loc:
                raise ValueError("redirect without location")
            cur = urljoin(cur, loc)
            continue
        r.raise_for_status()
        return r
    raise ValueError("too many redirects")
