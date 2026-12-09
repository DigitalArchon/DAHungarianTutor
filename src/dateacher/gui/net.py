# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt network requests that keep to netpolicy, redirects included.

Qt's own redirect policies would follow http -> http to anywhere (an allowed
local address redirecting to a plain-HTTP site); here every hop is checked.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest

from .. import netpolicy

log = logging.getLogger(__name__)


def request(url: str, timeout_ms: int) -> QNetworkRequest:
    """A request for an already-checked URL; pair the reply with checked()."""
    req = QNetworkRequest(QUrl(url))
    req.setTransferTimeout(timeout_ms)
    req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                     QNetworkRequest.RedirectPolicy.UserVerifiedRedirectPolicy)
    return req


def checked(reply: QNetworkReply) -> QNetworkReply:
    """Follow a redirect only to where netpolicy allows; otherwise stop the reply."""
    def redirected(target: QUrl) -> None:
        try:
            netpolicy.check_url(reply.url().resolved(target).toString())
        except netpolicy.InsecureURL as exc:
            log.info("redirect refused: %s", exc)
            reply.abort()
            return
        reply.redirectAllowed.emit()
    reply.redirected.connect(redirected)
    return reply
