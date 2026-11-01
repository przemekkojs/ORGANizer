class MidiException(Exception):
    pass

class DeviceConnectionError(MidiException):
    pass


class InvalidChannelAssignment(MidiException, ValueError):
    pass


class MissingDeviceError(MidiException, LookupError):
    pass


class RoutingError(MidiException):
    pass


class ConfigurationError(MidiException):
    pass


class VirtualMidiPortError(MidiException):
    pass