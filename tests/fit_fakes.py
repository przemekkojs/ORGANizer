"""A stand-in for the fit process."""


class FakeFitProcess:
    def __init__(self, request):
        self.request = request
        self.messages = []
        self.alive = True
        self.terminated = False
        self.closed = False

    def poll(self):
        return bool(self.messages)

    def recv(self):
        return self.messages.pop(0)

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.terminated, self.alive = True, False

    def join(self, timeout=None):
        pass

    def close(self):
        self.closed = True
