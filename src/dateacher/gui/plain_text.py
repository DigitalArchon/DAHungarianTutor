# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Text shown as text, never as HTML, wherever it came from (after Sealed Lore's).

Qt draws a label's, a message box's and a tooltip's text as HTML when its first
line looks as if it holds a tag (Qt's AutoText). Words from decks, courses, models
and file names reach all three: a note's `&lt;img height=1000000&gt;`, un-escaped on
import, made the lesson window a million pixels tall. Two rules, installed once where
the application is made (`app.run`, the tests' conftest), hold everywhere rather
than site by site:

* **Labels are plain text** unless made rich on purpose: every QLabel still on
  AutoText as it is polished is set to PlainText (`PlainStyle`). That takes in
  message boxes too. A label meant to show markup says so with
  `setTextFormat(Qt.TextFormat.RichText)` and escapes whatever it holds from
  outside (`html.escape`).
* **Text can be copied**: a label's text can be selected with the mouse and copied
  (Ctrl+C, or its menu), unless the label says NoTextInteraction; a list's or a
  table's selected rows copy as plain text (Ctrl+C, or Copy in its menu).
* **Tooltips are shown as given**: every way the app sets one goes through
  `plain_tip`, which hands Qt a text that might be taken for HTML as HTML showing
  exactly those characters. A tooltip meant as markup is wrapped in `Rich`.
"""

from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence, QTextDocumentFragment
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProxyStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidgetItem,
    QWidget,
)


class Rich(str):
    """A tooltip that is markup on purpose (anything from outside in it escaped)."""


_SHOWN = ("<p style='white-space:pre-wrap'>", "</p>")


def plain_tip(text):
    """`text` as a tooltip shows it, character for character."""
    if isinstance(text, Rich) or not isinstance(text, str) or not GuiQt.mightBeRichText(text):
        return text
    start, end = _SHOWN
    inner = text[len(start):-len(end)]
    if text.startswith(start) and text.endswith(end) and "<" not in inner and ">" not in inner:
        return text                     # made here already, and set again
    return f"{start}{html.escape(text, quote=False)}{end}"


def plain_label(widget: object) -> None:
    """A label still on AutoText becomes plain text (Qt's own tooltip label aside:
    tooltips go through `plain_tip`); and its text can be selected and copied."""
    if not isinstance(widget, QLabel) or widget.metaObject().className() == "QTipLabel":
        return
    if widget.textFormat() == Qt.TextFormat.AutoText:
        widget.setTextFormat(Qt.TextFormat.PlainText)
    flags = widget.textInteractionFlags()
    if flags != Qt.TextInteractionFlag.NoTextInteraction:
        widget.setTextInteractionFlags(flags | Qt.TextInteractionFlag.TextSelectableByMouse)


ROW_HTML = Qt.ItemDataRole.UserRole + 1     # a row drawn from html (course_window.BLOCK)
ROW_COPY = Qt.ItemDataRole.UserRole + 5     # a row's text to copy, where its html has more


def row_text(item) -> str:
    """A list row or table cell as plain text: the html it's drawn from, if it has one."""
    plain = item.data(ROW_COPY)
    if isinstance(plain, str) and plain:
        return plain
    rich = item.data(ROW_HTML)
    if isinstance(rich, str) and rich.lstrip().startswith("<"):
        return QTextDocumentFragment.fromHtml(rich).toPlainText().strip()
    return item.text()


def copy_rows(view) -> None:
    items = view.selectedItems()
    if isinstance(view, QTableWidget):
        rows: dict[int, list] = {}
        for it in sorted(items, key=lambda i: (i.row(), i.column())):
            rows.setdefault(it.row(), []).append(row_text(it))
        text = "\n".join("\t".join(cells) for cells in rows.values())
    else:
        text = "\n".join(row_text(it) for it in sorted(items, key=view.row))
    if text:
        QApplication.clipboard().setText(text)


def copyable(widget: object) -> None:
    """A list or table: Ctrl+C (and Copy in its menu) copies the rows selected."""
    if not isinstance(widget, (QListWidget, QTableWidget)) or widget.property("copyable"):
        return
    widget.setProperty("copyable", True)
    action = QAction("Copy", widget)
    action.setShortcut(QKeySequence.StandardKey.Copy)
    action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
    action.triggered.connect(lambda: copy_rows(widget))
    widget.addAction(action)
    if widget.contextMenuPolicy() == Qt.ContextMenuPolicy.DefaultContextMenu:
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)


class PlainStyle(QProxyStyle):
    """The platform's style, with every label made plain text as it is polished: the
    one place every label passes before it is drawn."""

    def polish(self, target):  # noqa: ANN001 - a widget, a palette or the application
        if isinstance(target, QWidget):
            plain_label(target)
            copyable(target)
        return super().polish(target)


# (class, method, which argument is the tooltip)
TIP_SETTERS = (
    (QWidget, "setToolTip", 0),
    (QAction, "setToolTip", 0),
    (QListWidgetItem, "setToolTip", 0),
    (QTableWidgetItem, "setToolTip", 0),
    (QTreeWidgetItem, "setToolTip", 1),
    (QTabWidget, "setTabToolTip", 1),
)


def _wrapped(original, position: int):
    def set_tip(self, *args, **kwargs):
        if len(args) > position:
            args = (*args[:position], plain_tip(args[position]), *args[position + 1:])
        return original(self, *args, **kwargs)

    set_tip.plain_tip = True
    set_tip.__name__ = getattr(original, "__name__", "setToolTip")
    return set_tip


def install(app: QApplication) -> None:
    """Once, as the application is made and before its stylesheet: labels are plain
    text, and every tooltip the app sets is shown as given."""
    if not isinstance(app.style(), PlainStyle):
        app.setStyle(PlainStyle(app.style().name()))
    for cls, name, position in TIP_SETTERS:
        current = cls.__dict__.get(name)
        if current is None or getattr(current, "plain_tip", False):
            continue
        setattr(cls, name, _wrapped(current, position))
