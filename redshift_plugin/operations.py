"""Request-local cancellation with race-safe registration."""

import threading
import time
from .config import PluginError


class Operation:
    def __init__(self, timeout):
        self.event = threading.Event()
        self.deadline = time.monotonic() + timeout
        self.lock = threading.Lock()
        self.callback = None

    def cancel(self):
        self.event.set()
        with self.lock:
            if self.callback:
                self.callback()

    def check(self):
        if self.event.is_set() or time.monotonic() >= self.deadline:
            raise PluginError("Query cancelled or timed out; remote outcome may be uncertain")
