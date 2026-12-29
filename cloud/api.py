"""HTTP client for the Office Assistant API.

* The access token is kept in memory; the refresh token in Windows Credential Manager.
* A 401 triggers one token refresh and one retry; if the refresh fails the session
  is over (``SessionExpired``).
* A network error marks the client offline (``Offline``) and tells the listeners, so
  the window can show its banner; the next successful call marks it online again.
* Passwords are sent only to the sign-in endpoints and are never stored or logged.
"""
import base64
import json
import logging
import socket
import threading
import time
from typing import Callable

import httpx

from cloud.config import fallback_host
from cloud.credentials import CredentialStore
from cloud.read_cache import ReadCache

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT = 2.0                      # a healthy connection opens in well under a second
TIMEOUT = httpx.Timeout(10.0, connect=CONNECT_TIMEOUT)
# A connection that could not be opened is tried again (nothing was sent yet, so this is safe for
# every method): hosts occasionally drop a new connection, which would otherwise show as "offline".
CONNECT_RETRIES = 2
EDGE_PREFERRED_SECONDS = 600               # how long the fallback address goes first after it saved a request
# An idle connection is kept this long. Opening a new one costs a TLS handshake (0.3 s or more, and
# seconds when the network drops it), which is what a click would wait for; httpx's own limit is 5 s.
KEEPALIVE_SECONDS = 60


class EdgeFallbackTransport(httpx.HTTPTransport):
    """Opens the connection through a second address of the same host network when the first fails.

    Railway serves every project from shared edge servers chosen by the TLS server name, and on
    some networks one edge address drops most new connections while another works. When a
    connection cannot be opened, the request is sent once more to an address of ``fallback_host``
    (resolved at that moment, never stored), still asking for the API's own name, so TLS checks
    the API's certificate exactly as before. Nothing was sent on the failed connection, so this
    is safe for every method.
    """

    def __init__(self, fallback_host: str | None = None, **kwargs):
        """``fallback_host`` is a second hostname that points at the same service through another network edge."""
        super().__init__(**kwargs)
        self.fallback_host = fallback_host
        self._edge_address: str | None = None      # the address that worked when the first one failed
        self._edge_until = 0.0                     # and until when to try it first (monotonic seconds)

    def _fallback_address(self, host: str) -> str | None:
        """An IPv4 address of the fallback host that differs from the main host's addresses, or None when there is none.

        """
        if not self.fallback_host or self.fallback_host == host:
            return None
        try:
            ours = {info[4][0] for info in socket.getaddrinfo(host, 443, socket.AF_INET)}
            other = [info[4][0] for info in socket.getaddrinfo(self.fallback_host, 443, socket.AF_INET)]
        except OSError:
            return None
        return next((address for address in other if address not in ours), None)

    def _send_to(self, request: httpx.Request, host: str, address: str) -> httpx.Response:
        """Send to ``address`` while asking for ``host``; the request is put back if the send fails."""
        url, headers, extensions = request.url, request.headers, request.extensions
        request.url = url.copy_with(host=address)
        request.headers = httpx.Headers(headers)
        request.headers["Host"] = host
        request.extensions = {**extensions, "sni_hostname": host}
        try:
            return super().handle_request(request)
        except BaseException:
            request.url, request.headers, request.extensions = url, headers, extensions
            raise

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Send the request; when the first address cannot be reached, retry through the second one and remember
        it for a while.
        """
        host = request.url.host
        secure = request.url.scheme == "https"
        # Once the second address has saved a request, it goes first for a while: otherwise every new
        # connection would wait for the first address to time out (2 s, tried 3 times) before the
        # one that works is used, and the window feels frozen on a network that drops most of them.
        if secure and self._edge_address and time.monotonic() < self._edge_until:
            try:
                return self._send_to(request, host, self._edge_address)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                self._edge_address, self._edge_until = None, 0.0        # it stopped working: start again
        try:
            return super().handle_request(request)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            address = self._fallback_address(host) if secure else None
            if address is None:
                raise
            logger.info("connection to %s failed; trying the edge address of %s", host, self.fallback_host)
            response = self._send_to(request, host, address)
            self._edge_address, self._edge_until = address, time.monotonic() + EDGE_PREFERRED_SECONDS
            return response


class ApiError(Exception):
    """The server answered with an error. ``status`` is the HTTP status code."""

    def __init__(self, status: int, message: str):
        """Keep the HTTP status next to the readable message so callers can tell 403 and 404 from real failures."""
        super().__init__(message)
        self.status = status


class Offline(Exception):
    """The server could not be reached."""


class SessionExpired(Exception):
    """The sign-in is no longer valid; the user must sign in again."""


def _expires_in(token: str) -> float:
    """Seconds until a JWT expires, read without checking the signature (the server checks it)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(claims["exp"]) - time.time()
    except (IndexError, ValueError, KeyError, TypeError):
        return 0.0


def _message(response: httpx.Response) -> str:
    """The readable text of an error response: the server's detail, the first validation message, or the HTTP reason.

    """
    try:
        detail = response.json().get("detail")
    except ValueError:
        return response.reason_phrase or "Error"
    if isinstance(detail, list):              # validation errors: first readable one
        text = detail[0].get("msg", "Invalid input") if detail else "Invalid input"
        return text.removeprefix("Value error, ")
    return str(detail or response.reason_phrase or "Error")


class ApiClient:
    """The desktop app's HTTP client for the online service: sign-in with token refresh, online/offline events, and
    cached reads.
    """
    def __init__(self, base_url: str, http: httpx.Client | None = None, credentials=None):
        """``http`` can be replaced in tests. The client starts signed out; ``credentials`` stores the refresh token
        between runs.
        """
        self.base_url = base_url.rstrip("/")
        self.http = http or httpx.Client(base_url=self.base_url, timeout=TIMEOUT,
                                         transport=EdgeFallbackTransport(
                                             fallback_host(), retries=CONNECT_RETRIES,
                                             limits=httpx.Limits(keepalive_expiry=KEEPALIVE_SECONDS)))
        self.credentials = credentials if credentials is not None else CredentialStore(self.base_url)
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._refresh_lock = threading.Lock()
        self._online: bool | None = None
        self._listeners: list[Callable[[bool], None]] = []
        self._expired_listeners: list[Callable[[], None]] = []
        self.me: dict | None = None
        self.cache: ReadCache | None = None        # see use_cache

    # ------------------------------------------------------------------ state
    @property
    def online(self) -> bool:
        """True while the last request reached the server."""
        return bool(self._online)

    @property
    def signed_in(self) -> bool:
        """True when a refresh token is held, so the session can continue."""
        return self._refresh_token is not None

    def use_cache(self, on_changed=None) -> None:
        """Answer this thread's reads from memory (the window calls this once, on its own thread)."""
        self.cache = ReadCache(lambda path, params: self.request("GET", path, params=params), on_changed)

    def _forget_answers(self) -> None:
        """Drop every cached answer (on sign-in, sign-out and when the session ends)."""
        if self.cache is not None:
            self.cache.clear()

    def on_connection_change(self, callback: Callable[[bool], None]) -> None:
        """Register a function that is called with True or False whenever the connection goes up or down."""
        self._listeners.append(callback)

    def on_session_expired(self, callback: Callable[[], None]) -> None:
        """Register a function that is called when the sign-in can no longer be refreshed."""
        self._expired_listeners.append(callback)

    def _set_online(self, online: bool) -> None:
        """Remember the connection state and tell the listeners only when it changed."""
        if online != self._online:
            self._online = online
            for callback in list(self._listeners):
                try:
                    callback(online)
                except Exception:
                    logger.warning("connection listener failed", exc_info=True)

    # ------------------------------------------------------------------ requests
    def _send(self, method: str, path: str, *, auth: bool, **kwargs) -> httpx.Response:
        """One raw request: adds the access token, turns network failures into ``Offline`` and records the connection
        state.
        """
        headers = kwargs.pop("headers", {})
        if auth and self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        try:
            response = self.http.request(method, path, headers=headers, **kwargs)
        except httpx.TransportError:
            self._set_online(False)
            raise Offline("The server could not be reached") from None
        self._set_online(True)
        return response

    def request(self, method: str, path: str, **kwargs):
        """Call an authenticated endpoint and return the decoded JSON (or None)."""
        if not self.signed_in:
            raise SessionExpired("Not signed in")
        used = self._access_token
        response = self._send(method, path, auth=True, **kwargs)
        if response.status_code == 401:
            self._refresh(used)
            response = self._send(method, path, auth=True, **kwargs)
            if response.status_code == 401:
                self._expire()
        if response.status_code >= 400:
            raise ApiError(response.status_code, _message(response))
        if method != "GET" and self.cache is not None:
            self.cache.written(path)
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def stream_events(self, path: str, body: dict, should_stop=lambda: False):
        """POST and yield the server-sent events of a streamed answer as dicts.

        Stops reading (and closes the connection, which also stops the server) as soon
        as ``should_stop()`` is true.
        """
        if not self.signed_in:
            raise SessionExpired("Not signed in")
        for attempt in (1, 2):
            headers = {"Authorization": f"Bearer {self._access_token}", "Accept": "text/event-stream"}
            try:
                with self.http.stream("POST", path, json=body, headers=headers,
                                      timeout=httpx.Timeout(120.0, connect=CONNECT_TIMEOUT)) as response:
                    self._set_online(True)
                    if response.status_code == 401 and attempt == 1:
                        response.read()
                        self._refresh()
                        continue
                    if response.status_code == 401:
                        self._expire()
                    if response.status_code >= 400:
                        response.read()
                        raise ApiError(response.status_code, _message(response))
                    for line in response.iter_lines():
                        if should_stop():
                            return
                        if line.startswith("data: "):
                            yield json.loads(line[6:])
                    return
            except httpx.TransportError:
                self._set_online(False)
                raise Offline("The server could not be reached") from None

    def get(self, path, **params):
        """GET a path; empty parameters are dropped. Reads on the window thread are answered from the read cache."""
        params = {k: v for k, v in params.items() if v is not None}
        return self.cache.get(path, params) if self.cache is not None else self.request("GET", path, params=params)

    def post(self, path, body=None):
        """POST a JSON body."""
        return self.request("POST", path, json=body)

    def put(self, path, body=None):
        """PUT a JSON body."""
        return self.request("PUT", path, json=body)

    def patch(self, path, body=None):
        """PATCH a JSON body."""
        return self.request("PATCH", path, json=body)

    def delete(self, path):
        """DELETE a path."""
        return self.request("DELETE", path)

    # ------------------------------------------------------------------ the live channel
    def socket_url(self, path: str) -> str:
        """``ws://`` / ``wss://`` address of a WebSocket endpoint on the same server."""
        base = self.base_url
        if base.startswith("https://"):
            return "wss://" + base[len("https://"):] + path
        return "ws://" + base[len("http://"):] + path if base.startswith("http://") else base + path

    def socket_token(self, force: bool = False) -> str:
        """An access token for the WebSocket, refreshed first when it has (almost) expired."""
        if not self.signed_in:
            raise SessionExpired("Not signed in")
        if force or self._access_token is None or _expires_in(self._access_token) < 60:
            self._refresh()
        return self._access_token

    # ------------------------------------------------------------------ tokens
    def _store_tokens(self, pair: dict, remember: bool = True) -> None:
        """Keep the new access and refresh tokens; the refresh token is saved for the next start when ``remember`` is
        set.
        """
        self._access_token = pair["access_token"]
        self._refresh_token = pair["refresh_token"]
        if remember:
            self.credentials.save(self._refresh_token)

    def _refresh(self, used: str | None = None) -> None:
        """New tokens. ``used``: the access token that was refused; nothing to do if another thread
        has replaced it in the meantime."""
        with self._refresh_lock:
            if used is not None and self._access_token not in (None, used):
                return
            token = self._refresh_token
            if token is None:
                self._expire()
            response = self._send("POST", "/auth/refresh", auth=False, json={"refresh_token": token})
            if response.status_code != 200:
                self._expire()
            self._store_tokens(response.json(), remember=self.credentials.load() is not None)

    def _expire(self):
        """The sign-in cannot be refreshed: forget everything, tell the listeners (the window shows the sign-in screen)
        and raise ``SessionExpired``.
        """
        self._access_token = self._refresh_token = None
        self._forget_answers()
        self.credentials.delete()
        for callback in list(self._expired_listeners):
            try:
                callback()
            except Exception:
                logger.warning("session-expired listener failed", exc_info=True)
        raise SessionExpired("Please sign in again")

    # ------------------------------------------------------------------ account flows
    def login(self, email: str, password: str, remember: bool = True) -> dict:
        """Sign in with e-mail and password; with ``remember`` the refresh token is kept so the next start signs in by
        itself.
        """
        response = self._send("POST", "/auth/login", auth=False, json={"email": email, "password": password})
        if response.status_code != 200:
            raise ApiError(response.status_code, _message(response))
        self._forget_answers()
        self._store_tokens(response.json(), remember)
        return self.load_me()

    def restore(self) -> dict | None:
        """Sign in again with the remembered refresh token; None if there is none or it is invalid."""
        token = self.credentials.load()
        if not token:
            return None
        self._refresh_token = token
        try:
            self._refresh()
            return self.load_me()
        except SessionExpired:
            return None

    def load_me(self) -> dict:
        """Fetch the signed-in user (with the company) from the server and keep it in ``me``."""
        self.me = self.request("GET", "/auth/me")
        return self.me

    def logout(self) -> None:
        """Forget the tokens and cached answers at once, then tell the server so the refresh token stops working."""
        token = self._refresh_token
        self._access_token = self._refresh_token = None
        self.me = None
        self._forget_answers()
        self.credentials.delete()
        if token:
            try:
                self._send("POST", "/auth/logout", auth=False, json={"refresh_token": token})
            except Offline:
                pass                         # the token still expires on its own

    def join(self, full_name: str, email: str, password: str, company_code=None, invite_token=None) -> str:
        """Create an employee account with a company code or an invite token; returns the server's message
        (approval may be pending).
        """
        body = {"full_name": full_name, "email": email, "password": password}
        if invite_token:
            body["invite_token"] = invite_token
        else:
            body["company_code"] = company_code
        response = self._send("POST", "/auth/join", auth=False, json=body)
        if response.status_code != 201:
            raise ApiError(response.status_code, _message(response))
        return response.json()["message"]

    def change_password(self, current: str, new: str) -> None:
        """Change the password; the server answers with fresh tokens, which replace the old ones."""
        pair = self.request("POST", "/auth/change-password", json={"current_password": current, "new_password": new})
        self._store_tokens(pair, remember=self.credentials.load() is not None)

    def close(self) -> None:
        """Close the HTTP connections."""
        self.http.close()
