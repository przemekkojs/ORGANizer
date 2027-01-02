"""Keyboard options in the driver: before couplers, no stuck notes."""
import pytest

from midi import MidiDevice
from midi.communication_driver import MidiCommunicationDriver
from midi.keyboard_options import KeyOptions
from tests.fakes import FakeRtMidi


@pytest.fixture(params=[True, False], ids=["couplers", "plain"])
def rig(tmp_path, request):
    rtmidi = FakeRtMidi(["keys"], ["keys"])
    driver = MidiCommunicationDriver(None, rtmidi_module=rtmidi)
    driver.register_device(MidiDevice("keys", "keys", rtmidi_module=rtmidi), channel=1)
    if request.param:
        driver.set_keyboard_couplers([(1, 1, 0)])
    events = []
    driver.add_virtual_note_listener(lambda c, n, on: events.append((n, on)))
    return driver, events


def play(driver, note, on=True):
    driver.process_device_message("keys", [0x90 if on else 0x80, note, 100 if on else 0])


def test_short_octave(rig):
    driver, events = rig
    driver.set_key_options({1: KeyOptions(short_octave=True)})
    play(driver, 40)
    play(driver, 40, on=False)
    play(driver, 37)
    play(driver, 37, on=False)
    assert events == [(36, True), (36, False)]


def test_change_while_held_leaves_nothing_hanging(rig):
    driver, events = rig
    play(driver, 40)
    driver.set_key_options({1: KeyOptions(short_octave=True)})
    assert events[1:] == [(40, False), (36, True)]
    driver.set_key_options({1: KeyOptions(low=48)})  # now silent
    assert events[-1] == (36, False)
    driver.set_key_options({})
    assert events[-1] == (40, True)
    play(driver, 40, on=False)
    assert events[-1] == (40, False)
    assert driver._note_holds.held_keys() == ()


def test_transposer_works_on_the_mapped_note(tmp_path, rig):
    driver, events = rig
    driver.set_key_options({1: KeyOptions(short_octave=True)})
    driver.set_transpose(2)
    play(driver, 40)
    assert events == [(38, True)]
