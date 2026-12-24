import pytest

from midi.switches import (
    DEFAULT_TYPE,
    SWITCH_TYPES,
    Debouncer,
    SwitchDecoder,
    SwitchEvent,
    decode_bytes,
    encode,
    interpret,
    program_change,
)


def ev(kind, number=10, value=127, channel=1, sysex=""):
    return SwitchEvent(kind, channel, number, value, sysex)


def test_types():
    assert SWITCH_TYPES == (
        "note", "cc", "nrpn", "momentary-note", "momentary-cc", "momentary-nrpn",
        "momentary-program", "momentary-sysex", "alternating-note", "alternating-cc",
        "toggle-program",
    )
    assert DEFAULT_TYPE == "note"


@pytest.mark.parametrize("switch_type,event,expected", [
    ("note", ev("note_on"), "on"), ("note", ev("note_on", value=0), "on"),
    ("note", ev("note_off"), "off"), ("note", ev("cc"), None),
    ("cc", ev("cc"), "on"), ("cc", ev("cc", value=0), "off"), ("cc", ev("cc", value=64), None),
    ("nrpn", ev("nrpn"), "on"), ("nrpn", ev("nrpn", value=0), "off"),
    ("momentary-note", ev("note_on", value=1), "toggle"),
    ("momentary-note", ev("note_on", value=0), None),
    ("momentary-note", ev("note_off"), None),
    ("momentary-cc", ev("cc"), "toggle"), ("momentary-cc", ev("cc", value=0), None),
    ("momentary-nrpn", ev("nrpn"), "toggle"), ("momentary-nrpn", ev("nrpn", value=0), None),
    ("momentary-program", ev("program", value=0), "toggle"),
    ("toggle-program", ev("program", value=0), "toggle"),
    ("alternating-note", ev("note_on"), "toggle"), ("alternating-note", ev("note_off", value=0), "toggle"),
    ("alternating-cc", ev("cc"), "toggle"), ("alternating-cc", ev("cc", value=0), "toggle"),
    ("alternating-cc", ev("cc", value=5), None),
])
def test_interpret(switch_type, event, expected):
    assert interpret(switch_type, 1, 10, "", event) == expected


def test_other_channel_or_number_is_ignored():
    assert interpret("cc", 2, 10, "", ev("cc")) is None
    assert interpret("cc", 1, 11, "", ev("cc")) is None


def test_sysex_matches_exactly():
    event = SwitchDecoder().feed([0xF0, 0x7D, 0x01, 0xF7])
    assert interpret("momentary-sysex", None, 0, "f0 7d 01 f7", event) == "toggle"
    assert interpret("momentary-sysex", None, 0, "f0 7d 02 f7", event) is None


@pytest.mark.parametrize("message,expected", [
    ([0x91, 60, 100], SwitchEvent("note_on", 2, 60, 100)),
    ([0x90, 60, 0], SwitchEvent("note_on", 1, 60, 0)),
    ([0x8F, 60, 64], SwitchEvent("note_off", 16, 60, 64)),
    ([0xB0, 20, 127], SwitchEvent("cc", 1, 20, 127)),
    ([0xC2, 9], SwitchEvent("program", 3, 9)),
    ([0xF0, 0x7D, 0xF7], SwitchEvent("sysex", None, 0, sysex="f0 7d f7")),
    ([0xE0, 0, 64], None),
    ([0xF8], None),
    ([0x90, 60], None),
    ([], None),
])
def test_feed(message, expected):
    assert SwitchDecoder().feed(message) == expected


def test_nrpn_is_assembled_per_decoder():
    first, second = SwitchDecoder(), SwitchDecoder()
    assert first.feed([0xB0, 99, 2]) is None
    assert second.feed([0xB0, 99, 7]) is None
    assert first.feed([0xB0, 98, 5]) is None
    assert first.feed([0xB0, 6, 127]) == SwitchEvent("nrpn", 1, 261, 127)


def test_nrpn_selection_is_per_channel():
    decoder = SwitchDecoder()
    decoder.feed([0xB0, 99, 2])
    decoder.feed([0xB0, 98, 5])
    assert decoder.feed([0xB1, 6, 127]) == SwitchEvent("cc", 2, 6, 127)


def test_cc_6_without_a_selection_is_a_plain_cc():
    assert SwitchDecoder().feed([0xB0, 6, 127]) == SwitchEvent("cc", 1, 6, 127)


def test_cc_38_after_an_nrpn_is_ignored():
    decoder = SwitchDecoder()
    assert decoder.feed([0xB0, 38, 1]) == SwitchEvent("cc", 1, 38, 1)
    decoder.feed([0xB0, 99, 2])
    decoder.feed([0xB0, 98, 5])
    decoder.feed([0xB0, 6, 127])
    assert decoder.feed([0xB0, 38, 1]) is None


@pytest.mark.parametrize("rpn_cc", [101, 100])
def test_an_rpn_selection_ends_the_nrpn_selection(rpn_cc):
    decoder = SwitchDecoder()
    decoder.feed([0xB0, 99, 2])
    decoder.feed([0xB0, 98, 5])
    decoder.feed([0xB0, rpn_cc, 0])
    assert decoder.feed([0xB0, 6, 127]) == SwitchEvent("cc", 1, 6, 127)


def test_decode_bytes_reads_a_whole_sequence():
    assert decode_bytes([0xB0, 99, 2, 0xB0, 98, 5, 0xB0, 6, 127]) == SwitchEvent("nrpn", 1, 261, 127)
    assert decode_bytes([0xC0, 5]) == SwitchEvent("program", 1, 5)
    assert decode_bytes([0xF0, 0x7D, 0x01, 0xF7]) == SwitchEvent("sysex", None, 0, sysex="f0 7d 01 f7")
    assert decode_bytes([]) is None


def test_encode():
    assert encode("cc", 2, 20, True) == [[0xB1, 20, 127]]
    assert encode("note", 1, 60, False) == [[0x80, 60, 0]]
    assert encode("nrpn", 1, 261, True) == [[0xB0, 99, 2], [0xB0, 98, 5], [0xB0, 6, 127]]
    assert program_change(3, 9) == [0xC2, 9]


def test_debouncer():
    now = [0.0]
    d = Debouncer(clock=lambda: now[0])
    assert d.accept("a") and not d.accept("a") and d.accept("b")
    now[0] = 0.11
    assert d.accept("a")
