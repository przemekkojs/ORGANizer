"""Sostenuto in the MIDI driver: released keys keep sounding until the next
group of keys."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from organizer.models import KeyboardInput  # noqa: E402
from tests.test_keyboard_inputs import play, rig, sync  # noqa: E402, F401


def on(note, velocity=64):
    return [0x90, note, velocity]


def off(note):
    return [0x80, note, 0]


def _plain(rig, sostenuto=True):
    organ, midi = rig
    keyboard = organ.add_keyboard("Great", "Manual", "Keys")
    sync(midi)
    midi.sync_couplers_and_wait()
    if sostenuto:
        keyboard.sostenuto_on = True  # the app sends it with the couplers
        midi.driver.set_sostenuto({keyboard.channel})
    return organ, midi, keyboard.channel


def _listen(midi, action):
    heard = []
    remove = midi.driver.add_virtual_note_listener(
        lambda channel, note, state: heard.append((channel, note, state)))
    action()
    remove()
    return heard


def test_released_chord_holds_until_the_next_one(rig):
    _organ, midi, ch = _plain(rig)
    assert play(midi, "Keys", on(60), on(64), off(60), off(64)) == [
        (ch, 60, True), (ch, 64, True)]
    assert play(midi, "Keys", on(67)) == [
        (ch, 60, False), (ch, 64, False), (ch, 67, True)]


def test_group_grows_while_any_key_is_down(rig):
    _organ, midi, ch = _plain(rig)
    heard = play(midi, "Keys", on(48), on(60), off(60), on(62), off(62))
    assert heard == [(ch, 48, True), (ch, 60, True), (ch, 62, True)]


def test_same_note_again_in_a_new_group_restarts(rig):
    _organ, midi, ch = _plain(rig)
    play(midi, "Keys", on(60), off(60))
    assert play(midi, "Keys", on(60)) == [(ch, 60, False), (ch, 60, True)]
    assert play(midi, "Keys", off(60), on(62)) == [(ch, 60, False), (ch, 62, True)]


def test_turning_off_keeps_physical_keys(rig):
    _organ, midi, ch = _plain(rig)
    play(midi, "Keys", on(48), on(60), off(60))
    assert _listen(midi, lambda: midi.driver.set_sostenuto(())) == [(ch, 60, False)]
    assert play(midi, "Keys", off(48)) == [(ch, 48, False)]


def test_turned_on_with_keys_down_they_belong_to_the_group(rig):
    _organ, midi, ch = _plain(rig, sostenuto=False)
    play(midi, "Keys", on(60))
    midi.driver.set_sostenuto({ch})
    assert play(midi, "Keys", off(60)) == []


def test_couplers_and_transposer_apply_to_held_notes(rig):
    organ, midi, ch = _plain(rig)
    play(midi, "Keys", on(60), off(60))
    keyboard = organ.state.keyboards[0].object_id
    # Set in the model: with no host port a requested change stays pending.
    next(c for c in organ.state.couplers
         if c.route == (keyboard, keyboard, 12)).enabled = True
    assert _listen(midi, midi.sync_couplers_and_wait) == [(ch, 72, True)]
    assert sorted(_listen(midi, lambda: midi.driver.set_transpose(1))) == sorted([
        (ch, 60, False), (ch, 72, False), (ch, 61, True), (ch, 73, True)])


def test_split_key_holds_only_the_sostenuto_keyboard(rig):
    organ, midi = rig
    first = organ.add_keyboard("Great", "Manual", "Keys")
    second = organ.add_keyboard("Swell", "Manual", "Pads")
    organ.set_keyboard_inputs(second.object_id, [KeyboardInput("Keys", None, 48, 72)])
    organ.set_keyboard_inputs(first.object_id, [KeyboardInput("Keys", None, 48, 72)])
    sync(midi)
    midi.sync_couplers_and_wait()
    midi.driver.set_sostenuto({first.channel})
    play(midi, "Keys", on(60))
    assert play(midi, "Keys", off(60)) == [(second.channel, 60, False)]


def test_panic_forgets_held_notes(rig):
    _organ, midi, ch = _plain(rig)
    play(midi, "Keys", on(60), off(60))
    midi.driver.panic(release_holds=True)
    assert play(midi, "Keys", on(62)) == [(ch, 62, True)]
    assert _listen(midi, lambda: midi.driver.set_sostenuto(())) == []
