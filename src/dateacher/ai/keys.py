# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""API keys: in the system keyring (Secret Service / KWallet), never in config.toml.

Each provider's key is the keyring entry service "DATeacher", account
"provider:<name>". An environment variable DATEACHER_<NAME>_API_KEY overrides
it (development, tests).

The keyring is asked on a thread of its own, one call at a time, and a call it
hasn't answered within KEYRING_LIMIT seconds is given up on: the caller goes on
as if there were no key. While such a call is still waiting, the calls after it
fail at once instead of queueing behind it, and a call given up on before it
began is never made late.

A locked keyring asks for its password, and its prompt belongs to the desktop:
each call that reaches a locked keyring raises another one (KDE Wallet showed
14 in a row in a sibling app). So whether it is locked is looked at first (the
collection's Locked property, which raises no prompt), and only something the
user did (saving a key, testing one, asking the AI in a lesson or a
conversation) may unlock it: the factory and speech in the background never do.
A key once read is kept for the session, so it is read once, not at every step.
(After DA Toolkit's creds.py, Nov 2026.)
"""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
import weakref

log = logging.getLogger(__name__)

SERVICE = "DATeacher"
KEYRING_LIMIT = 3.0
LOCK_LOOK = 30.0       # a keyring the background found locked is looked at again after this
PROMPT_WAIT = 60.0     # an unlock prompt left unanswered: no second one raised for this long

# What lookup() found.
STORED, NONE, LOCKED, NO_ANSWER = "stored", "none", "locked", "no answer"


class KeyringUnavailable(Exception):
    """The keyring couldn't be asked, or refused: nothing was read, stored or removed."""


class NotAnswering(KeyringUnavailable):
    def __init__(self) -> None:
        super().__init__(f"the keyring didn't answer within {KEYRING_LIMIT:g} seconds (it may "
                         "be locked, waiting for its password): unlock it, then try again")


class Locked(KeyringUnavailable):
    def __init__(self, text: str = "the keyring is locked: unlock it, then try again") -> None:
        super().__init__(text)


def env_name(provider: str) -> str:
    return "DATEACHER_" + re.sub(r"[^A-Z0-9]", "_", provider.upper()) + "_API_KEY"


def _env(provider: str) -> str | None:
    return os.environ.get(env_name(provider), "").strip() or None


# -- one call at a time, on the keyring's own thread ----------------------------------

class _Call:
    def __init__(self, fn, args, limit: float):
        self.fn, self.args = fn, args
        self.deadline = time.monotonic() + limit     # when its caller stops waiting
        self.done = threading.Event()
        self.value = self.error = None
        self.given_up = False


_calls: queue.Queue = queue.Queue()
_lock = threading.Lock()
_asker: threading.Thread | None = None
_current: _Call | None = None


def _ask_the_keyring() -> None:
    global _current
    while True:
        call = _calls.get()
        with _lock:
            if call.given_up:
                continue                # its caller has gone on without it: not made late
            _current = call
        try:
            call.value = call.fn(*call.args)
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            call.error = exc
        with _lock:
            _current = None
            call.done.set()             # with the lock: see _call and _kept


def _call(fn, *args, limit: float = KEYRING_LIMIT):
    global _asker
    call = _Call(fn, args, limit)
    with _lock:
        if _current is not None and _current.given_up:
            raise NotAnswering()        # don't queue (and maybe prompt) behind it
        if _asker is None or not _asker.is_alive():
            _asker = threading.Thread(target=_ask_the_keyring, name="dateacher-keyring",
                                      daemon=True)
            _asker.start()
        _calls.put(call)
    if not call.done.wait(limit):
        with _lock:
            # Under the lock the keyring's thread marks a call done (or a change kept,
            # _kept): so it is either done, or given up on and the change undone.
            if not call.done.is_set():
                call.given_up = True
                raise NotAnswering()
    if call.error is not None:
        raise call.error
    return call.value


def _deadline() -> float:
    """On the keyring's thread: when the caller of the call running now stops waiting."""
    with _lock:
        return _current.deadline if _current is not None else time.monotonic()


def _given_up() -> bool:
    """On the keyring's thread: whether the caller of the call running now has gone on."""
    with _lock:
        return _current is not None and _current.given_up


def _kept() -> bool:
    """On the keyring's thread, after a change: True, and the call marked done, if its
    caller is still waiting (it will be told the change was made); False if it has gone
    on (it was told the change failed, so it must be undone)."""
    with _lock:
        if _current is None or _current.given_up:
            return False
        _current.done.set()
        return True


# -- locked or not, found without unlocking ------------------------------------------

_OPEN, _LOCKED, _ABSENT, _UNKNOWN = "open", "locked", "absent", "unknown"
DEFAULT_COLLECTION = "/org/freedesktop/secrets/aliases/default"
# keyring's backends that keep secrets in a Secret Service collection (KDE's ksecretd
# serves KWallet's as one)
_SECRET_SERVICE = ("keyring.backends.SecretService", "keyring.backends.libsecret",
                   "keyring.backends.kwallet")
_seen = {"locked_at": float("-inf"), "prompt_until": float("-inf")}


def _collection_of(backend) -> str | None:
    for one in getattr(backend, "backends", None) or [backend]:
        if type(one).__module__ in _SECRET_SERVICE:
            return getattr(one, "preferred_collection", None) or DEFAULT_COLLECTION
    return None


def _state(backend) -> str:
    """Whether the backend's Secret Service collection is open or locked, read from its
    Locked property (no prompt). _UNKNOWN for a backend that keeps nothing there, or one
    that can't be asked: its own call then says why."""
    path = _collection_of(backend)
    if path is None:
        return _UNKNOWN
    try:
        import secretstorage
        from secretstorage.exceptions import ItemNotFoundException
    except ImportError:
        return _UNKNOWN
    try:
        bus = secretstorage.dbus_init()
    except Exception:  # noqa: BLE001 - no session bus: the backend's call says so
        return _UNKNOWN
    try:
        return _LOCKED if secretstorage.Collection(bus, path).is_locked() else _OPEN
    except ItemNotFoundException:
        return _ABSENT
    except Exception:  # noqa: BLE001
        return _UNKNOWN
    finally:
        bus.close()


_prompt_bus: list = []      # the connection an unanswered unlock prompt belongs to


def _unlock(backend, deadline: float) -> None:
    """Ask a locked collection for its password, waiting until `deadline` at most. Its
    prompt is left up after that, its connection kept open (a keyring may take the
    prompt down with the connection), so no second one is raised for PROMPT_WAIT."""
    if time.monotonic() < _seen["prompt_until"]:
        raise Locked("the keyring asks for its password: unlock it, then try again")
    _let_go_of_prompt()
    import secretstorage
    bus = secretstorage.dbus_init()
    keep = False
    try:
        collection = secretstorage.Collection(bus, _collection_of(backend))
        try:
            dismissed = collection.unlock(timeout=max(0.1, deadline - time.monotonic()))
        except TimeoutError:
            _seen["prompt_until"] = time.monotonic() + PROMPT_WAIT
            keep = True
            raise Locked("the keyring asks for its password: unlock it, then try again"
                         ) from None
        if dismissed or collection.is_locked():
            raise Locked("the keyring stayed locked, so nothing was read or stored")
    finally:
        if keep:
            _prompt_bus.append(bus)
        else:
            bus.close()


def _let_go_of_prompt() -> None:
    """The prompt left up has been answered, or given up on: its connection closes."""
    while _prompt_bus:
        try:
            _prompt_bus.pop().close()
        except Exception:  # noqa: BLE001 - it may have gone already
            pass


def _ready(backend, unlock: bool) -> str:
    """On the keyring's thread, before a call: raises Locked when the keyring is locked
    and this call may not unlock it; unlocks it when it may."""
    state = _state(backend)
    if state == _LOCKED:
        if not unlock:
            _seen["locked_at"] = time.monotonic()
            raise Locked()
        _unlock(backend, _deadline() - 0.3)
    elif state == _OPEN:
        _let_go_of_prompt()
    return state


def _account(provider: str) -> str:
    return f"provider:{provider}"


def _get(provider: str, unlock: bool) -> tuple[object, str | None]:
    """On the keyring's thread: (the backend, the key). The backend is chosen here:
    choosing one asks the session bus, and nothing waits on that without a limit."""
    import keyring
    from keyring.errors import NoKeyringError
    backend = keyring.get_keyring()
    try:
        if _ready(backend, unlock) == _ABSENT:
            return backend, None        # no collection yet: nothing is kept anywhere
        return backend, backend.get_password(SERVICE, _account(provider))
    except NoKeyringError:
        return backend, None            # no keyring at all: only the environment has keys


def _chosen() -> object | None:
    """The keyring backend, if one has been chosen already (never chooses one)."""
    import keyring
    import keyring.core
    return keyring.get_keyring() if keyring.core._keyring_backend is not None else None


def _set(backend, provider: str, key: str) -> None:
    _ready(backend, True)
    before = backend.get_password(SERVICE, _account(provider))
    if _given_up():
        return                          # the user was told it failed: not stored late
    backend.set_password(SERVICE, _account(provider), key)
    if not _kept():
        _put_back(backend, provider, before)


def _delete(backend, provider: str) -> None:
    if _ready(backend, True) == _ABSENT:
        return                          # nowhere anything is kept yet
    before = backend.get_password(SERVICE, _account(provider))
    if before is None or _given_up():
        return                          # none stored, which is what was wanted
    _remove(backend, provider)
    if not _kept():
        _put_back(backend, provider, before)


def _change(provider: str, key: str):
    """On the keyring's thread: store or remove; returns the backend. The backend is
    chosen here, not on the caller's (GUI) thread: choosing one asks the session bus."""
    import keyring
    backend = keyring.get_keyring()
    with _lock:
        if _current is not None:
            _current.value = backend        # the caller may be answered before this returns
    if key:
        _set(backend, provider, key)
    else:
        _delete(backend, provider)
    return backend


def _remove(backend, provider: str) -> None:
    from keyring.errors import PasswordDeleteError
    try:
        backend.delete_password(SERVICE, _account(provider))
    except PasswordDeleteError:
        # "No such password!" (Secret Service) or "not found": there was none, which is
        # what was wanted. KWallet says the same when its prompt was cancelled, so look.
        if backend.get_password(SERVICE, _account(provider)) is not None:
            raise


def _put_back(backend, provider: str, before: str | None) -> None:
    """A change that went through after its caller had given up on it (and told the user
    it failed): undone, so the keyring holds what the user was told it does."""
    if before is None:
        _remove(backend, provider)
    else:
        backend.set_password(SERVICE, _account(provider), before)


# -- keys read, kept for the session ------------------------------------------------

# Per backend, so a test's stand-in keyring never sees another's keys.
_cache: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _cached(backend) -> dict:
    try:
        return _cache.setdefault(backend, {})
    except TypeError:                   # a backend that can't be weakly referenced
        return {}


def _remember(backend, provider: str, key: str | None) -> None:
    with _lock:
        _cached(backend)[provider] = key


def lookup(provider: str, unlock: bool = False,
           limit: float = KEYRING_LIMIT) -> tuple[str | None, str]:
    """(the key or None, what was found: STORED, NONE, LOCKED or NO_ANSWER). Blocks for
    up to KEYRING_LIMIT: never on the GUI thread. `unlock`: only for something the user
    did; the keyring may then ask for its password."""
    key = _env(provider)
    if key:
        return key, STORED
    from keyring.errors import KeyringLocked
    backend = _chosen()
    with _lock:
        known = _cached(backend)
        if provider in known:
            return known[provider], STORED if known[provider] else NONE
    if not unlock and time.monotonic() - _seen["locked_at"] < LOCK_LOOK:
        return None, LOCKED
    try:
        backend, key = _call(_get, provider, unlock, limit=limit)
        key = key or None
    except NotAnswering:
        return None, NO_ANSWER
    except (Locked, KeyringLocked):
        return None, LOCKED
    except Exception as exc:  # noqa: BLE001 - keyring backends raise many kinds
        log.info("keyring: %s", exc)
        return None, NO_ANSWER
    with _lock:
        _seen["locked_at"] = float("-inf")       # it answered: open now
    _remember(backend, provider, key)
    return key, STORED if key else NONE


def get(provider: str, unlock: bool = False) -> str | None:
    return lookup(provider, unlock)[0]


def state(provider: str) -> str:
    """What the keyring holds for `provider`, without unlocking it: for showing."""
    return lookup(provider)[1]


def stored(provider: str) -> bool | None:
    """Whether there is a key (environment or keyring); None if the keyring is locked or
    didn't answer in time. For showing, so it never unlocks the keyring."""
    return {STORED: True, NONE: False}.get(state(provider))


_refreshing: set[str] = set()


def peek(provider: str) -> bool | None:
    """Whether there is a key, from what is known already: never waits, so it may be
    asked on the GUI thread. None until the keyring has been asked (which this starts,
    in the background, without unlocking it)."""
    if _env(provider):
        return True
    # Choosing the backend asks the session bus, without a limit: not here. Until one
    # has been chosen (in the background), nothing is known.
    backend = _chosen()
    with _lock:
        known = _cached(backend)
        if provider in known:
            return bool(known[provider])
        if provider in _refreshing:
            return None
        _refreshing.add(provider)

    def refresh() -> None:
        try:
            lookup(provider)
        finally:
            with _lock:
                _refreshing.discard(provider)

    threading.Thread(target=refresh, name="dateacher-keypeek", daemon=True).start()
    return None


def set(provider: str, key: str, limit: float = KEYRING_LIMIT) -> None:  # noqa: A001
    """Store `key` for `provider`, or remove the stored one (key ""). Something the user
    did, so a locked keyring asks for its password. Raises KeyringUnavailable."""
    try:
        backend = _call(_change, provider, key, limit=limit)
    except KeyringUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - keyring backends raise many kinds
        raise KeyringUnavailable(str(exc) or type(exc).__name__) from exc
    _remember(backend, provider, key or None)
    with _lock:
        _seen["locked_at"] = float("-inf")       # it answered: the background may ask again


def forget() -> None:
    """Forget every key read and what was found of the keyring (tests)."""
    with _lock:
        _cache.clear()
        _seen["locked_at"] = _seen["prompt_until"] = float("-inf")
