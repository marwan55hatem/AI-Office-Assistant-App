"""The time box of events, deadlines and meeting requests: typed or picked, the time must change."""
import pytest
from PyQt5.QtCore import Qt, QTime
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from ui import theme
from ui.calendar_event_dialog import CalendarEventDialog
from ui.meetings_screen import TimesEditor
from ui.widgets import TimeField


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _type(field, keys):
    field.lineEdit().selectAll()
    QTest.keyClicks(field.lineEdit(), keys)
    QTest.keyClick(field.lineEdit(), Qt.Key_Return)


@pytest.mark.parametrize("keys, expected", [
    ("14:30", "14:30"), ("1430", "14:30"), ("9", "09:00"), ("9:05", "09:05"), ("23:59", "23:59"),
    ("0", "00:00"), ("915", "09:15"), ("", "10:00"), ("abc", "10:00"),
])
def test_typing_a_time(app, keys, expected):
    field = TimeField(QTime(10, 0))
    if keys:
        _type(field, keys)
    assert field.time().toString("HH:mm") == field.currentText() == expected


def test_an_unfinished_time_keeps_the_last_one(app):
    field = TimeField(QTime(10, 0))
    _type(field, "14:3")
    assert field.time() == QTime(10, 0)


def test_picking_from_the_list(app):
    field = TimeField(QTime(10, 7))                               # not one of the steps: still shown
    assert field.currentText() == "10:07"
    field.setCurrentIndex(field.findText("15:45"))
    assert field.time() == QTime(15, 45)


class _Db:
    """A minimal database for the dialog under test; it remembers what was saved."""
    saved = None

    def get_all_employees(self):
        return []

    def create_calendar_event(self, title, event_date, created_by, **fields):
        self.saved = fields
        return 1

    def set_calendar_attendees(self, event_id, user_ids):
        return True, ""


def test_the_changed_event_time_is_saved(app):
    db = _Db()
    dialog = CalendarEventDialog(db, 1)
    dialog.title_input.setText("Server errors")
    dialog.start_check.setChecked(True)
    dialog.end_check.setChecked(True)
    _type(dialog.start_edit, "14:30")
    dialog.end_edit.setCurrentIndex(dialog.end_edit.findText("15:15"))
    assert dialog.isVisible() is False and db.saved is None       # Enter in the box does not save
    dialog._on_save()
    assert (db.saved["start_time"], db.saved["end_time"]) == ("14:30", "15:15")


def test_a_meeting_request_time_can_be_changed(app):
    editor = TimesEditor()
    _type(editor.edits[0].time_edit, "16:20")
    chosen = editor.times()[0]
    assert (chosen.hour, chosen.minute) == (16, 20) and chosen.tzinfo is not None
