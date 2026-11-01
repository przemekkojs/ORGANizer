from midi.device import MidiDevice


def _device_id(device: MidiDevice | str) -> str:
    return device.device_id if isinstance(device, MidiDevice) else device


class MidiRoute:
    def __init__(
        self,
        source: MidiDevice | str,
        destination: MidiDevice | str,
        enabled: bool = True,
        bidirectional: bool = False,
        octave_shift: int = 0,
    ) -> None:
        if (
            not isinstance(octave_shift, int)
            or isinstance(octave_shift, bool)
            or not -127 <= octave_shift <= 127
        ):
            raise ValueError("An octave shift must be an integer from -127 to 127")
        self._source = source
        self._destination = destination
        self._enabled = bool(enabled)
        self._bidirectional = bool(bidirectional)
        self._octave_shift = octave_shift

    @property
    def source(self) -> MidiDevice | str:
        return self._source

    @property
    def destination(self) -> MidiDevice | str:
        return self._destination

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def bidirectional(self) -> bool:
        return self._bidirectional

    @property
    def octave_shift(self) -> int:
        return self._octave_shift

    @property
    def source_id(self) -> str:
        return _device_id(self.source)

    @property
    def destination_id(self) -> str:
        return _device_id(self.destination)

    def _set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def _set_bidirectional(self, bidirectional: bool) -> None:
        self._bidirectional = bool(bidirectional)
