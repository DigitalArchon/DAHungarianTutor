# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Icons the app draws itself, never emoji: Fedora's Noto Color Emoji is COLRv1 only,
which the Qt in the PySide6 wheel can't draw, and there the speaker and microphone
buttons were empty and a lesson's result had no mark."""
from __future__ import annotations

import ast
import html
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton

from dateacher import config, lessons, paths
from dateacher.grader import Grade
from dateacher.gui import icons, theme

SRC = Path(__file__).resolve().parents[1] / "src" / "dateacher"

# Emoji: the pictographs, the symbols and dingbats that have an emoji form, and the
# selector that asks for one. ✓ (U+2713) and ✗ (U+2717) are plain marks every common
# font has (DejaVu, Noto Sans Symbols 2), so they may stay as text.
EMOJI = re.compile("[\u231a\u231b\u2328\u23cf\u23e9-\u23f3\u23f8-\u23fa"
                   "\u25aa\u25ab\u25b6\u25c0\u25fb-\u25fe"
                   "\u2600-\u2712\u2714-\u2716\u2718-\u27bf\u2b00-\u2bff"
                   "\ufe0f\U0001f000-\U0001faff]")
# Where emoji are right: the review sheets, files read in an editor or a browser (never
# drawn by Qt), and the text of a desktop notification, which the desktop draws.
SHEETS = {"grammar/review.py", "grammar/bakeoff.py"}
NOTIFICATIONS = {("gui/app.py", "_notify")}


def emoji_strings(path: Path, name: str) -> list[str]:
    """Each string in the module `path` (docstrings and f-strings too) that holds an
    emoji, outside the notification texts; `name` is its path in the package."""
    found = []

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and EMOJI.search(node.value) and (name, function) not in NOTIFICATIONS):
            found.append(f"{name}:{node.lineno}: {node.value!r}")
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(ast.parse(path.read_text(encoding="utf-8")), "")
    return found


def test_nothing_the_app_draws_itself_holds_an_emoji():
    found = []
    for path in sorted(SRC.rglob("*.py")):
        name = path.relative_to(SRC).as_posix()
        if name not in SHEETS:
            found += emoji_strings(path, name)
    assert found == [], "draw an icon instead (gui/icons.py):\n" + "\n".join(found)
    # The scan does see them: in a sheet, and in a notification when not let off.
    assert emoji_strings(SRC / "grammar" / "review.py", "grammar/review.py")
    assert emoji_strings(SRC / "gui" / "app.py", "a notification checked like the rest")
    assert not EMOJI.search("✓ ✗ › → … ·")


@pytest.fixture
def back_to_dark(qapp):
    """The theme is the application's: whatever a test chose, the next one starts dark."""
    yield
    theme.apply(qapp, "dark")


def _colours(image) -> set[str]:
    """The colours of an image's fully opaque pixels."""
    return {image.pixelColor(x, y).name() for x in range(image.width())
            for y in range(image.height()) if image.pixelColor(x, y).alpha() == 255}


@pytest.mark.parametrize("name", sorted(theme.THEMES))
def test_every_icon_is_drawn_in_the_theme_s_colours_and_sharp_when_scaled(qapp, monkeypatch,
                                                                          name):
    monkeypatch.setattr(theme, "_current", name)
    for shape in icons.SHAPES:
        drawn = icons.icon(shape)
        # Drawn for a 2x screen at its size there (36 px), not a small one blown up.
        image = drawn.pixmap(QSize(18, 18), 2.0).toImage()
        assert image.size() == QSize(36, 36), shape
        assert theme.colour(icons.COLOURS.get(shape, "text")) in _colours(image), shape
        off = drawn.pixmap(QSize(18, 18), 1.0, QIcon.Mode.Disabled).toImage()
        assert theme.colour("text_disabled") in _colours(off), shape
        # Inline, Qt takes the 2x or 3x copy on a scaled screen.
        src = re.search(r'src="([^"]+)"', icons.img(shape)).group(1)
        path = Path(QUrl(html.unescape(src)).toLocalFile())
        assert path.is_relative_to(paths.data_dir() / "marks")    # not loose in /tmp
        for suffix, size in (("", 16), ("@2x", 32), ("@3x", 48)):
            copy = path.with_name(path.stem + suffix + ".svg")
            renderer = QSvgRenderer(str(copy))
            assert renderer.isValid() and renderer.defaultSize() == QSize(size, size), copy


def test_an_inline_icon_is_drawn_in_a_label(qapp, qtbot):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText(icons.rich("Correct", "correct"))
    qtbot.addWidget(label)
    label.resize(label.sizeHint())
    assert theme.colour("success") in _colours(label.grab().toImage())
    assert icons.rich("a < b\nc") == "a &lt; b<br>c"          # text is text, lines kept


def test_a_mark_drawn_differently_by_a_new_version_replaces_the_old_file(qapp, monkeypatch):
    monkeypatch.setattr(theme, "_checked", set())
    icons.icon("speaker")
    path = next((paths.data_dir() / "marks").glob("icon-speaker-*"))
    path.write_text("<svg/>", encoding="utf-8")         # what an older version drew
    monkeypatch.setattr(theme, "_checked", set())       # the next start
    icons.icon("speaker")
    assert "<path" in path.read_text(encoding="utf-8")


def _lesson() -> lessons.Lesson:
    return lessons.Lesson(item_id=1, vocab_id=1, mode="hu_en", prompt="kutya",
                          instruction="Type the English", tag="HU → EN · noun",
                          accepted=["dog"], english_answer=True, hu="kutya", en="dog",
                          explanation="kutya = dog")


def test_a_theme_change_redraws_the_icons_on_buttons_and_in_text(qapp, qtbot, back_to_dark):
    from dateacher.gui.lesson_window import LessonWindow
    theme.apply(qapp, "dark")
    w = LessonWindow()
    qtbot.addWidget(w)
    w.show_lesson(_lesson(), None, has_audio=True)
    w.show_result(lessons.Answered(Grade("correct", "dog"), 3, datetime.now(UTC)), "hu_en")
    assert f"icon-correct-{theme.colour('success')[1:]}" in w.result.text()
    assert theme.colour("text") in _colours(w.play_button.icon().pixmap(18, 18).toImage())
    theme.apply(qapp, "high_contrast")
    assert f"icon-correct-{theme.colour('success')[1:]}" in w.result.text()
    assert theme.colour("text") in _colours(w.play_button.icon().pixmap(18, 18).toImage())
    assert theme.DARK["text"] not in _colours(w.play_button.icon().pixmap(18, 18).toImage())
    # A mark the words after it don't explain is said to a screen reader in words.
    w.show_lesson(_lesson(), None, has_audio=True)
    w.show_result(lessons.Answered(Grade("wrong", "dog"), 1, datetime.now(UTC)), "hu_en")
    assert "icon-wrong-" in w.result.text() and w.result.accessibleName() == "Wrong: dog"
    w.show_checking()
    assert w.result.accessibleName() == ""              # its own words again


def test_icon_buttons_say_what_they_do_and_keep_their_keys(qapp, qtbot, conn):
    from dateacher.gui.conversation_window import ConversationWindow
    from dateacher.gui.course_window import CourseWindow
    from dateacher.gui.lesson_window import LessonWindow
    from dateacher.gui.media import PictureFetcher
    from dateacher.gui.word_list import WordListWindow
    cfg = config.Config()
    lesson, course = LessonWindow(), CourseWindow(conn)
    talk = ConversationWindow(conn, lambda: cfg, lambda: None)
    words = WordListWindow(conn, PictureFetcher(conn))
    alone = []
    for w in (lesson, course, talk, words):
        qtbot.addWidget(w)
        for b in w.findChildren(QPushButton):
            if icons.shown(b) and not b.text():
                alone.append(icons.shown(b))
                # An icon alone still says what it does: a tooltip, and a name a screen
                # reader reads.
                assert b.toolTip() and b.accessibleName(), (type(w).__name__, icons.shown(b))
    assert sorted(alone) == ["close", "mic", "mic", "speaker", "speaker", "speakers"]
    assert icons.shown(course.play) == "play" and icons.shown(course.stop) == "stop"
    assert course.play.shortcut() == QKeySequence("Alt+P")
    assert course.stop.shortcut() == QKeySequence("Alt+S")
    assert talk.mine_button.shortcut() == QKeySequence("Ctrl+M")
    assert icons.shown(talk.mine_button) == "play" and talk.mine_button.text() == "Me"
