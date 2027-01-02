"""``press_virtual_key``: an on-screen key goes the way of a device key."""
import pytest

from midi import MidiDriver
from midi.keyboard_options import KeyOptions


def _driver():
    driver = MidiDriver(config_path=None)
    sent = []
    driver.add_virtual_note_listener(lambda c, n, on: sent.append((c, n, on)))
    return driver, sent


def test_press_and_release_need_no_device():
    driver, sent = _driver()
    driver.press_virtual_key(3, 60, True)
    driver.press_virtual_key(3, 60, True)  # already down
    driver.press_virtual_key(3, 60, False)
    driver.press_virtual_key(3, 60, False)  # already up
    assert sent == [(3, 60, True), (3, 60, False)]


def test_options_transposer_and_couplers_apply():
    driver, sent = _driver()
    direct = []
    driver.add_direct_note_listener(lambda c, n, on: direct.append((c, n, on)))
    driver.set_key_options({1: KeyOptions(short_octave=True)})
    driver.set_keyboard_couplers([(1, 1, 0), (2, 1, 0)])
    driver.set_transpose(1)
    driver.press_virtual_key(1, 40, True)  # plays C, up a semitone
    assert sorted(sent) == [(1, 37, True), (2, 37, True)]
    assert direct == [(1, 37, True)]
    driver.press_virtual_key(1, 37, True)  # silent in a short octave
    assert len(sent) == 2
    driver.release_virtual_keys()
    assert sorted(sent[2:]) == [(1, 37, False), (2, 37, False)]
    assert direct[-1] == (1, 37, False)


def test_split_keyboard_note_arrives_unchanged():
    driver, sent = _driver()
    driver.set_keyboard_couplers([(1, 1, 0)])
    driver.press_virtual_key(1, 48, True)
    driver.press_virtual_key(1, 72, True)
    assert sent == [(1, 48, True), (1, 72, True)]


def test_sostenuto_keeps_a_released_virtual_key():
    driver, sent = _driver()
    driver.set_sostenuto((1,))
    driver.press_virtual_key(1, 60, True)
    driver.press_virtual_key(1, 60, False)
    assert sent == [(1, 60, True)]
    driver.set_sostenuto(())
    assert sent[-1] == (1, 60, False)


def test_release_virtual_keys_releases_all():
    driver, sent = _driver()
    for channel, note in ((1, 60), (1, 64), (2, 36)):
        driver.press_virtual_key(channel, note, True)
    driver.release_virtual_keys()
    assert sorted(m for m in sent if not m[2]) == [
        (1, 60, False), (1, 64, False), (2, 36, False)]


def test_bad_channel_and_note():
    driver, _sent = _driver()
    with pytest.raises(ValueError):
        driver.press_virtual_key(1, 128, True)
    with pytest.raises(Exception):
        driver.press_virtual_key(17, 60, True)


def test_panic_forgets_virtual_keys(tmp_path):
    from midi.communication_driver import MidiCommunicationDriver
    from tests.fakes import FakeRtMidi

    driver = MidiCommunicationDriver(
        config_path=tmp_path / "midi.json", rtmidi_module=FakeRtMidi())
    sent = []
    driver.add_virtual_note_listener(lambda c, n, on: sent.append(on))
    driver.press_virtual_key(1, 60, True)
    driver.panic(release_holds=True)
    driver.release_virtual_keys()  # nothing left
    driver.press_virtual_key(1, 60, True)  # and the key plays again
    assert sent == [True, True]
