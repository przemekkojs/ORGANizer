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
        loopback = self.owner.loopbacks.get(self._port_name())
        if loopback is not None:
            for port in self.owner.inputs_opened_on(loopback):
                port.fire(message)

    def _port_name(self):
        if self.opened_port is None or self.opened_port >= len(self.owner.output_ports):
            return None
        return self.owner.output_ports[self.opened_port]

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
        # output port name -> input port name: messages sent there come back
        # (a simulated Hauptwerk mirroring ORGANizer-Output on ORGANizer-Input).
        self.loopbacks = {}

    def mirror_host(self):
        self.loopbacks["ORGANizer-Output"] = "ORGANizer-Input"
        return self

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
        self.unconfirmed: list[tuple[object, int, set]] = []
        self.resolver = lambda key: set()
        self.on_apply = self.on_timeout = self.on_external = None
        self.on_error = None

    def set_control_confirmers(self, resolver) -> None:
        self.resolver = resolver

    def set_press_interceptor(self, interceptor) -> None:
        self.press_interceptor = interceptor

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

    def send_unconfirmed(self, key, value, confirmers) -> None:
        self.unconfirmed.append((key, value, set(confirmers)))

    def flush_controls(self, items) -> None:
        for key, value, previous in items:
            self.request_change(key, value, previous)


def wait_until(predicate, timeout: float = 2.0) -> bool:
    """Process Qt events until ``predicate()`` is true (engine threads deliver
    their callbacks through queued signals)."""
    import time

    from PySide6.QtCore import QCoreApplication

    qt_app()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.002)
    QCoreApplication.processEvents()
    return bool(predicate())


def qt_app():
    """A QApplication (never a bare QCoreApplication, which would break the
    widget tests that run later in the same process)."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])
