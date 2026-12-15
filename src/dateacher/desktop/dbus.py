# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Small D-Bus helpers over jeepney (pure Python, no GLib).

Every call has a timeout. None of this ever runs on the GUI thread: the
desktop probe runs it on a worker thread, and the service its own thread.
"""

from __future__ import annotations

import os
from typing import Any

from jeepney import DBusAddress, MessageFlag, MessageType, new_method_call
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import DBusConnection, open_dbus_connection

CALL_TIMEOUT = 2.0


class DBusError(Exception):
    def __init__(self, name: str, text: str = ""):
        super().__init__(f"{name}: {text}" if text else name)
        self.name = name


def connect() -> DBusConnection:
    """The session bus. OSError if there is none (no DBUS_SESSION_BUS_ADDRESS: started
    outside a desktop session), as when it can't be reached."""
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        raise OSError("no session bus (DBUS_SESSION_BUS_ADDRESS isn't set)")
    return open_dbus_connection(bus="SESSION", auth_timeout=CALL_TIMEOUT)


def call(conn: DBusConnection, dest: str, path: str, iface: str, member: str,
         signature: str | None = None, body: tuple = (),
         timeout: float = CALL_TIMEOUT, *, auto_start: bool = True) -> tuple:
    addr = DBusAddress(path, bus_name=dest, interface=iface)
    msg = new_method_call(addr, member, signature, body)
    if not auto_start:
        msg.header.flags |= MessageFlag.no_auto_start
    reply = conn.send_and_get_reply(msg, timeout=timeout)
    if reply.header.message_type == MessageType.error:
        text = reply.body[0] if reply.body and isinstance(reply.body[0], str) else ""
        raise DBusError(reply.header.fields.get(4, "error"), text)  # 4 = error_name
    return reply.body


def get_property(conn: DBusConnection, dest: str, path: str, iface: str, name: str,
                 timeout: float = CALL_TIMEOUT, *, auto_start: bool = True) -> Any:
    (variant,) = call(conn, dest, path, "org.freedesktop.DBus.Properties", "Get", "ss",
                      (iface, name), timeout, auto_start=auto_start)
    return variant[1]  # (signature, value)


def has_owner(conn: DBusConnection, name: str, timeout: float = CALL_TIMEOUT) -> bool:
    reply = conn.send_and_get_reply(message_bus.NameHasOwner(name), timeout=timeout)
    return bool(reply.body[0])


def add_match(conn: DBusConnection, rule, timeout: float = CALL_TIMEOUT) -> None:
    conn.send_and_get_reply(message_bus.AddMatch(rule), timeout=timeout)
