"""Cooperative cancellation for the single research worker."""
from threading import Event

_requested = Event()

class ResearchCancelled(BaseException):
    """Control signal that must bypass per-article Exception handlers."""

def reset():
    _requested.clear()

def request():
    _requested.set()

def check():
    if _requested.is_set():
        raise ResearchCancelled()
