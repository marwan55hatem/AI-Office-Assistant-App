"""Join screen -- employees request an account in their company; a manager approves it.

The employee enters the company code (or pastes the invite link) their manager gave
them. The screen never creates a usable account directly: ``db.join`` files a
*pending* request and a manager decides whether the account becomes active.
"""

import logging
import re
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.auth_form import (
    FOOTER_TEXT,
    add_brand,
    add_centered_note,
    build_auth_card,
    make_error_label,
    make_input,
    make_primary_button,
)


logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 10       # same rule as the online server
#: an invite link ends in ``...invite=<token>`` or ``.../join/<token>``
_INVITE = re.compile(r"(?:invite=|/join/)([A-Za-z0-9_-]{20,})")


def split_code(value):
    """``(company_code, invite_token)`` from what the employee typed or pasted."""
    value = value.strip()
    match = _INVITE.search(value)
    if match:
        return None, match.group(1)
    if len(value) > 16:                       # a bare invite token
        return None, value
    return value.upper(), None


class SignupScreen(QWidget):
    """Centered "Create Account" card that files a pending signup request."""

    go_back = pyqtSignal()
    signup_done = pyqtSignal()

    def __init__(self, db=None, parent=None):
        """The 'join a company' screen: name, e-mail, password and a company code or invite."""
        super().__init__(parent)
        self.db = db
        self._build_ui()

    # ------------------------------------------------------------------ #
    #  UI
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        """Build the page around the sign-up card."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SP_6, theme.SP_6, theme.SP_6, theme.SP_6)
        outer.addStretch(1)
        outer.addWidget(self._build_card(), 0, Qt.AlignHCenter)
        outer.addStretch(1)

    def _build_card(self):
        """Build the form card with its fields and buttons."""
        card, layout = build_auth_card(self, margins=(48, 24, 48, 28))
        self._add_back_button(layout)
        add_brand(layout, "users", "Join your company", "Your manager will review your request", wrap_subtitle=True)
        layout.addSpacing(theme.SP_4)
        self._add_fields(layout)
        layout.addLayout(self._build_strength_bar())
        self.error_label = make_error_label()
        layout.addWidget(self.error_label)
        layout.addSpacing(theme.SP_1)
        self.submit_button = make_primary_button("Submit Request", self._on_submit)
        layout.addWidget(self.submit_button)
        add_centered_note(layout, FOOTER_TEXT)
        return card

    def _add_back_button(self, layout):
        """The back arrow in the top-left corner of the card."""
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        self.back_button = QPushButton("←")
        self.back_button.setObjectName("IconButton")
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.setToolTip("Back to login")
        self.back_button.clicked.connect(lambda: self.go_back.emit())
        top_row.addWidget(self.back_button)
        top_row.addStretch(1)
        layout.addLayout(top_row)

    def _add_fields(self, layout):
        """Full name, e-mail, company code / invite link, password and its confirmation."""
        self.full_name_input = make_input("🧑  Full name")
        self.username_input = make_input("✉  Work e-mail")
        self.code_input = make_input("🏢  Company code or invite link")
        self.code_input.setToolTip("Ask your manager for the 8-character company code or an invite link")
        self.password_input = make_input("🔒  Password", password=True)
        self.password_input.textChanged.connect(self._update_strength)
        self.confirm_input = make_input("🔒  Confirm password", password=True)
        self.confirm_input.returnPressed.connect(self._on_submit)
        for field in (self.full_name_input, self.username_input, self.code_input,
                      self.password_input, self.confirm_input):
            layout.addWidget(field)

    def _build_strength_bar(self):
        """Three-segment password strength hint (cosmetic only)."""
        row = QHBoxLayout()
        row.setSpacing(theme.SP_1)

        self.strength_segments = []
        for _ in range(3):
            segment = QFrame()
            segment.setObjectName("BarTrack")
            segment.setFixedHeight(6)
            segment.setStyleSheet(
                "QFrame { background-color: %s; border: none; border-radius: 3px; }"
                % theme.ELEVATED
            )
            row.addWidget(segment, 1)
            self.strength_segments.append(segment)

        self.strength_label = QLabel("")
        self.strength_label.setObjectName("MutedLabel")
        row.addWidget(self.strength_label)

        self._update_strength()
        return row

    def _update_strength(self, *_args):
        """Colour the segments by password length: >=4 / >=8 / >=12."""
        if not hasattr(self, "strength_segments"):
            return
        length = len(self.password_input.text())
        score = 0
        if length >= 12:
            score = 3
        elif length >= 8:
            score = 2
        elif length >= MIN_PASSWORD_LENGTH:
            score = 1

        colours = {0: theme.ELEVATED, 1: theme.DANGER, 2: theme.WARNING, 3: theme.SUCCESS}
        for index, segment in enumerate(self.strength_segments):
            filled = index < score
            segment.setStyleSheet(
                "QFrame { background-color: %s; border: none; border-radius: 3px; }"
                % (colours[score] if filled else theme.ELEVATED)
            )
        self.strength_label.setText(
            {0: "", 1: "weak", 2: "good", 3: "strong"}[score]
        )

    # ------------------------------------------------------------------ #
    #  Logic
    # ------------------------------------------------------------------ #
    def _show_error(self, message):
        """Show a problem under the form."""
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self):
        """Hide the problem text."""
        self.error_label.clear()
        self.error_label.setVisible(False)

    def _clear_fields(self):
        """Empty the form (and the password fields) after leaving the screen."""
        self.full_name_input.clear()
        self.username_input.clear()
        self.code_input.clear()
        self.password_input.clear()
        self.confirm_input.clear()

    def _on_submit(self):
        """Check the form and send the join request; the account then waits for a manager's approval."""
        full_name = self.full_name_input.text().strip()
        username = self.username_input.text().strip()
        code_or_link = self.code_input.text().strip()
        password = self.password_input.text()
        confirm = self.confirm_input.text()

        if not full_name or not username or not code_or_link or not password or not confirm:
            self._show_error("Please fill in all fields")
            return
        if password != confirm:
            self._show_error("Passwords do not match")
            return
        if len(password) < MIN_PASSWORD_LENGTH:
            self._show_error(
                "Password must be at least %d characters" % MIN_PASSWORD_LENGTH
            )
            return

        if self.db is None:
            self._show_error("Database not available")
            return

        try:
            company_code, invite_token = split_code(code_or_link)
            ok, message = self.db.join(full_name, username, password,
                                       company_code=company_code, invite_token=invite_token)
        except Exception:
            # e.g. a locked database: report it instead of crashing the screen.
            logger.warning("could not save the request", exc_info=True)
            self._show_error("Could not save your request. Please try again.")
            return

        if not ok:
            self._show_error(message)
            return

        self._clear_error()
        self._clear_fields()

        QMessageBox.information(
            self,
            "Request Submitted",
            "Your signup request was submitted.\n"
            "A manager will review it shortly.",
        )
        self.signup_done.emit()
