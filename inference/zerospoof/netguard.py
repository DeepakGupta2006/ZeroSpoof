"""Outbound-URL safety for webhooks (SSRF protection).

A customer chooses the webhook URL, and the server then makes a request to it. Without checks, a URL like
http://169.254.169.254/ (cloud metadata) or http://10.0.0.5:6379/ (an internal Redis) turns the webhook feature
into a way to reach the server's private network.

Rules
  * Only http/https, a host name, no user:password in the URL.
  * ALWAYS blocked: link-local (169.254.0.0/16, fe80::/10, includes cloud metadata), unspecified (0.0.0.0, ::),
    multicast, reserved, and the well-known metadata host names.
  * Blocked unless ZS_ALLOW_PRIVATE_WEBHOOKS=1 (default on in dev, off in prod): loopback, private ranges,
    carrier-grade NAT, i.e. anything that is not a public internet address. Dev keeps this on so
    tools/webhook_receiver.py on localhost works.
  * The address check runs when the webhook is registered AND again right before every delivery,
    because a host name can start pointing somewhere else later (DNS rebinding).

Limit: between this check and the actual connection the name is resolved again by the HTTP client, so a hostile
DNS server can still race the check. For a hard guarantee run webhook delivery through an egress proxy or
firewall that blocks private ranges. See docs/API.md.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Callable
from urllib.parse import urlsplit

from .config import settings

BLOCKED_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


def resolve(host: str) -> list[str]:
    """All addresses a host name currently resolves to ([] if it does not resolve)."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return sorted({i[4][0] for i in infos})


def _addr_problem(addr: str) -> str | None:
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return f"not an IP address: {addr}"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped  # ::ffff:169.254.169.254 must not slip through
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return f"address {ip} is not allowed (link-local, unspecified or multicast)"
    if ip.is_loopback or ip.is_private:  # checked before is_reserved: Python files ::1 under reserved
        if not settings.allow_private_webhooks:
            return f"address {ip} is not a public internet address"
        return None
    if ip.is_reserved:
        return f"address {ip} is reserved"
    if not settings.allow_private_webhooks and not ip.is_global:
        return f"address {ip} is not a public internet address"
    return None


def check_url(url: str, resolver: Callable[[str], list[str]] = resolve) -> str | None:
    """Return None if the URL is acceptable, otherwise a short human-readable reason."""
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port  # .port raises ValueError for a bad port
    except ValueError:
        return "malformed URL"
    if parts.scheme not in ("http", "https"):
        return "only http and https URLs are allowed"
    if not host:
        return "URL has no host"
    if parts.username is not None or parts.password is not None:
        return "credentials in the URL are not allowed"
    if host.lower().rstrip(".") in BLOCKED_HOSTS:
        return f"host {host} is not allowed"
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    addrs = [host] if literal else resolver(host)
    for a in addrs:
        problem = _addr_problem(a)
        if problem:
            return problem if literal else f"{host} resolves to a blocked target: {problem}"
    if not literal and not addrs and not settings.allow_private_webhooks:
        return f"{host} does not resolve"
    return None
