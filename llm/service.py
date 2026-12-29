"""The language model as the chat screen sees it: a small, replaceable service.

The model now runs online (on the Office Assistant server, which calls Groq); nothing
is loaded on this computer. The screen still needs the same five things -- is it
ready, on what, start "loading", start writing an answer, free it when idle -- so a
fake can stand in for it in tests.
"""

from typing import Optional


class ModelService:
    """The online chat model, reached through the signed-in API client of ``db``."""

    def __init__(self, db=None):
        """Keep the database object, whose api is the signed-in server client."""
        self.db = db

    @property
    def api(self):
        """The server client, or None in local mode."""
        return getattr(self.db, "api", None)

    def available(self) -> bool:
        """True when questions can be sent: signed in to the server and online."""
        api = self.api
        return api is not None and api.signed_in and api.online

    def is_loaded(self) -> bool:
        """The model runs on the server, so there is nothing to load."""
        return True                      # nothing to load locally

    def device(self) -> Optional[str]:
        """The model runs in the cloud, not on this PC."""
        return "cloud"

    def create_load_worker(self, parent=None):
        """A worker that is ready at once (nothing to load); the AI Chat uses it like a loading step."""
        from llm.workers import ReadyWorker

        return ReadyWorker(parent)

    def create_generate_worker(self, request, parent=None):
        """``request`` is ``{"chat_id", "question"}`` (see ``ReplyStream.request``)."""
        from llm.workers import GenerateWorker

        return GenerateWorker(self.api, request, parent)

    def unload_if_idle(self, seconds: Optional[float] = None) -> bool:
        """Nothing is held in memory, so nothing is unloaded."""
        return False                     # nothing is held in memory
