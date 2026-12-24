from midi import MidiDevice, MidiDeviceInfo
from midi.constants import NOTE_OFF, NOTE_ON
from midi.switches import (
    OFF_VALUE,
    ON_VALUE,
    SwitchDecoder,
    decode_bytes,
    encode,
)

# Sent before a program change; the program change is the switch.
_BANK_SELECT_CCS = (0, 32)

_DETECTED_NAMES = {
    "note_on": "note",
    "note_off": "note",
    "cc": "CC",
    "nrpn": "NRPN",
    "program": "program change",
    "sysex": "SysEx",
}


def make_device(info: MidiDeviceInfo) -> MidiDevice:
    return MidiDevice(
        info.name,
        info.device_id,
        input_name=info.input_name,
        output_name=info.output_name,
        input_port=info.input_port,
        output_port=info.output_port,
        input_id=info.input_id,
        output_id=info.output_id,
        input_enabled=info.input_name is not None,
        output_enabled=info.output_name is not None,
    )


def matches_scan(
    message: list[int],
    message_kind: str,
    decoder: SwitchDecoder | None = None,
    ignored_ccs: set[int] | None = None,
) -> list[int] | None:
    """What a scan of ``message_kind`` reports for ``message``, else None.

    ``"switch"`` needs the ``decoder`` and ``ignored_ccs`` of the endpoint the
    message came from (the set starts with the CCs of its pedals and gains
    every CC seen to send a value in between); a completed NRPN is reported as
    its three CC messages."""
    if message_kind == "switch":
        return _switch_match(
            message,
            decoder or SwitchDecoder(),
            set() if ignored_ccs is None else ignored_ccs,
        )
    if message_kind == "any":
        return message if message else None
    if len(message) < 3:
        return None
    status = message[0] & 0xF0
    if message_kind == "cc":
        return message if status == 0xB0 else None
    if message_kind == "note on":
        # A key press only: a release must not answer the next question.
        return message if status == NOTE_ON and message[2] > 0 else None
    if message_kind == "note":
        matched = (
            status in {NOTE_ON, NOTE_OFF}
            and 0 <= message[0] & 0x0F <= 15
            and 0 <= message[1] <= 127
            and 0 <= message[2] <= 127
        )
        return message if matched else None
    return None


def _switch_match(
    message: list[int], decoder: SwitchDecoder, ignored_ccs: set[int]
) -> list[int] | None:
    """A press or a value a switch type reads: note on, CC 127 or 0, NRPN,
    program change or SysEx."""
    event = decoder.feed(message)
    if event is None or event.kind == "note_off":
        return None
    if event.kind == "note_on" and event.value == 0:
        return None
    if event.kind == "cc":
        if event.value not in (ON_VALUE, OFF_VALUE):
            ignored_ccs.add(event.number)  # a pedal or knob, not a switch
            return None
        if event.number in ignored_ccs or event.number in _BANK_SELECT_CCS:
            return None
    if event.kind == "nrpn":
        if event.value not in (ON_VALUE, OFF_VALUE):
            return None
        parts = encode("nrpn", event.channel, event.number, True)
        parts[-1][2] = event.value
        return [byte for part in parts for byte in part]
    return message


def detected_name(message: list[int]) -> str:
    """"note", "CC", "NRPN", "program change" or "SysEx" of a scan result."""
    event = decode_bytes(message)
    return "message" if event is None else _DETECTED_NAMES[event.kind]
