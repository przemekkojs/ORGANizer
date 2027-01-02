"""Accompaniment keys in the MIDI driver: extra notes that behave as held keys."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from midi.device import MidiDeviceInfo  # noqa: E402
from tests.test_keyboard_inputs import play, rig, sync  # noqa: E402, F401

PRESS = lambda note: [0x90, note, 64]  # noqa: E731
LIFT = lambda note: [0x80, note, 0]  # noqa: E731


def _organ(rig, answer=None):
    organ, midi = rig
    solo = organ.add_keyboard("Solo", "Manual", "Keys")
    chords = organ.add_keyboard("Chords", "Manual", "Pads")
    midi._infos["Foot"] = MidiDeviceInfo(
        device_id="Foot", name="Foot", input_name="Pads", output_name=None,
        input_port=None, output_port=None)
    bass = organ.add_keyboard("Pedal", "Pedal", "Foot")
    sync(midi)
    midi.sync_couplers_and_wait()
    calls = []

    def accompanist(note, on):
        calls.append((note, on))
        if answer is not None:
            return answer(note, on)
        if not on:
            return set()
        return {(chords.channel, note - 5), (chords.channel, 60), (bass.channel, 36)}

    midi.driver.set_accompanist(solo.channel, accompanist)
    return organ, midi, (solo.channel, chords.channel, bass.channel), calls


def _listen(midi, action):
    heard = []
    remove = midi.driver.add_virtual_note_listener(
        lambda *note: heard.append(note))
    action()
    remove()
    return heard


def test_chord_follows_the_solo_key(rig):
    _organ_, midi, (solo, chords, bass), calls = _organ(rig)
    heard = play(midi, "Keys", PRESS(72))
    assert heard[0] == (solo, 72, True)
    assert set(heard[1:]) == {(chords, 67, True), (chords, 60, True), (bass, 36, True)}
    assert calls == [(72, True)]
    heard = play(midi, "Keys", LIFT(72))
    assert set(heard) == {(solo, 72, False), (chords, 67, False),
                          (chords, 60, False), (bass, 36, False)}


def test_common_notes_are_tied(rig):
    _o, midi, (_solo, chords, bass), _calls = _organ(rig)
    play(midi, "Keys", PRESS(72))
    heard = play(midi, "Keys", PRESS(74))
    assert (chords, 60, True) not in heard and (chords, 60, False) not in heard
    assert (bass, 36, False) not in heard
    assert (chords, 67, False) in heard and (chords, 69, True) in heard


def test_keys_of_the_organist_and_the_accompaniment_are_counted(rig):
    _o, midi, (_solo, chords, _bass), _calls = _organ(rig)
    play(midi, "Pads", PRESS(60))
    play(midi, "Keys", PRESS(72))
    assert (chords, 60, False) not in play(midi, "Keys", LIFT(72))
    assert play(midi, "Pads", LIFT(60)) == [(chords, 60, False)]
    play(midi, "Keys", PRESS(72))
    play(midi, "Pads", PRESS(60))
    assert play(midi, "Pads", LIFT(60)) == []


def test_only_the_solo_channel_is_read(rig):
    _o, midi, _channels, calls = _organ(rig)
    play(midi, "Pads", PRESS(50))
    assert calls == []


def test_couplers_apply_to_the_accompaniment(rig):
    organ, midi, (solo, chords, bass), calls = _organ(rig)
    keyboards = {k.channel: k.object_id for k in organ.state.keyboards}
    # Chords is coupled down to the pedal.
    coupler = next(c for c in organ.state.couplers if c.key[:3] == (
        keyboards[bass], keyboards[chords], 0))
    coupler.enabled = True
    midi.sync_couplers_and_wait()
    assert (bass, 67, True) in play(midi, "Keys", PRESS(72))
    assert calls == [(72, True)]


def test_transposer_moves_melody_and_chord_once(rig):
    _o, midi, (solo, chords, bass), calls = _organ(rig)
    play(midi, "Keys", PRESS(72))
    moved = _listen(midi, lambda: midi.driver.set_transpose(2))
    assert {(solo, 74, True), (chords, 69, True), (chords, 62, True),
            (bass, 38, True)} <= set(moved)
    assert calls == [(72, True)]
    assert (chords, 76 - 5 + 2, True) in play(midi, "Keys", PRESS(76))


def test_removing_the_device_or_the_accompanist_releases_everything(rig):
    _o, midi, (_solo, chords, bass), calls = _organ(rig)
    play(midi, "Keys", PRESS(72))
    heard = _listen(midi, lambda: midi.driver.unregister_device("Keys"))
    assert {(chords, 67, False), (chords, 60, False), (bass, 36, False)} <= set(heard)
    assert calls[-1] == (None, False)


def test_switching_the_accompanist_off_releases_its_notes(rig):
    _o, midi, (solo, chords, bass), _calls = _organ(rig)
    play(midi, "Keys", PRESS(72))
    heard = _listen(midi, lambda: midi.driver.set_accompanist(None, None))
    assert set(heard) == {(chords, 67, False), (chords, 60, False), (bass, 36, False)}


def test_a_failing_accompanist_leaves_the_melody(rig):
    def boom(_note, _on):
        raise RuntimeError("no chord")

    _o, midi, (solo, _chords, _bass), _calls = _organ(rig, answer=boom)
    assert play(midi, "Keys", PRESS(72), LIFT(72), PRESS(74)) == [
        (solo, 72, True), (solo, 72, False), (solo, 74, True)]


def test_the_melody_is_sent_before_the_chord_is_computed(rig):
    heard = []

    def slow(_note, _on):
        slow.before = list(heard)
        return set()

    _o, midi, (solo, _chords, _bass), _calls = _organ(rig, answer=slow)
    remove = midi.driver.add_virtual_note_listener(lambda *n: heard.append(n))
    device = next(d for d in midi.driver.devices if d.device_id == "Keys")
    midi.driver.process_device_message(device, PRESS(72))
    remove()
    assert slow.before == [(solo, 72, True)]
