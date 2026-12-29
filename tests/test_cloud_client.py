"""The online client: API client, offline outbox, RemoteDatabase and the offline banner.

No server is needed: requests go to an in-memory fake (httpx.MockTransport).
"""
import inspect
import json
import os
import re
from pathlib import Path

import httpx
import pytest

from cloud.api import ApiClient, ApiError, Offline, SessionExpired
from cloud.credentials import MemoryCredentialStore
from cloud.outbox import Outbox
from cloud.remote_db import NO_CONNECTION, RemoteDatabase

ROOT = Path(__file__).resolve().parents[1]
TOKENS = {"access_token": "access-1", "refresh_token": "refresh-1", "token_type": "bearer", "expires_in": 900}
ME = {"user": {"id": "u-1", "email": "w@corp.com", "full_name": "Wendy", "role": "employee", "status": "active",
               "created_at": "2026-11-01T08:00:00Z"},
      "company": {"id": "c-1", "name": "Corp", "join_code": None}}


class FakeServer:
    """Answers like the API; ``down`` makes every request fail like a dropped network."""

    def __init__(self):
        self.down = False
        self.calls = []
        self.access = "access-1"
        self.sync_batches = []
        self.me = json.loads(json.dumps(ME))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path, body))
        if path == "/auth/login":
            return httpx.Response(200, json=TOKENS) if body["password"] == "right password" else \
                httpx.Response(401, json={"detail": "Wrong e-mail or password"})
        if path == "/auth/refresh":
            if body["refresh_token"] == "revoked":
                return httpx.Response(401, json={"detail": "The session expired, please sign in again"})
            self.access = "access-2"
            return httpx.Response(200, json={**TOKENS, "access_token": "access-2", "refresh_token": "refresh-2"})
        if path == "/auth/logout":
            return httpx.Response(204)
        if request.headers.get("Authorization") != f"Bearer {self.access}":
            return httpx.Response(401, json={"detail": "Not signed in"})
        if path == "/auth/me":
            return httpx.Response(200, json=self.me)
        if path == "/users/me/preferences" and method == "PATCH":
            if body.get("language") not in (None, "en", "ar"):
                return httpx.Response(422, json={"detail": "language must be en or ar"})
            self.me["user"].update(body)
            return httpx.Response(200, json=self.me["user"])
        if path == "/sessions/sync":
            self.sync_batches.append(body)
            return httpx.Response(200, json={"sessions": len(body["sessions"]), "events": len(body["events"])})
        if path == "/tasks" and method == "GET":
            return httpx.Response(200, json=[{"id": "t-1", "user_id": "u-1", "assigned_by": None, "title": "Report",
                                              "description": None, "priority": "urgent", "is_done": False,
                                              "deadline_date": "2030-01-31", "deadline_time": "17:00:00",
                                              "created_at": "2026-11-01T08:00:00Z", "completed_at": None}])
        return httpx.Response(404, json={"detail": "Not found"})


@pytest.fixture
def server():
    return FakeServer()


def make_api(server, credentials=None):
    http = httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(server))
    return ApiClient("http://api.test", http=http, credentials=credentials or MemoryCredentialStore())


@pytest.fixture
def remote(server, tmp_path):
    api = make_api(server)
    db = RemoteDatabase(api, outbox_path=str(tmp_path / "outbox.db"), start_sync=False)
    yield db
    db.outbox.close()


# ---------------------------------------------------------------- API client
def test_login_remembers_only_the_refresh_token(server):
    store = MemoryCredentialStore()
    api = make_api(server, store)
    assert api.login("w@corp.com", "right password")["user"]["full_name"] == "Wendy"
    assert store.secret == "refresh-1"                      # never the password
    api.logout()
    assert store.secret is None


def test_login_without_remember_stores_nothing(server):
    store = MemoryCredentialStore()
    make_api(server, store).login("w@corp.com", "right password", remember=False)
    assert store.secret is None


def test_wrong_password_raises_the_servers_message(server):
    with pytest.raises(ApiError, match="Wrong e-mail or password"):
        make_api(server).login("w@corp.com", "nope")


def test_expired_access_token_is_refreshed_once(server):
    api = make_api(server)
    api.login("w@corp.com", "right password")
    server.access = "access-2"                              # the server rotated: access-1 is now refused
    assert api.get("/auth/me")["user"]["id"] == "u-1"
    assert [c[1] for c in server.calls].count("/auth/refresh") == 1


def test_failed_refresh_ends_the_session(server):
    store = MemoryCredentialStore("revoked")
    api = make_api(server, store)
    expired = []
    api.on_session_expired(lambda: expired.append(True))
    assert api.restore() is None
    assert expired == [True] and store.secret is None and not api.signed_in


def test_network_errors_mark_the_client_offline_then_online(server):
    api = make_api(server)
    changes = []
    api.on_connection_change(changes.append)
    api.login("w@corp.com", "right password")
    server.down = True
    with pytest.raises(Offline):
        api.get("/auth/me")
    server.down = False
    api.get("/auth/me")
    assert changes == [True, False, True]


# ---------------------------------------------------------------- outbox
def test_outbox_survives_a_restart_and_sends_once(server, tmp_path):
    path = str(tmp_path / "outbox.db")
    outbox = Outbox(path)
    outbox.start_session("s-1", "2026-11-05")
    outbox.add_event("s-1", "focus")
    outbox.update_session("s-1", focus_seconds=30, away_seconds=2)
    outbox.close()

    outbox = Outbox(path)                                   # the app was closed and opened again
    api = make_api(server)
    api.login("w@corp.com", "right password")
    assert outbox.pending() == 2 and outbox.flush(api)
    sent = server.sync_batches[-1]
    assert sent["sessions"][0]["focus_seconds"] == 30 and sent["events"][0]["event_type"] == "focus"
    assert outbox.pending() == 0 and outbox.flush(api)      # nothing new: nothing sent
    assert len(server.sync_batches) == 1
    outbox.close()


def test_outbox_keeps_data_while_offline_and_counters_only_grow(server, tmp_path):
    outbox = Outbox(str(tmp_path / "outbox.db"))
    api = make_api(server)
    api.login("w@corp.com", "right password")
    outbox.start_session("s-1", "2026-11-05")
    server.down = True
    with pytest.raises(Offline):
        outbox.flush(api)
    outbox.update_session("s-1", focus_seconds=50)
    outbox.update_session("s-1", focus_seconds=40)          # an older value never lowers it
    server.down = False
    assert outbox.flush(api)
    assert server.sync_batches[-1]["sessions"][0]["focus_seconds"] == 50
    outbox.update_session("s-1", ended=True, focus_seconds=60)
    assert outbox.flush(api) and "ended_at" in server.sync_batches[-1]["sessions"][0]
    assert outbox.pending() == 0
    outbox.close()


def test_outbox_stores_no_titles_or_secrets(tmp_path):
    path = tmp_path / "outbox.db"
    outbox = Outbox(str(path))
    outbox.start_session("s-1", "2026-11-05")
    outbox.add_event("s-1", "distraction")
    outbox.close()
    raw = path.read_bytes()
    assert b"password" not in raw and b"token" not in raw


# ---------------------------------------------------------------- RemoteDatabase
def test_sessions_record_offline(remote, server):
    remote.sign_in("w@corp.com", "right password")
    server.down = True
    session_id = remote.create_session("u-1")
    remote.log_event(session_id, "away")
    remote.update_session_progress(session_id, 10, 5, distraction_seconds=1)
    remote.end_session(session_id, 12, 5, distraction_seconds=1)
    assert remote.outbox.pending() == 2                    # the session and one event, waiting
    server.down = False
    assert remote.outbox.flush(remote.api)
    sent = server.sync_batches[-1]
    assert sent["sessions"][0]["id"] == session_id and sent["sessions"][0]["focus_seconds"] == 12


def test_reads_and_writes_report_no_connection(remote, server):
    remote.sign_in("w@corp.com", "right password")
    server.down = True
    assert remote.get_tasks("u-1") == []
    assert remote.get_today_totals() == {"focus_seconds": 0, "distraction_seconds": 0, "away_seconds": 0}
    assert remote.update_task_deadline("t-1", None) == (False, NO_CONNECTION)
    assert remote.add_task("u-1", "x") is None
    assert remote.sign_in("w@corp.com", "right password") == (None, NO_CONNECTION)


def test_rows_have_the_shapes_the_screens_expect(remote):
    user, _ = remote.sign_in("w@corp.com", "right password")
    assert user == {"id": "u-1", "username": "w@corp.com", "email": "w@corp.com", "full_name": "Wendy",
                    "role": "employee", "status": "approved"}
    task = remote.get_tasks("u-1")[0]
    assert task["deadline_time"] == "17:00" and task["is_done"] == 0
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", task["created_at"])


def test_the_email_cannot_be_changed_online(remote):
    remote.sign_in("w@corp.com", "right password")
    ok, message = remote.update_user_profile("u-1", full_name="Wendy", username="other@corp.com")
    assert not ok and "e-mail" in message


# ---------------------------------------------------------------- the two databases match
def _called_database_methods():
    """Every ``db.<name>(`` / ``self.db.<name>(`` in the code that runs against either database."""
    names = set()
    for folder in ("ui", "assistant", "chat", "knowledge"):
        for path in (ROOT / folder).rglob("*.py"):
            if path.name == "selftest.py":
                continue
            names |= set(re.findall(r"\b(?:self\.)?_?db\.([a-z_]+)\(", path.read_text(encoding="utf-8")))
    names |= set(re.findall(r"\bself\.db\.([a-z_]+)\(", (ROOT / "main.py").read_text(encoding="utf-8")))
    return names


def test_remote_database_offers_every_method_the_app_calls():
    from database.db_manager import DatabaseManager

    called = _called_database_methods()
    assert len(called) > 40
    for name in sorted(called):
        assert hasattr(RemoteDatabase, name), f"RemoteDatabase lacks {name}"
        local, online = inspect.signature(getattr(DatabaseManager, name)), inspect.signature(getattr(RemoteDatabase, name))
        assert list(local.parameters)[:len(online.parameters)] == list(online.parameters), \
            f"{name}: {local} vs {online}"


def test_repository_views_work_online(remote):
    assert remote.chats.get_ai_chats.__name__ == "get_ai_chats"
    with pytest.raises(AttributeError):
        remote.chats.delete_task


# ---------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def qt_app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt5")
    from PyQt5.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_offline_banner_and_disabled_pages(qt_app, db):
    from ui.employee_screen import EmployeeScreen

    user = db.get_user("marwan", "1234", "employee")
    screen = EmployeeScreen(user=user, db=db)
    screen.set_online(False)
    assert not screen.connection_banner.isHidden()
    assert not screen.sidebar._buttons["todo"].isEnabled()
    assert screen.sidebar._buttons["session"].isEnabled() and screen.sidebar._buttons["ai_helper"].isEnabled()
    screen.set_online(True)
    assert screen.connection_banner.isHidden() and screen.sidebar._buttons["todo"].isEnabled()
    screen.deleteLater()


def test_session_page_works_with_uuid_session_ids(qt_app, remote):
    from detection.session import SessionState
    from ui.employee_screen import SessionPage

    remote.sign_in("w@corp.com", "right password")
    page = SessionPage(user=remote.me, db=remote)
    page.session_id = remote.create_session("u-1")
    page.session_state = SessionState(page.session_id, "u-1")
    page.session_state.camera_ready = True
    page.session_state.person = True
    for _ in range(5):
        page._tick()                                       # five counted seconds -> one progress update
    assert remote.outbox.pending() >= 1
    page.deleteLater()


def test_sign_out_clears_the_stored_sign_in(remote):
    remote.sign_in("w@corp.com", "right password")
    remote.sign_out()
    assert remote.api.credentials.load() is None and not remote.api.signed_in
    with pytest.raises(SessionExpired):
        remote.api.get("/auth/me")


def test_closing_stops_the_sync_thread_and_sends_what_is_queued(server, tmp_path):
    """Closing the app must stop the background sender cleanly and flush the outbox."""
    api = make_api(server)
    db = RemoteDatabase(api, outbox_path=str(tmp_path / "outbox.db"), sync_interval=60)   # thread running
    db.sign_in("w@corp.com", "right password")
    session_id = db.create_session("u-1")
    db.end_session(session_id, 5, 0)
    db.close()
    assert not db.sync.is_alive()
    assert server.sync_batches and server.sync_batches[-1]["sessions"][0]["id"] == session_id


# ---------------------------------------------------------------- the online chat model (Phase 3)
class ChatServer(FakeServer):
    """Adds the streamed /ai/chat answer."""

    def __init__(self, events):
        super().__init__()
        self.events = events
        self.asked = []

    def __call__(self, request):
        if request.url.path == "/ai/chat":
            if request.headers.get("Authorization") != f"Bearer {self.access}":
                return httpx.Response(401, json={"detail": "Not signed in"})
            self.asked.append(json.loads(request.content))
            if isinstance(self.events, httpx.Response):
                return self.events
            body = "".join("data: " + json.dumps(e) + "\n\n" for e in self.events)
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        return super().__call__(request)


def _run_worker(qt_app, api, request):
    from llm.workers import GenerateWorker

    worker = GenerateWorker(api, request)
    pieces, outcome = [], {}
    worker.piece.connect(pieces.append)
    worker.done.connect(lambda stopped: outcome.setdefault("done", stopped))
    worker.failed.connect(lambda message: outcome.setdefault("failed", message))
    worker.run()                       # in this thread: the signals are delivered directly
    return worker, "".join(pieces), outcome


def test_worker_streams_the_servers_answer_and_sources(qt_app):
    server = ChatServer([{"type": "delta", "text": "Max "}, {"type": "delta", "text": "pooling."},
                         {"type": "done", "sources": ["cnn-notes.md"]}])
    api = make_api(server)
    api.login("w@corp.com", "right password")
    worker, text, outcome = _run_worker(qt_app, api, {"chat_id": "c-1", "question": "What is pooling?"})
    assert text == "Max pooling." and outcome == {"done": False} and worker.sources == ["cnn-notes.md"]
    assert server.asked == [{"chat_id": "c-1", "question": "What is pooling?"}]   # only the question


def test_worker_reports_server_errors_and_the_daily_limit(qt_app):
    busy = ChatServer([{"type": "error", "message": "The AI service is busy.", "busy": True}])
    api = make_api(busy)
    api.login("w@corp.com", "right password")
    assert _run_worker(qt_app, api, {"chat_id": "c", "question": "q"})[2] == {"failed": "The AI service is busy."}
    limit = ChatServer(httpx.Response(429, json={"detail": "Your company has used today's AI allowance."}))
    api = make_api(limit)
    api.login("w@corp.com", "right password")
    assert "allowance" in _run_worker(qt_app, api, {"chat_id": "c", "question": "q"})[2]["failed"]


def test_worker_offline_is_reported(qt_app, server):
    api = make_api(server)
    api.login("w@corp.com", "right password")
    server.down = True
    assert _run_worker(qt_app, api, {"chat_id": "c", "question": "q"})[2] == {"failed": "No connection to the server."}


def test_general_questions_go_to_the_server_with_the_chat_id(db, marwan):
    from chat.chat_client import ChatClient

    client = ChatClient(db, marwan["id"])
    client.backend._model_present = lambda: True
    chat = client.new_chat()
    client.send_message(chat.id, "How do I build a CNN in PyTorch?")
    reply = client.stream_reply(chat.id, delay=0)
    assert reply.kind == "llm"
    assert reply.request == {"chat_id": chat.id, "question": "How do I build a CNN in PyTorch?"}


def test_settings_say_what_is_sent_to_the_model(qt_app, db, marwan):
    from ui.settings_screen import SettingsScreen

    screen = SettingsScreen(user=marwan, db=db)
    text = screen.ai_privacy_label.text()
    assert "Never sent" in text and "tasks" in text and "Groq" in text and "30 days" in text
    screen.deleteLater()


# ---------------------------------------------------------------- e-mail settings (Phase 5)
def test_email_preferences_round_trip(server, remote):
    remote.api.login("w@corp.com", "right password")
    assert remote.email_preferences() == {"email_notifications": True, "language": "en"}
    assert remote.set_email_preferences(email_notifications=False, language="ar") == (True, "E-mail settings saved")
    assert ("PATCH", "/users/me/preferences", {"email_notifications": False, "language": "ar"}) in server.calls
    assert remote.email_preferences() == {"email_notifications": False, "language": "ar"}
    assert remote.set_email_preferences(language="fr") == (False, "Unknown language")
    assert remote.set_email_preferences() == (False, "Nothing to update")
    server.down = True
    ok, message = remote.set_email_preferences(email_notifications=True)
    assert not ok and "connection" in message.lower()


def test_settings_email_card(qt_app, server, remote):
    from ui.settings_screen import SettingsScreen

    remote.api.login("w@corp.com", "right password")
    screen = SettingsScreen(user=remote.me, db=remote)
    assert not screen.email_card.isHidden() and screen.email_meetings_check.isChecked()
    screen.email_meetings_check.setChecked(False)
    assert server.me["user"]["email_notifications"] is False and "saved" in screen.email_status.text()
    screen.email_language_combo.setCurrentIndex(screen.email_language_combo.findData("ar"))
    assert server.me["user"]["language"] == "ar"
    server.down = True
    screen.email_meetings_check.setChecked(True)                   # fails: the box goes back to the saved value
    assert not screen.email_meetings_check.isChecked() or "connection" in screen.email_status.text().lower()
    screen.deleteLater()


def test_settings_email_card_is_hidden_offline_mode(qt_app, db, marwan):
    from ui.settings_screen import SettingsScreen

    screen = SettingsScreen(user=marwan, db=db)                      # the local database sends no e-mail
    assert screen.email_card.isHidden()
    screen.deleteLater()


# ------------------------------------------------------------------ edge fallback (cloud/api.py)
def _fake_network(monkeypatch, failing_host):
    """Connections to ``failing_host`` cannot be opened; anything sent by address succeeds."""
    from cloud import api
    addresses = {"api.example.up.railway.app": "10.0.0.1", "web.example.up.railway.app": "10.0.0.2"}
    monkeypatch.setattr(api.socket, "getaddrinfo",
                        lambda host, port, family: [(family, 1, 6, "", (addresses[host], port))])
    sent = []

    def handle_request(self, request):
        sent.append((request.url.host, request.headers["Host"], request.extensions.get("sni_hostname")))
        if request.url.host == failing_host:
            raise httpx.ConnectTimeout("dropped", request=request)
        return httpx.Response(200, json={"status": "ok"}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    return sent


def test_a_connection_that_cannot_open_is_tried_through_the_fallback_edge(monkeypatch):
    from cloud.api import EdgeFallbackTransport
    sent = _fake_network(monkeypatch, failing_host="api.example.up.railway.app")
    with httpx.Client(transport=EdgeFallbackTransport("web.example.up.railway.app")) as client:
        assert client.get("https://api.example.up.railway.app/health").json() == {"status": "ok"}
    # second try goes to the other edge address, still naming the API (TLS checks the API's certificate)
    assert sent == [("api.example.up.railway.app", "api.example.up.railway.app", None),
                    ("10.0.0.2", "api.example.up.railway.app", "api.example.up.railway.app")]


def test_without_a_fallback_host_the_error_is_kept(monkeypatch):
    from cloud.api import EdgeFallbackTransport
    _fake_network(monkeypatch, failing_host="api.example.up.railway.app")
    with httpx.Client(transport=EdgeFallbackTransport(None)) as client:
        with pytest.raises(httpx.ConnectTimeout):
            client.get("https://api.example.up.railway.app/health")


def test_the_fallback_host_is_used_only_for_railway_addresses(monkeypatch):
    from cloud import config
    monkeypatch.delenv("OFFICE_API_FALLBACK_HOST", raising=False)
    monkeypatch.setenv("OFFICE_API_URL", "https://x-production.up.railway.app")
    assert config.fallback_host() == config.RAILWAY_FALLBACK_HOST
    monkeypatch.setenv("OFFICE_API_URL", "http://127.0.0.1:8000")
    assert config.fallback_host() is None
    monkeypatch.setenv("OFFICE_API_FALLBACK_HOST", "")
    monkeypatch.setenv("OFFICE_API_URL", "https://x-production.up.railway.app")
    assert config.fallback_host() is None


def test_after_the_fallback_saved_a_request_it_goes_first(monkeypatch):
    from cloud.api import EdgeFallbackTransport
    sent = _fake_network(monkeypatch, failing_host="api.example.up.railway.app")
    with httpx.Client(transport=EdgeFallbackTransport("web.example.up.railway.app")) as client:
        for _ in range(3):
            assert client.get("https://api.example.up.railway.app/health").status_code == 200
    # the first request pays for one failed try; the next two go straight to the address that works
    assert [entry[0] for entry in sent] == ["api.example.up.railway.app", "10.0.0.2", "10.0.0.2", "10.0.0.2"]


def test_the_preferred_fallback_is_dropped_when_it_stops_working(monkeypatch):
    from cloud.api import EdgeFallbackTransport
    _fake_network(monkeypatch, failing_host="api.example.up.railway.app")
    transport = EdgeFallbackTransport("web.example.up.railway.app")
    with httpx.Client(transport=transport) as client:
        client.get("https://api.example.up.railway.app/health")          # remembers 10.0.0.2
        assert transport._edge_address == "10.0.0.2"
        sent = _fake_network(monkeypatch, failing_host="10.0.0.2")      # now that one drops connections
        assert client.get("https://api.example.up.railway.app/health").status_code == 200
    assert [entry[0] for entry in sent] == ["10.0.0.2", "api.example.up.railway.app"]
    assert transport._edge_address is None                               # back to the normal order
