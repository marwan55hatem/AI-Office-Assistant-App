"""Deliver the API client's connection and sign-in events to the Qt main thread.

The client can notice a dropped connection on the background sync thread; widgets may
only be touched on the main thread, so the events travel through queued Qt signals.
"""
from PyQt5.QtCore import QObject, pyqtSignal


class ConnectionEvents(QObject):
    """Turns the API client's callbacks into Qt signals, so the window thread can react."""
    connection_changed = pyqtSignal(bool)
    session_expired = pyqtSignal()
    data_changed = pyqtSignal(str)             # a background read brought a different answer (its path)

    def __init__(self, api, parent=None):
        """Register for connection and session-expired events of the client."""
        super().__init__(parent)
        api.on_connection_change(self.connection_changed.emit)
        api.on_session_expired(self.session_expired.emit)


def speed_up(db, events):
    """Let the window's reads be answered from memory; ``events.data_changed`` asks it to redraw."""
    use_cache = getattr(db, "use_cache", None)
    if callable(use_cache):
        use_cache(events.data_changed.emit)


def open_database():
    """The database the app uses: the server, or the local file with OFFICE_BACKEND=local."""
    from cloud.config import api_url, use_local_database

    if use_local_database():
        from database.db_manager import DatabaseManager
        return DatabaseManager()
    from cloud.api import ApiClient
    from cloud.remote_db import RemoteDatabase
    return RemoteDatabase(ApiClient(api_url()))
