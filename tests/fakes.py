class FakeMidiIn:
    def __init__(self, owner):
        self.owner = owner
        self.callback = None
        self.opened_port = None
        self.open = False

    def get_ports(self):
        return list(self.owner.input_ports)

    def ignore_types(self, **kwargs):
        self.ignored_types = kwargs

    def open_port(self, port):
        self.opened_port = port
        self.open = True

    def set_callback(self, callback):
        self.callback = callback

    def cancel_callback(self):
        self.callback = None

    def is_port_open(self):
        return self.open

    def close_port(self):
        self.open = False

    def fire(self, message):
        assert self.callback is not None
        self.callback((list(message), 0.0))


class FakeMidiOut:
    def __init__(self, owner):
        self.owner = owner
        self.opened_port = None
        self.sent = []
        self.open = False
        owner.outputs.append(self)

    def get_ports(self):
        return list(self.owner.output_ports)

    def open_port(self, port):
        self.opened_port = port
        self.open = True

    def send_message(self, message):
        self.sent.append(list(message))

    def is_port_open(self):
        return self.open

    def close_port(self):
        self.open = False


class FakeRtMidi:
    def __init__(self, input_ports=(), output_ports=None):
        self.input_ports = list(input_ports)
        self.output_ports = list(output_ports if output_ports is not None else input_ports)
        self.outputs = []
        self.inputs = []

    def MidiIn(self):
        instance = FakeMidiIn(self)
        self.inputs.append(instance)
        return instance

    def MidiOut(self):
        return FakeMidiOut(self)

    def inputs_opened_on(self, name):
        """Open MidiIn instances whose opened port is called ``name``."""
        return [
            port
            for port in self.inputs
            if port.open
            and port.opened_port is not None
            and port.opened_port < len(self.input_ports)
            and self.input_ports[port.opened_port] == name
        ]

    def outputs_opened_on(self, name):
        """Open MidiOut instances whose opened port is called ``name``."""
        return [
            port
            for port in self.outputs
            if port.open
            and port.opened_port is not None
            and port.opened_port < len(self.output_ports)
            and self.output_ports[port.opened_port] == name
        ]

    def fire_port(self, name, message):
        """Deliver ``message`` from the input port called ``name`` (as rtmidi would)."""
        ports = self.inputs_opened_on(name)
        assert ports, f"no open MidiIn on port {name!r}"
        for port in ports:
            port.fire(message)


class FakeEngine:
    """Stands in for ``MidiCommunicationDriver``'s confirmation API."""

    def __init__(self) -> None:
        self.requests: list[tuple[object, int, int | None]] = []
        self.resolver = lambda key: set()
        self.on_apply = self.on_timeout = self.on_external = None
        self.on_error = None

    def set_control_confirmers(self, resolver) -> None:
        self.resolver = resolver

    def set_callbacks(self, on_apply, on_timeout, on_external, on_error) -> None:
        # The adapter queues engine callbacks to its thread; when a test calls
        # them on the main thread, process the event loop like the UI would.
        def deliver(callback):
            def call(*args):
                import threading

                from PySide6.QtCore import QCoreApplication

                callback(*args)
                if threading.current_thread() is threading.main_thread():
                    QCoreApplication.processEvents()

            return call

        self.on_apply = deliver(on_apply)
        self.on_timeout = deliver(on_timeout)
        self.on_external = deliver(on_external)
        self.on_error = deliver(on_error)

    def request_change(self, key, value, previous) -> None:
        self.requests.append((key, value, previous))

    def flush_controls(self, items) -> None:
        for key, value, previous in items:
            self.request_change(key, value, previous)
