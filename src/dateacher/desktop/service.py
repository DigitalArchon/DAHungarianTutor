# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""DAHungarianTutor's own D-Bus connection, on a thread of its own.

It:
- owns the name org.digitalarchon.DATeacher, so the KWin helper script can
  report the active window's fullscreen state (ReportFullscreen);
- sends notifications with actions ([Answer now] [Snooze]) and passes on
  ActionInvoked / NotificationClosed;
- runs the GlobalShortcuts portal session for the hotkey on Wayland.

The GUI talks to it through a command queue and hears back through Qt
signals (queued across threads by Qt). Every D-Bus call has a timeout, and
the thread is a daemon: quitting never waits for it. Notify doesn't wait at
all: its reply is handled whenever it comes (a busy notification server may
answer after seconds), and a portal request unanswered after
PORTAL_ANSWER_TIMEOUT is given up.
"""

from __future__ import annotations

import collections
import logging
import os
import queue
import secrets
import selectors
import threading
import time
from collections.abc import Callable

from jeepney import (
    DBusAddress,
    HeaderFields,
    MatchRule,
    MessageType,
    new_error,
    new_method_call,
    new_method_return,
)
from jeepney.bus_messages import message_bus

from . import dbus

log = logging.getLogger(__name__)

# Stable desktop identity for existing login entries, shortcuts and portal permissions.
APP_ID = "org.digitalarchon.DATeacher"
OBJECT_PATH = "/org/digitalarchon/DATeacher"
PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
NOTIFICATIONS = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                 "org.freedesktop.Notifications")
PORTAL_ANSWER_TIMEOUT = 120.0    # the desktop may ask the user to confirm the shortcut
BUS = "org.freedesktop.DBus"
KWIN = "org.kde.KWin"
MAX_AWAITING = 32                # replies still awaited; the oldest is dropped past this


class Listener:
    """What the service reports; the GUI's bridge implements these (thread-safe)."""

    def notification_action(self, nid: int, action: str) -> None: ...
    def notification_closed(self, nid: int, reason: int) -> None: ...
    def hotkey_pressed(self, name: str) -> None: ...
    def hotkey_status(self, text: str) -> None: ...


class Service(threading.Thread):
    def __init__(self, listener: Listener):
        super().__init__(name="dateacher-dbus", daemon=True)
        self.listener = listener
        self.commands: queue.Queue[Callable[[], None]] = queue.Queue()
        # Written to when a command comes or the thread should stop: it sleeps on the
        # bus and this, never waking up just to look (an all-day process stays idle).
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        self.inbox: collections.deque = collections.deque(maxlen=1000)
        self.conn = None
        self.stopping = threading.Event()
        self.ready = threading.Event()
        self.owners = {name: "" for name in (PORTAL, NOTIFICATIONS[0], KWIN)}
        self.owns_name = False
        self.fullscreen: bool | None = None       # last report from the KWin script
        self.fullscreen_reported = threading.Event()
        self.session_handle: str | None = None
        # Portal requests: path -> (what to do with the answer, when to give up).
        self.pending_requests: dict[str, tuple[Callable[[int, dict], None], float]] = {}
        # Calls sent without waiting: serial -> (on reply body, on error name).
        self.awaiting: dict[int, tuple[str, Callable, Callable]] = {}
        self.shortcut_wanted: str = ""
        self.connected = False           # reached the bus (worth starting again if it ends)

    # -- the thread ----------------------------------------------------------------------

    def run(self) -> None:
        try:
            self.conn = dbus.connect()
        except (OSError, ValueError, TimeoutError) as exc:
            log.info("no session bus: %s", exc)
            self.ready.set()
            return
        self.connected = True
        try:
            self._setup()
        except (OSError, TimeoutError, dbus.DBusError) as exc:
            log.info("D-Bus setup: %s", exc)
        self.ready.set()
        waiting = selectors.DefaultSelector()
        waiting.register(self.conn.sock, selectors.EVENT_READ)
        waiting.register(self._wake_r, selectors.EVENT_READ)
        try:
            while not self.stopping.is_set():
                self._expire_requests()
                try:
                    command = self.commands.get_nowait()
                except queue.Empty:
                    command = None
                if command is not None:
                    try:
                        command()
                    except Exception as exc:  # one command failing must not end the thread
                        log.info("D-Bus command failed: %s", exc)
                    continue
                while self.inbox:
                    self._safely(self.inbox.popleft())
                try:
                    # A message already read (or arriving whole) comes at once.
                    msg = self.conn.receive(timeout=0)
                except TimeoutError:
                    # Nothing yet: sleep until the bus or a command wakes us, or a
                    # desktop request is due to be given up on.
                    waiting.select(self._until_next_expiry())
                    self._drain_wake()
                    continue
                except OSError as exc:
                    log.info("D-Bus connection lost: %s", exc)
                    return
                self._safely(msg)
        finally:
            waiting.close()
        self.conn.close()

    def _until_next_expiry(self) -> float | None:
        if not self.pending_requests:
            return None
        give_up = min(then for _on, then in self.pending_requests.values())
        return max(0.0, give_up - time.monotonic())

    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"!")
        except (BlockingIOError, OSError):
            pass                          # already full of wake-ups: it will wake

    def _drain_wake(self) -> None:
        try:
            while os.read(self._wake_r, 4096):
                pass
        except (BlockingIOError, OSError):
            pass

    def stop(self) -> None:
        self.stopping.set()
        self._wake()

    def submit(self, command: Callable[[], None]) -> None:
        self.commands.put(command)
        self._wake()

    def _setup(self) -> None:
        conn = self.conn
        # Everything that isn't a reply, while a call waits for its own, lands here.
        conn.filter(MatchRule(), queue=self.inbox, bufsize=1000)
        reply = conn.send_and_get_reply(message_bus.RequestName(APP_ID, 4),  # DO_NOT_QUEUE
                                        timeout=dbus.CALL_TIMEOUT)
        self.owns_name = reply.body[0] in (1, 4)       # primary owner / already owner
        for name in self.owners:
            rule = MatchRule(type="signal", sender=BUS, interface=BUS, member="NameOwnerChanged")
            rule.add_arg_condition(0, name)
            dbus.add_match(conn, rule)
            reply = conn.send_and_get_reply(message_bus.GetNameOwner(name),
                                            timeout=dbus.CALL_TIMEOUT)
            if reply.header.message_type == MessageType.method_return:
                self.owners[name] = reply.body[0]
        for rule in (
            MatchRule(type="signal", interface="org.freedesktop.Notifications",
                      member="ActionInvoked"),
            MatchRule(type="signal", interface="org.freedesktop.Notifications",
                      member="NotificationClosed"),
            MatchRule(type="signal", interface="org.freedesktop.portal.Request",
                      member="Response"),
            MatchRule(type="signal", interface=SHORTCUTS),
        ):
            dbus.add_match(conn, rule)

    def _safely(self, msg) -> None:
        """One message's handler failing (a portal call it makes timing out, say)
        must not end the thread: notifications and the hotkey depend on it."""
        try:
            self._dispatch(msg)
        except Exception as exc:
            log.info("D-Bus message not handled: %s", exc)

    def _dispatch(self, msg) -> None:
        h = msg.header
        iface = h.fields.get(HeaderFields.interface)
        member = h.fields.get(HeaderFields.member)
        sender = h.fields.get(HeaderFields.sender)
        if h.message_type == MessageType.method_call:
            self._method_call(msg, iface, member)
            return
        if h.message_type in (MessageType.method_return, MessageType.error):
            serial = h.fields.get(HeaderFields.reply_serial)
            handlers = self.awaiting.get(serial)
            if handlers and (sender == self.owners.get(handlers[0])
                             or (sender == BUS and h.message_type == MessageType.error)):
                _, on_reply, on_error = self.awaiting.pop(serial)
                if h.message_type == MessageType.error:
                    on_error(str(h.fields.get(HeaderFields.error_name, "error")))
                else:
                    on_reply(msg.body)
            return
        if h.message_type != MessageType.signal:
            return
        if sender == BUS and iface == BUS and member == "NameOwnerChanged":
            name, _, owner = msg.body
            if name in self.owners:
                self.owners[name] = owner
            return
        expected = NOTIFICATIONS[0] if iface == NOTIFICATIONS[2] else PORTAL
        if not sender or sender != self.owners[expected]:
            return
        try:
            if iface == "org.freedesktop.Notifications" and member == "ActionInvoked":
                nid, action = msg.body
                self.listener.notification_action(int(nid), str(action))
            elif iface == "org.freedesktop.Notifications" and member == "NotificationClosed":
                nid, reason = msg.body
                self.listener.notification_closed(int(nid), int(reason))
            elif iface == "org.freedesktop.portal.Request" and member == "Response":
                pending = self.pending_requests.pop(h.fields.get(HeaderFields.path), None)
                if pending:
                    code, results = msg.body
                    pending[0](int(code), {k: v[1] for k, v in results.items()})
            elif iface == SHORTCUTS and member == "Activated":
                handle, shortcut_id = msg.body[0], msg.body[1]
                if handle == self.session_handle:
                    self.listener.hotkey_pressed(str(shortcut_id))
            elif iface == SHORTCUTS and member == "ShortcutsChanged":
                handle, listed = msg.body
                if handle == self.session_handle:
                    self._took(listed)
        except (ValueError, TypeError) as exc:
            log.debug("odd signal %s.%s: %s", iface, member, exc)

    def _method_call(self, msg, iface, member) -> None:
        if iface == APP_ID and member == "ReportFullscreen" and msg.body:
            if msg.header.fields.get(HeaderFields.sender) != self.owners[KWIN]:
                self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.AccessDenied"))
                return
            self.fullscreen = bool(msg.body[0])
            self.fullscreen_reported.set()
            self.conn.send(new_method_return(msg))
        elif member == "Ping":
            self.conn.send(new_method_return(msg))
        else:
            self.conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod"))

    # -- notifications ---------------------------------------------------------------

    def notify(self, summary: str, body: str, actions: list[tuple[str, str]],
               replaces: int = 0, done: Callable[[int], None] | None = None,
               failed: Callable[[str], None] | None = None) -> None:
        """`done(id)` when the desktop answers, however late; `failed(why)` if it can't
        be sent or the desktop refuses it."""
        def command() -> None:
            flat = [x for pair in actions for x in pair]
            hints = {"desktop-entry": ("s", APP_ID), "urgency": ("y", 1)}
            dest, path, iface = NOTIFICATIONS
            msg = new_method_call(DBusAddress(path, bus_name=dest, interface=iface), "Notify",
                                  "susssasa{sv}i", ("DAHungarianTutor", replaces, "dateacher",
                                                    summary, body, flat, hints, 0))
            try:
                self._send_async(msg, lambda reply: done and done(int(reply[0])),
                                 lambda why: failed and failed(why))
            except OSError as exc:
                if failed:
                    failed(str(exc))
        self.submit(command)

    def _send_async(self, msg, on_reply: Callable[[tuple], None],
                    on_error: Callable[[str], None]) -> None:
        """Send a call and carry on: _dispatch hands its reply over when it comes."""
        serial = next(self.conn.outgoing_serial)
        self.awaiting[serial] = (msg.header.fields[HeaderFields.destination], on_reply, on_error)
        while len(self.awaiting) > MAX_AWAITING:
            self.awaiting.pop(next(iter(self.awaiting)))
        self.conn.send(msg, serial=serial)

    def close_notification(self, nid: int) -> None:
        self.submit(lambda: dbus.call(self.conn, *NOTIFICATIONS, "CloseNotification", "u",
                                      (nid,)))

    # -- the hotkey through the portal ------------------------------------------------

    def bind_hotkey(self, trigger: str) -> None:
        """Ask the desktop for a global shortcut (it may show a dialog to confirm)."""
        self.shortcut_wanted = trigger
        self.submit(self._close_session)
        self.submit(self._portal_session)

    def unbind_hotkey(self) -> None:
        """Give the shortcut back: closing the portal session removes it."""
        self.submit(self._close_session)

    def _close_session(self) -> None:
        handle, self.session_handle = self.session_handle, None
        if handle:
            try:
                dbus.call(self.conn, PORTAL, handle, "org.freedesktop.portal.Session", "Close")
            except (dbus.DBusError, TimeoutError) as exc:
                log.info("closing the shortcut session: %s", exc)

    def _request_path(self, token: str) -> str:
        unique = self.conn.unique_name[1:].replace(".", "_")
        return f"/org/freedesktop/portal/desktop/request/{unique}/{token}"

    def _ask_portal(self, member: str, signature: str, body: tuple, token: str,
                    then: Callable[[int, dict], None]) -> None:
        path = self._request_path(token)
        self.pending_requests[path] = (then, time.monotonic() + PORTAL_ANSWER_TIMEOUT)
        try:
            dbus.call(self.conn, PORTAL, PORTAL_PATH, SHORTCUTS, member, signature, body,
                      timeout=dbus.CALL_TIMEOUT * 5)
        except (TimeoutError, dbus.DBusError) as exc:
            self.pending_requests.pop(path, None)
            self.listener.hotkey_status(f"the desktop didn't answer: {exc}")

    def _expire_requests(self) -> None:
        """A portal that never answers (or whose dialog is left open for ever) mustn't
        leave "asking the desktop…" showing for good."""
        now = time.monotonic()
        for path, (_then, give_up) in list(self.pending_requests.items()):
            if now >= give_up:
                del self.pending_requests[path]
                self.listener.hotkey_status("the desktop didn't answer")

    def _portal_session(self) -> None:
        if not dbus.has_owner(self.conn, PORTAL):
            self.listener.hotkey_status("no desktop portal")
            return
        # KDE wants to know which app asks: an id with an installed .desktop file.
        try:
            dbus.call(self.conn, PORTAL, PORTAL_PATH, "org.freedesktop.host.portal.Registry",
                      "Register", "sa{sv}", (APP_ID, {}))
        except dbus.DBusError as exc:
            log.info("portal registry: %s", exc)
        token = f"dateacher{os.getpid()}_{secrets.token_hex(4)}"

        def created(code: int, results: dict) -> None:
            if code != 0:
                self.listener.hotkey_status("the desktop refused the shortcut session")
                return
            self.session_handle = results.get("session_handle")
            self._bind()

        options = {"handle_token": ("s", token), "session_handle_token": ("s", token)}
        self._ask_portal("CreateSession", "a{sv}", (options,), token, created)

    def _bind(self) -> None:
        token = f"dateacher_bind_{secrets.token_hex(4)}"
        shortcut = [("lesson-now", {
            "description": ("s", "DAHungarianTutor: show a lesson now"),
            "preferred_trigger": ("s", portal_trigger(self.shortcut_wanted)),
        })]

        def bound(code: int, results: dict) -> None:
            if code != 0:
                self.listener.hotkey_status("not confirmed in the desktop's dialog")
                return
            self._took(results.get("shortcuts") or [])

        self._ask_portal("BindShortcuts", "oa(sa{sv})sa{sv}",
                         (self.session_handle, shortcut, "", {"handle_token": ("s", token)}),
                         token, bound)

    def _took(self, listed) -> None:
        for name, props in listed:
            if name == "lesson-now":
                said = props.get("trigger_description")
                trigger = said[1] if isinstance(said, tuple) else said
                self.listener.hotkey_status(f"bound: {trigger}" if trigger
                                            else "not assigned by the desktop")


def portal_trigger(text: str) -> str:
    """"Meta+H" -> "LOGO+h" (the shortcuts spec's names)."""
    names = {"meta": "LOGO", "super": "LOGO", "win": "LOGO", "ctrl": "CTRL",
             "control": "CTRL", "alt": "ALT", "shift": "SHIFT"}
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return ""
    mods = [names.get(p.lower(), p.upper()) for p in parts[:-1]]
    key = parts[-1].lower() if len(parts[-1]) == 1 else parts[-1]
    return "+".join(mods + [key])
