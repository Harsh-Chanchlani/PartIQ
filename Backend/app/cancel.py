"""
Stop a running request: the UI's Stop button calls POST /api/requests/{id}/cancel with the id it sent as
X-Request-Id. Long work (design-agent steps, tool lookups) calls `check()` between steps and raises `Cancelled`;
the service checks again just before it writes, so a stopped request stores nothing. A model call already in
flight finishes first (it cannot be interrupted), so a stop takes effect at the next step.

The request id is bound to the worker thread that runs the (synchronous) route, so `check()` needs no argument.
"""

import re
import threading
import time
from contextlib import contextmanager

REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
KEEP_SECONDS = 3600

_lock = threading.Lock()
_cancelled: dict[str, float] = {}  # request id → when it was cancelled
_local = threading.local()


class Cancelled(Exception):
    """The user stopped this request."""


def valid(request_id: str | None) -> bool:
    return bool(request_id and REQUEST_ID.match(request_id))


def cancel(request_id: str) -> None:
    now = time.monotonic()
    with _lock:
        for rid, at in list(_cancelled.items()):  # forget old ids
            if now - at > KEEP_SECONDS:
                del _cancelled[rid]
        _cancelled[request_id] = now


def is_cancelled(request_id: str | None) -> bool:
    with _lock:
        return bool(request_id) and request_id in _cancelled


@contextmanager
def scope(request_id: str | None):
    """Bind `request_id` to this thread while the request runs (no-op for None / invalid ids)."""
    previous = getattr(_local, "request_id", None)
    _local.request_id = request_id if valid(request_id) else None
    try:
        yield
    finally:
        with _lock:
            _cancelled.pop(_local.request_id or "", None)
        _local.request_id = previous


def check() -> None:
    """Raise Cancelled if the current request was stopped."""
    if is_cancelled(getattr(_local, "request_id", None)):
        raise Cancelled("stopped by the user")
