"""The window's reads are answered from memory and refreshed in the background (cloud/read_cache.py)."""
import threading
import time

import pytest

from cloud.read_cache import FRESH_SECONDS, ReadCache


class Server:
    """A fake server: returns prepared answers, records every request and can be held back with a gate."""
    def __init__(self):
        self.answers, self.asked, self.gate = {}, [], None

    def __call__(self, path, params):
        self.asked.append(path)
        answer = self.answers.get(path, [])
        if self.gate is not None and threading.current_thread() is not threading.main_thread():
            self.gate.wait(5)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def server():
    return Server()


@pytest.fixture
def changed():
    return []


@pytest.fixture
def cache(server, changed):
    cache = ReadCache(server, changed.append)
    yield cache
    cache.close()


def _age(cache):
    for entry in cache._entries.values():
        entry[1] -= FRESH_SECONDS + 1


def _until(condition):
    end = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def test_a_repeated_read_is_answered_from_memory(cache, server):
    server.answers["/tasks"] = [{"id": 1}]
    assert cache.get("/tasks", {}) == cache.get("/tasks", {}) == [{"id": 1}]
    assert server.asked == ["/tasks"]


def test_an_old_answer_returns_at_once_and_the_new_one_is_announced(cache, server, changed):
    server.answers["/tasks"] = ["old"]
    cache.get("/tasks", {})
    _age(cache)
    server.answers["/tasks"], server.gate = ["new"], threading.Event()
    assert cache.get("/tasks", {}) == ["old"]                     # the server has not answered yet
    server.gate.set()
    _until(lambda: changed == ["/tasks"])
    assert cache.get("/tasks", {}) == ["new"]


def test_an_unchanged_answer_does_not_redraw(cache, server, changed):
    server.answers["/tasks"] = ["same"]
    cache.get("/tasks", {})
    _age(cache)
    cache.get("/tasks", {})
    _until(lambda: len(server.asked) == 2 and not cache._running)
    assert changed == []


def test_a_write_is_visible_in_the_next_read(cache, server):
    server.answers.update({"/tasks": ["before"], "/calendar": ["event"]})
    cache.get("/tasks", {}), cache.get("/calendar", {})
    server.answers["/tasks"] = ["after"]
    cache.written("/tasks/7/toggle")
    assert cache.get("/tasks", {}) == ["after"]
    cache.get("/calendar", {})
    assert server.asked == ["/tasks", "/calendar", "/tasks"]       # unrelated answers are kept


def test_an_answer_asked_before_a_write_is_dropped(cache, server):
    server.answers["/tasks"] = ["before"]
    cache.get("/tasks", {})
    _age(cache)
    server.gate = threading.Event()
    cache.get("/tasks", {})                                       # the background read is under way
    _until(lambda: len(server.asked) == 2)
    cache.written("/tasks")
    server.gate.set()
    _until(lambda: not cache._running)
    server.answers["/tasks"] = ["after"]
    assert cache.get("/tasks", {}) == ["after"]


def test_nothing_is_left_for_the_next_user(cache, server):
    server.answers["/tasks"] = ["first user"]
    cache.get("/tasks", {})
    _age(cache)
    server.gate = threading.Event()
    cache.get("/tasks", {})
    _until(lambda: len(server.asked) == 2)
    cache.clear()                                                 # sign-out while a read is under way
    server.gate.set()
    _until(lambda: not cache._running)
    assert cache._entries == {}


def test_single_records_are_always_read_from_the_server(cache, server):
    for path in ("/calendar/5", "/sessions/5", "/documents/5", "/ai/chats/5/messages", "/auth/me"):
        server.asked.clear()
        cache.get(path, {}), cache.get(path, {})
        assert server.asked == [path, path]


def test_other_threads_are_not_answered_from_memory(cache, server):
    server.answers["/tasks"] = ["old"]
    cache.get("/tasks", {})
    server.answers["/tasks"] = ["new"]
    seen = []
    thread = threading.Thread(target=lambda: seen.append(cache.get("/tasks", {})))
    thread.start(), thread.join()
    assert seen == [["new"]]


def test_changing_a_row_on_screen_does_not_change_memory(cache, server):
    server.answers["/chat/conversations"] = [{"unread": 2}]
    cache.get("/chat/conversations", {})[0]["unread"] = 0
    assert cache.get("/chat/conversations", {}) == [{"unread": 2}]


def test_a_failed_background_read_keeps_the_answer(cache, server, changed):
    server.answers["/tasks"] = ["kept"]
    cache.get("/tasks", {})
    _age(cache)
    server.answers["/tasks"] = RuntimeError("offline")
    cache.get("/tasks", {})
    _until(lambda: len(server.asked) == 2 and not cache._running)
    assert cache.get("/tasks", {}) == ["kept"] and changed == []


def test_prefetch_reads_side_by_side(cache, server):
    start = time.monotonic()
    cache.prefetch([lambda: time.sleep(0.2)] * 5, timeout=5)
    assert time.monotonic() - start < 0.8                         # one after another would be 1 s
