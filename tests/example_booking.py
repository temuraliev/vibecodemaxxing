"""Teaching fixture: one slot, one seat per request, two channels, no external I/O."""

from threading import Lock


class Desk:
    def __init__(self, capacity):
        self.remaining = capacity
        self.bookings = {}
        self.charges = []
        self._lock = Lock()

    def web(self, client, key):
        return self._reserve(client, key)

    def bot(self, client, key):
        return self._reserve(client, key)

    def _reserve(self, client, key):
        request = (client, key)
        with self._lock:
            if request in self.bookings:
                return self.bookings[request]
            if self.remaining == 0:
                return None
            self.remaining -= 1
            self.charges.append(client)
            self.bookings[request] = len(self.bookings) + 1
            return self.bookings[request]
