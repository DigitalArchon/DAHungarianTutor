# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTPS only, except for local addresses and Tor onion services.

A plain-http URL for anywhere else is rejected with a clear message. It is
never used, and never quietly rewritten to https.

A host is judged as written, never looked up, and whole: "127.0.0.1%2e.evil.com"
is a name DNS is asked for, not 127.0.0.1, and "192.168.1.50." (a dot after it)
is a name too. Only a plain DNS name counts as a .local, .localhost or .onion
name. (The rules of DA Toolkit's llm/netguard.py, with .onion allowed.)

A request that carries a key never follows a redirect: urllib would repeat it,
key and all, to wherever the answer points. Local addresses are reached
directly, not through a proxy the environment names.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import ssl
import sys
import time
import urllib.request
from urllib.parse import urlsplit

# The User-Agent of every request the app makes: its name, and nothing about this
# computer or the software in it. urllib's own ("Python-urllib/3.12") names the
# version of Python; the openers below send this one instead, to every address.
USER_AGENT = "DAHungarianTutor"


class InsecureURL(ValueError):
    pass


class RedirectRefused(InsecureURL):
    """A request carrying a key was answered with a redirect, which isn't followed."""


# What no address has in it, and that parsers may read differently.
UNSAFE = re.compile(r"[\\\s\x00-\x1f\x7f]")
# A name a resolver reads as written: "%", "/" and the like could reach DNS as another.
_DNS_NAME = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*")
# Everything up to the last "@" before a query or fragment: where a password may be.
_UP_TO_AT = re.compile(r"^((?:[^:/?#]+:)?//)?[^?#]*@")

_LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "::1/128", "fc00::/7", "fe80::/10")]


def _is_dns_name(host: str) -> bool:
    return bool(_DNS_NAME.fullmatch(host.strip().lower().rstrip(".")))


def _address(host: str):
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def is_local_host(host: str) -> bool:
    host = (host or "").strip().lower()
    if host.endswith(".") and _address(host.rstrip(".")) is not None:
        return False            # "192.168.1.50." is a name, which DNS answers for
    host = host.rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return _is_dns_name(host)
    ip = _address(host)
    if ip is None:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # Exactly these: is_private also counts documentation, benchmarking and
    # shared-address (CGNAT) ranges, which aren't the user's own network.
    return any(ip in net for net in _LOCAL_NETS if net.version == ip.version)


def is_onion(host: str) -> bool:
    host = (host or "").strip().lower().rstrip(".")
    return host.endswith(".onion") and _is_dns_name(host)


def shown(url) -> str:
    """`url` as it may be shown or logged: without a user name and password written
    into it (https://alice:secret@host/). Never raises."""
    text = str(url or "")
    try:
        parts = urlsplit(text)
        _ = parts.port                  # raises on a port no address can have
    except ValueError:
        parts = None
    if parts is None or not parts.netloc:
        return _UP_TO_AT.sub(r"\1…@", text, count=1)
    if "@" not in parts.netloc:
        return text
    return parts._replace(netloc="…@" + parts.netloc.rsplit("@", 1)[1]).geturl()


def check_url(url: str) -> str:
    """Return `url` if it may be used; raise InsecureURL otherwise."""
    text = url.strip()
    if UNSAFE.search(text):
        raise InsecureURL(f"{shown(text)!r} isn't a web address: an address has no spaces, "
                          "backslashes or control characters in it")
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        _ = parts.port                  # raises on a port no address can have
    except ValueError:                  # "http://[fd00::5", half typed
        raise InsecureURL(f"{shown(text)!r} isn't a web address") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not host:
        raise InsecureURL(f"{shown(text)!r} is not an http(s) URL")
    if scheme == "https":
        return url
    if is_local_host(host) or is_onion(host):
        return url
    raise InsecureURL(
        f"{shown(text)!r} uses plain http to a non-local address; only https is allowed there"
    )


# Headers that carry a key or a token.
_CREDENTIALS = ("authorization", "ocp-apim-subscription-key", "x-api-key")


def carries_key(request: urllib.request.Request) -> bool:
    names = {k.lower() for k in (*request.headers, *request.unredirected_hdrs)}
    return any(name in names for name in _CREDENTIALS)


class BodylessRedirects(urllib.request.HTTPRedirectHandler):
    """urllib drains a redirect's body in one unbounded read. We only need Location."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and fp is not None:
            fp.close()
        return redirected


class _SafeRedirects(BodylessRedirects):
    """Follow a redirect only to an address check_url allows: https, or plain http to a
    local address. urllib would otherwise follow https -> http silently, with headers.
    A request that carries a key follows none at all."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if carries_key(req):
            raise RedirectRefused(
                f"{urlsplit(req.full_url).hostname} answered with a redirect; "
                "a request that carries a key doesn't follow one")
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener(*handlers):
    if sys.platform == "win32":
        # Windows builds its trusted chains on demand. A snapshot of roots
        # already cached on the PC misses valid issuers on a fresh install.
        import truststore
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.set_alpn_protocols(["http/1.1"])
        handlers += (urllib.request.HTTPSHandler(context=context),)
    return plain(urllib.request.build_opener(_SafeRedirects, *handlers))


def plain(opener: urllib.request.OpenerDirector) -> urllib.request.OpenerDirector:
    """`opener`, sending USER_AGENT with every request that doesn't name its own."""
    opener.addheaders = [("User-agent", USER_AGENT)]
    return opener


_opener = _build_opener()
# Local addresses directly: a proxy the environment names is for the internet.
_local_opener = _build_opener(urllib.request.ProxyHandler({}))


def urlopen(request, timeout: float):
    """urllib.request.urlopen, refusing redirects that leave https (and any redirect
    for a request that carries a key)."""
    url = request if isinstance(request, str) else request.full_url
    check_url(url)
    host = urlsplit(url.strip()).hostname or ""
    opener = _local_opener if is_local_host(host) else _opener
    return opener.open(request, timeout=timeout)


class TooLarge(OSError):
    pass


def error_body(error, deadline: float, limit: int) -> bytes:
    """Read an HTTP error under the original request's limits and close its socket."""
    with error:
        try:
            return read_all(error.fp, deadline, limit)
        except (OSError, http.client.HTTPException):
            return b""


def read_all(response, deadline: float, limit: int) -> bytes:
    """The whole body of `response`, by `deadline` (time.monotonic()) and at most `limit`
    bytes. The socket's timeout is per read: a reply that trickles in a few bytes at a
    time would otherwise go on for as long as it trickles. Raises TimeoutError,
    TooLarge, or http.client.IncompleteRead for a body cut off before its end."""
    data = bytearray()
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the answer took too long")
        _limit_wait(response, left)
        chunk = response.read1(min(65536, limit - len(data) + 1))
        if not chunk:
            break
        if len(data) + len(chunk) > limit:
            raise TooLarge(f"the answer is larger than {limit >> 20} MB")
        data.extend(chunk)
    headers = getattr(response, "headers", None)
    length = ((headers.get("Content-Length") if headers is not None else "") or "").strip()
    if length.isdigit() and int(length) > len(data):
        raise http.client.IncompleteRead(bytes(data), int(length) - len(data))
    return bytes(data)


def _limit_wait(response, seconds: float) -> None:
    """Wait at most `seconds` for the next piece of the body (best effort)."""
    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
    try:
        if sock is not None:
            sock.settimeout(max(0.05, seconds))
    except OSError:
        pass


def key_problem(key: str, label: str, where: str = "Settings › AI") -> str | None:
    """Why `key` can't be sent in a header, or None. Says nothing of the key itself: a
    key pasted with a line break or a zero-width space was refused in words quoting it."""
    if key and (not key.isascii() or UNSAFE.search(key)):
        return (f"The {label} key has a space, a line break or another character no key "
                f"has in it (picked up where it was copied from, perhaps). Enter it again "
                f"in {where}.")
    return None

