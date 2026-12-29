"""Small widget helpers shared by several screens (one copy instead of five)."""

import re

from PyQt5.QtCore import QEvent, QRegularExpression, QTime
from PyQt5.QtGui import QRegularExpressionValidator
from PyQt5.QtWidgets import QComboBox, QFrame, QLabel, QVBoxLayout

from ui import theme

CARD_MARGINS = (32, 28, 32, 32)       # left, top, right, bottom padding inside a card


def clear_layout(layout):
    """Remove and delete every widget in ``layout``, including those inside nested layouts
    (the layout itself stays). Without the recursion, widgets of a nested row layout would
    stay behind, still drawn on the parent widget."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())
            item.layout().deleteLater()


def make_card(title_text, subtitle=None):
    """A titled, shadowed card.  Returns ``(card, content_layout)``."""
    card = QFrame()
    card.setObjectName("Card")
    theme.apply_card_shadow(card)

    layout = QVBoxLayout(card)
    layout.setContentsMargins(*CARD_MARGINS)
    layout.setSpacing(theme.SP_3)

    title = QLabel(title_text)
    title.setObjectName("H3")
    layout.addWidget(title)

    if subtitle:
        hint = QLabel(subtitle)
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
    return card, layout


class TimeField(QComboBox):
    """A time of day: pick it from a list (every 15 minutes) or type it, e.g. 14:30, 1430 or 9.

    Used instead of QTimeEdit, which ignores most typing and whose arrows the theme hides.
    """

    STEP_MINUTES = 15
    #: what may be typed; anything else is refused as it is typed
    TYPED = r"([01]?\d|2[0-3])(:([0-5]\d?)?)?|([01]?\d|2[0-3])[0-5]\d"

    def __init__(self, time, parent=None):
        """A time box: type a time or pick one from the list in 15-minute steps."""
        super().__init__(parent)
        self._time = time
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setCompleter(None)
        self.setMaxVisibleItems(10)
        self.addItems("%02d:%02d" % divmod(m, 60) for m in range(0, 24 * 60, self.STEP_MINUTES))
        self.lineEdit().setValidator(QRegularExpressionValidator(QRegularExpression(self.TYPED), self))
        self.setStyleSheet("QComboBox { min-height: 28px; padding: 8px 14px; combobox-popup: 0; }"
                           "QComboBox:disabled { color: %s; }" % theme.TEXT_MUTED)
        self._style_text()
        self.setTime(time)
        self.lineEdit().editingFinished.connect(lambda: self.setTime(self.time()))

    def time(self):
        """The time in the box; the last complete one while something unfinished is typed."""
        match = re.fullmatch(r"(\d{1,2})(?::?(\d{2})|:)?", self.currentText().strip())
        typed = QTime(int(match.group(1)), int(match.group(2) or 0)) if match else QTime()
        return typed if typed.isValid() else self._time

    def setTime(self, time):
        """Show a time in the box; one between two steps is kept as typed."""
        self._time = time
        self.setCurrentIndex(self.findText(time.toString("HH:mm")))      # -1 when it is between two steps
        self.setEditText(time.toString("HH:mm"))

    def _style_text(self):
        """Colour the text for the enabled or disabled state."""
        colour = theme.TEXT_PRIMARY if self.isEnabled() else theme.TEXT_MUTED
        self.lineEdit().setStyleSheet("border: none; background: transparent; padding: 0; min-height: 0; color: %s;"
                                      % colour)

    def changeEvent(self, event):
        """Recolour the text when the box is enabled or disabled."""
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange and self.lineEdit() is not None:
            self._style_text()

    def showPopup(self):
        """Open the list with the entry nearest to the current time selected."""
        time = self.time()
        self.setCurrentIndex((time.hour() * 60 + time.minute()) // self.STEP_MINUTES)     # open near it
        self.setTime(time)
        super().showPopup()

    def wheelEvent(self, event):
        """Ignore the mouse wheel so scrolling the page does not change the time."""
        event.ignore()                      # scrolling the page must not change the time
