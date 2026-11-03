import pytest

from midi.messages import ControlKey, decode, encode_cc, encode_note


def test_note_on_is_always_on():
    assert decode([0x90, 60, 100]) == (ControlKey("note", 1, 60), 1)
    assert decode([0x90, 60, 127]) == (ControlKey("note", 1, 60), 1)


def test_note_off_is_always_off():
    assert decode([0x80, 60, 0]) == (ControlKey("note", 1, 60), 0)
    assert decode([0x80, 60, 127]) == (ControlKey("note", 1, 60), 0)


def test_note_on_velocity_zero_is_still_on():
    assert decode([0x93, 5, 0]) == (ControlKey("note", 4, 5), 1)


@pytest.mark.parametrize("channel", range(1, 17))
def test_encode_roundtrip_for_channels_1_to_16(channel):
    on = encode_note(channel, 40, True)
    off = encode_note(channel, 40, False)
    assert on == [0x90 | (channel - 1), 40, 100]
    assert off == [0x80 | (channel - 1), 40, 0]
    assert decode(on) == (ControlKey("note", channel, 40), 1)
    assert decode(off) == (ControlKey("note", channel, 40), 0)


def test_cc_roundtrip():
    msg = encode_cc(3, 7, 99)
    assert msg == [0xB2, 7, 99]
    assert decode(msg) == (ControlKey("cc", 3, 7), 99)


def test_decode_ignores_sysex_and_truncated():
    assert decode([0xF0, 1, 2, 0xF7]) is None
    assert decode([0x90, 5]) is None
    assert decode([]) is None
    assert decode([0xC0, 5, 0]) is None
