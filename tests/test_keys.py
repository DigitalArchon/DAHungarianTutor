# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""The keyring, through a stand-in backend: never the real one."""
import threading
import time

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from dateacher.ai import keys


class Fake(KeyringBackend):
    priority = 99

    def __init__(self):
        super().__init__()
        self.store = {}
        self.calls = []
        self.hang: threading.Event | None = None      # the next call waits on it

    def _enter(self, what):
        self.calls.append(what)
        hang, self.hang = self.hang, None
        if hang is not None:
            hang.wait(10)

    def get_password(self, service, username):
        self._enter("get")
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self._enter("set")
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self._enter("delete")
        if (service, username) not in self.store:
            raise PasswordDeleteError("No such password!")      # GNOME's words
        del self.store[(service, username)]


@pytest.fixture
def fake(monkeypatch):
    backend = Fake()
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    keys.forget()
    yield backend
    keys.forget()


def asker_idle(timeout=5.0):
    """Wait until the keyring's thread has finished what it was doing."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with keys._lock:
            if keys._current is None and keys._calls.empty():
                return True
        time.sleep(0.01)
    return False


def test_a_key_is_read_once_and_kept(fake):
    fake.store[("DATeacher", "provider:anthropic")] = "sk-a"
    assert [keys.get("anthropic") for _ in range(5)] == ["sk-a"] * 5
    assert keys.lookup("nanogpt") == (None, keys.NONE)
    assert keys.lookup("nanogpt") == (None, keys.NONE)
    assert fake.calls == ["get", "get"]
    keys.set("nanogpt", "sk-n")                      # Settings keeps what it knows true
    assert keys.get("nanogpt") == "sk-n" and keys.peek("nanogpt") is True


def test_a_locked_keyring_is_never_asked_to_unlock_from_the_background(fake, monkeypatch):
    fake.store[("DATeacher", "provider:anthropic")] = "sk-a"
    looked = []
    unlocked = []
    state = {"now": keys._LOCKED}
    monkeypatch.setattr(keys, "_state", lambda backend: looked.append(1) or state["now"])

    def unlock(backend, deadline):
        unlocked.append(deadline)
        state["now"] = keys._OPEN
    monkeypatch.setattr(keys, "_unlock", unlock)

    for _ in range(5):                               # five factory steps
        assert keys.lookup("anthropic") == (None, keys.LOCKED)
    assert fake.calls == [] and unlocked == []       # no prompt raised, nothing read
    assert len(looked) == 1                          # and looked at again only later
    assert keys.get("anthropic", unlock=True) == "sk-a"     # the user asked: it may
    assert len(unlocked) == 1 and fake.calls == ["get"]


def test_removing_a_key_that_isnt_stored_is_no_error(fake):
    keys.set("nanogpt", "")
    assert fake.store == {}
    fake.store[("DATeacher", "provider:nanogpt")] = "sk-n"
    keys.set("nanogpt", "")
    assert fake.store == {} and keys.get("nanogpt") is None


def test_a_write_given_up_on_never_lands_later(fake):
    fake.store[("DATeacher", "provider:openrouter")] = "sk-old"
    release = threading.Event()
    fake.hang = release                              # the "before" read waits
    with pytest.raises(keys.NotAnswering):
        keys.set("openrouter", "sk-late", limit=0.2)
    release.set()
    assert asker_idle()
    assert fake.store[("DATeacher", "provider:openrouter")] == "sk-old"
    assert "set" not in fake.calls


def test_a_write_that_went_through_after_the_user_was_told_it_failed_is_undone(fake,
                                                                             monkeypatch):
    release = threading.Event()
    real_set = fake.set_password

    def slow_set(service, username, password):
        if password == "sk-late":
            release.wait(10)
        real_set(service, username, password)
    monkeypatch.setattr(fake, "set_password", slow_set)
    with pytest.raises(keys.NotAnswering):
        keys.set("openrouter", "sk-late", limit=0.2)
    release.set()
    assert asker_idle()
    assert ("DATeacher", "provider:openrouter") not in fake.store
    assert keys.lookup("openrouter") == (None, keys.NONE)


def test_peek_never_waits_and_fills_in_from_the_background(fake):
    fake.store[("DATeacher", "provider:nanogpt")] = "sk-n"
    assert keys.peek("nanogpt") is None              # not asked yet: asks, in the background
    end = time.monotonic() + 5
    while keys.peek("nanogpt") is None and time.monotonic() < end:
        time.sleep(0.01)
    assert keys.peek("nanogpt") is True and keys.peek("anthropic") is None


def test_the_keyring_is_chosen_and_asked_only_off_the_callers_thread(fake, monkeypatch):
    import keyring.core
    asked_from = []

    def get_keyring():
        asked_from.append(threading.current_thread().name)
        return fake
    monkeypatch.setattr(keyring, "get_keyring", get_keyring)
    monkeypatch.setattr(keyring.core, "_keyring_backend", None)     # not chosen yet
    caller = threading.current_thread().name
    assert keys.peek("nanogpt") is None               # never waits on the session bus
    keys.set("nanogpt", "sk-n")                       # Settings' Save
    assert asker_idle()
    assert asked_from and caller not in asked_from


def test_the_environment_comes_first(fake, monkeypatch):
    monkeypatch.setenv("DATEACHER_NANOGPT_API_KEY", " sk-env ")
    assert keys.lookup("nanogpt") == ("sk-env", keys.STORED)
    assert keys.peek("nanogpt") is True and fake.calls == []
