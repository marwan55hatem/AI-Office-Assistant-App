"""Where the server is.

Order: the OFFICE_API_URL environment variable (testing, a staging server), then the address the
installer was built with (``server_url.txt`` next to the bundled files, written by
``packaging/build.ps1 -ApiUrl``), then the local development server.
"""
import os
from urllib.parse import urlsplit

from app_paths import BUNDLE_DIR

DEFAULT_API_URL = "http://127.0.0.1:8000"   # not "localhost": on Windows it tries IPv6 first, ~2 s per new connection
SERVER_URL_FILE = os.path.join(BUNDLE_DIR, "server_url.txt")


def _built_in_url():
    """The server address written into the app at build time, or None."""
    try:
        with open(SERVER_URL_FILE, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def api_url() -> str:
    """The server address: the OFFICE_API_URL setting, the built-in one, or the default."""
    return (os.environ.get("OFFICE_API_URL") or _built_in_url() or DEFAULT_API_URL).rstrip("/")


# Another host on the same Railway edge network as the API (the project's website). When a new
# connection to the API's own edge address cannot be opened, the client tries this host's address.
RAILWAY_FALLBACK_HOST = "office-assistant-web-production.up.railway.app"


def fallback_host() -> str | None:
    """A second host whose address can carry API connections, or None (see cloud.api.EdgeFallbackTransport)."""
    override = os.environ.get("OFFICE_API_FALLBACK_HOST")
    if override is not None:
        return override.strip() or None
    host = urlsplit(api_url()).hostname or ""
    return RAILWAY_FALLBACK_HOST if host.endswith(".up.railway.app") else None


def use_local_database() -> bool:
    """OFFICE_BACKEND=local runs against the old single-PC SQLite file (development only)."""
    return os.environ.get("OFFICE_BACKEND", "").lower() == "local"
