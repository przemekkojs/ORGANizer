class FakeMidiIn:
    def __init__(self, owner):
        self.owner = owner
        self.callback = None
        self.opened_port = None
        self.virtual_name = None
        self.open = False

    def get_ports(self):
        return list(self.owner.input_ports)

    def ignore_types(self, **kwargs):
        self.ignored_types = kwargs

    def open_port(self, port):
        self.opened_port = port
        self.open = True

    def open_virtual_port(self, name):
        if not self.owner.virtual_supported:
            raise RuntimeError("virtual ports unavailable")
        self.virtual_name = name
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
        self.virtual_name = None
        self.sent = []
        self.open = False
        owner.outputs.append(self)

    def get_ports(self):
        return list(self.owner.output_ports)

    def open_port(self, port):
        self.opened_port = port
        self.open = True

    def open_virtual_port(self, name):
        if not self.owner.virtual_supported:
            raise RuntimeError("virtual ports unavailable")
        self.virtual_name = name
        self.open = True

    def send_message(self, message):
        self.sent.append(list(message))

    def is_port_open(self):
        return self.open

    def close_port(self):
        self.open = False


class FakeRtMidi:
    def __init__(self, input_ports=(), output_ports=None, virtual_supported=True):
        self.input_ports = list(input_ports)
        self.output_ports = list(output_ports if output_ports is not None else input_ports)
        self.virtual_supported = virtual_supported
        self.outputs = []
        self.inputs = []

    def MidiIn(self):
        instance = FakeMidiIn(self)
        self.inputs.append(instance)
        return instance

    def MidiOut(self):
        return FakeMidiOut(self)
