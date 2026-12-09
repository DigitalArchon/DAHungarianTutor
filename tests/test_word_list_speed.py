# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""A word list of thousands (every add-on imported) opens, sorts and filters at once."""
import pytest
from PySide6.QtCore import QEvent, Qt

from dateacher import db
from dateacher.gui import theme, word_list
from dateacher.gui.media import PictureFetcher

WORDS = 6000
LONG = ("a word with a meaning so long that it can only be shown whole on two or three "
        "lines of the English column, never cut off")


@pytest.fixture
def big(conn):
    now = db.iso(db.now())
    hus = ["alma", "ágy", "ablak", "(el-)képzel", "... hónapos", "zseb", "Ablak"]
    rows = [(f"k{n}", hus[n] if n < len(hus) else f"szó{n:05}",
             LONG if n == WORDS - 10 else f"word {n}", n, now, now) for n in range(WORDS)]
    conn.executemany("INSERT INTO vocab(key, hu, en, intro_order, created_at, updated_at) "
                     "VALUES(?, ?, ?, ?, ?, ?)", rows)
    return conn


@pytest.fixture
def window(big, qapp, qtbot, monkeypatch):
    qapp.setStyleSheet(theme.stylesheet())
    asked = []
    plain = word_list.WordModel.data
    monkeypatch.setattr(word_list.WordModel, "data",
                        lambda self, *a: asked.append(1) or plain(self, *a))
    wl = word_list.WordListWindow(big, PictureFetcher(big))
    wl.asked = asked
    yield wl
    # Gone before the counting `data` is: nothing of it may run after this test.
    wl.close()
    wl.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.setStyleSheet("")


def cells_asked(wl, qapp, action) -> int:
    """How often the table asked the word list for a cell while doing `action`."""
    wl.asked.clear()
    action()
    for _ in range(3):
        qapp.processEvents()
    return len(wl.asked)


def column(wl, col, rows=7):
    return [wl.proxy.index(r, col).data() for r in range(rows)]


def test_opening_sorting_and_filtering_look_only_at_the_rows_on_screen(window, qapp, qtbot):
    wl = window
    # Fitting every row to its text asked some 290 times per word (13 s for 7,700 words).
    opened = cells_asked(wl, qapp, lambda: (wl.refresh(), wl.resize(1100, 680), wl.show()))
    qtbot.waitExposed(wl)
    assert wl.proxy.rowCount() == WORDS
    assert opened < WORDS
    for col in range(len(word_list.COLUMNS)):
        assert cells_asked(wl, qapp, lambda c=col: wl.table.sortByColumn(
            c, Qt.SortOrder.DescendingOrder)) < WORDS
    assert cells_asked(wl, qapp, lambda: wl.search.setText("szó0")) < WORDS
    assert cells_asked(wl, qapp, lambda: wl.search.setText("")) < WORDS
    assert cells_asked(wl, qapp, lambda: wl.resize(900, 600)) < WORDS
    wl.table.selectRow(3)
    assert cells_asked(wl, qapp, lambda: wl.mark.click()) < WORDS


def test_a_long_meaning_far_down_the_list_wraps_once_scrolled_to(window, qapp, qtbot):
    wl = window
    wl.refresh()
    wl.resize(1100, 680)
    wl.show()
    qtbot.waitExposed(wl)
    row = next(r for r in range(wl.proxy.rowCount()) if wl.proxy.index(r, 2).data() == LONG)
    wl.table.scrollTo(wl.proxy.index(row, 2))
    qtbot.waitUntil(lambda: wl.table.rowHeight(row) > wl.table.rowHeight(row - 1))
    needed = wl.table.fontMetrics().boundingRect(
        0, 0, wl.table.columnWidth(2) - 8, 10_000, int(Qt.TextFlag.TextWordWrap), LONG).height()
    assert wl.table.rowHeight(row) >= needed


def test_words_sort_by_their_letters_and_the_chosen_word_stays_chosen(window, qapp, qtbot):
    wl = window
    wl.refresh()
    wl.show()
    qtbot.waitExposed(wl)
    wl.table.selectRow(1)                                         # ágy
    wl.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    assert column(wl, 1) == ["ablak", "Ablak", "ágy", "alma", "(el-)képzel", "... hónapos",
                             "szó00007"]
    chosen = wl.table.selectionModel().selectedRows()
    assert [i.siblingAtColumn(1).data() for i in chosen] == ["ágy"]
    assert wl.table.currentIndex().row() == 2
    wl.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    assert column(wl, 1, 1) == ["zseb"]
    wl.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)       # back to the list's order
    assert column(wl, 1, 3) == ["alma", "ágy", "ablak"]


def test_status_sorts_by_when_a_word_is_due(conn, qapp):
    soon, later = db.iso(db.now().replace(year=2100, month=1, day=2)), db.iso(
        db.now().replace(year=2100, month=1, day=10))
    rows = [{"hu": hu, "en": "", "kind": "word", "known": 0, "deck": db.OUR_DECK,
             "due": due} for hu, due in (("b", later), ("a", soon), ("c", None))]
    for r in rows:
        word_list._set_status(r, db.iso(db.now()))
    rows.sort(key=lambda r: r["sort"][4])
    assert [r["hu"] for r in rows] == ["a", "b", "c"]          # Learning, then Not started


def test_a_heading_shows_which_way_the_list_is_sorted(window, qapp, qtbot):
    wl = window
    wl.refresh()
    wl.resize(1100, 680)
    wl.show()
    qtbot.waitExposed(wl)
    header = wl.table.horizontalHeader()
    left, width = header.sectionViewportPosition(1), header.sectionSize(1)

    def heading():
        qapp.processEvents()
        return header.grab().copy(left, 0, width, header.height()).toImage()

    wl.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
    unsorted = heading()
    wl.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    up = heading()
    wl.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    down = heading()
    assert up != unsorted and down != unsorted and up != down


def test_closed_the_window_lets_go_of_the_words_and_keeps_what_was_chosen(window, qapp, qtbot):
    wl = window
    wl.refresh()
    wl.show()
    qtbot.waitExposed(wl)
    wl.search.setText("szó0")
    wl.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    wl.close()
    assert wl.model.rows == []                 # tens of MB, all day in the tray
    wl.refresh()                               # what opening it again does
    wl.show()
    assert len(wl.model.rows) == WORDS
    assert wl.search.text() == "szó0" and column(wl, 1, 1) == ["szó05999"]
