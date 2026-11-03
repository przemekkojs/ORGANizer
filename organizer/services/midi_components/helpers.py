from midi import MidiDevice, MidiDeviceInfo
from midi.constants import NOTE_OFF, NOTE_ON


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


def matches_scan(message: list[int], message_kind: str) -> bool:
    if message_kind == "any":
        return bool(message)
    if len(message) < 3:
        return False
    status = message[0] & 0xF0
    if message_kind == "cc":
        return status == 0xB0
    if message_kind == "note":
        return (
            status in {NOTE_ON, NOTE_OFF}
            and 0 <= message[0] & 0x0F <= 15
            and 0 <= message[1] <= 127
            and 0 <= message[2] <= 127
        )
    return False
