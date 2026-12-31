"""The notes that reach a keyboard at unison: what plays the Floating Division
and the accessories."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from midi.recorder import Player, load  # noqa: E402
from organizer.models import midi_control_id  # noqa: E402
from organizer.models.aux_registers import accessory_key, couple_key, stop_key  # noqa: E402
from organizer.services.midi_recording import MidiRecording  # noqa: E402
from tests.test_keyboard_inputs import rig, sync  # noqa: E402, F401
from tests.test_recorder import Clock  # noqa: E402

OWN = [(1, 1, 0), (2, 2, 0)]  # (destination, source, semitones) on I and II


def on(note):
    return [0x90, note, 64]


def off(note):
    return [0x80, note, 0]


def _two_manuals(rig, routes=None):
    organ, midi = rig
    organ.add_keyboard("Great", "Manual", "Keys")  # channel 1
    organ.add_keyboard("Swell", "Manual", "Pads")  # channel 2
    sync(midi)
    midi.sync_couplers_and_wait()
    midi.driver.set_keyboard_couplers(OWN if routes is None else routes)
    return organ, midi


def heard_from(midi, action):
    heard = []
    remove = midi.driver.add_unison_note_listener(
        lambda channel, note, state: heard.append((channel, note, state)))
    action()
    remove()
    return heard


def play(midi, device_id, *messages):
    device = next(d for d in midi.driver.devices if d.device_id == device_id)

    def send():
        for message in messages:
            midi.driver.process_device_message(device, message)

    return heard_from(midi, send)


def test_own_keys_are_reported(rig):
    _organ, midi = _two_manuals(rig)
    assert play(midi, "Keys", on(60), off(60)) == [(1, 60, True), (1, 60, False)]


def test_an_octave_coupler_adds_nothing(rig):
    _organ, midi = _two_manuals(rig, OWN + [(1, 1, 12)])
    assert play(midi, "Keys", on(60), off(60)) == [(1, 60, True), (1, 60, False)]


def test_a_unison_coupler_adds_the_other_keyboard(rig):
    _organ, midi = _two_manuals(rig, OWN + [(2, 1, 0)])
    assert play(midi, "Keys", on(60)) == [(1, 60, True), (2, 60, True)]


def test_without_its_own_unison_a_keyboard_reports_only_the_coupled_one(rig):
    _organ, midi = _two_manuals(rig, [(2, 2, 0), (2, 1, 0)])
    assert play(midi, "Keys", on(60)) == [(2, 60, True)]


def test_a_bass_coupler_counts_as_unison(rig):
    _organ, midi = _two_manuals(rig, OWN + [(2, 1, 0, "bass")])
    assert play(midi, "Keys", on(60)) == [(1, 60, True), (2, 60, True)]
    assert play(midi, "Keys", on(48)) == [
        (2, 60, False), (1, 48, True), (2, 48, True)]


def test_two_keys_hold_a_note_until_both_are_released(rig):
    _organ, midi = _two_manuals(rig, OWN + [(2, 1, 0)])
    play(midi, "Keys", on(60))
    assert play(midi, "Pads", on(60)) == []
    assert play(midi, "Keys", off(60)) == [(1, 60, False)]
    assert play(midi, "Pads", off(60)) == [(2, 60, False)]


def test_removing_a_coupler_while_held_reports_the_off(rig):
    _organ, midi = _two_manuals(rig, OWN + [(2, 1, 0)])
    play(midi, "Keys", on(60))
    assert heard_from(midi, lambda: midi.driver.set_keyboard_couplers(OWN)) == [
        (2, 60, False)]


def test_the_transposer_shifts_the_reported_note(rig):
    _organ, midi = _two_manuals(rig)
    midi.driver.set_transpose(2)
    assert play(midi, "Keys", on(60)) == [(1, 62, True)]
    assert heard_from(midi, lambda: midi.driver.set_transpose(0)) == [
        (1, 62, False), (1, 60, True)]


def test_sostenuto_holds_and_strikes_again(rig):
    _organ, midi = _two_manuals(rig)
    midi.driver.set_sostenuto({1})
    assert play(midi, "Keys", on(60), off(60)) == [(1, 60, True)]
    assert play(midi, "Keys", on(60)) == [(1, 60, False), (1, 60, True)]
    play(midi, "Keys", off(60))
    assert heard_from(midi, lambda: midi.driver.set_sostenuto(())) == [(1, 60, False)]


def test_an_unplugged_device_releases_its_notes(rig):
    _organ, midi = _two_manuals(rig)
    play(midi, "Keys", on(60))
    assert heard_from(midi, lambda: midi.driver.unregister_device("Keys")) == [
        (1, 60, False)]


def test_panic_forgets_the_held_notes(rig):
    _organ, midi = _two_manuals(rig)
    play(midi, "Keys", on(60))
    assert heard_from(midi, lambda: midi.driver.panic(release_holds=True)) == [
        (1, 60, False)]
    assert play(midi, "Keys", on(60)) == [(1, 60, True)]


def test_stopping_playback_releases_the_unison_notes():
    clock, sent = Clock(), []
    player = Player(sent.append, clock)
    player.start([(0.0, [0xA0, 60, 127]), (9.0, [0xA0, 60, 0])])
    player.tick()
    player.stop()
    assert sent == [[0xA0, 60, 127], [0xA0, 60, 0]]


def test_a_take_replays_the_unison_notes_and_sends_none_out(rig, tmp_path, monkeypatch):
    organ, midi = _two_manuals(rig, OWN + [(2, 1, 0)])
    session = MidiRecording(organ, midi)
    session.clock = clock = Clock()
    session.start_recording()
    device = next(d for d in midi.driver.devices if d.device_id == "Keys")

    def take():
        for message in (on(60), [0xA0, 60, 127], off(60), on(64)):
            clock.now += 0.1
            midi.driver.process_device_message(device, message)

    recorded = heard_from(midi, take)
    path = tmp_path / "take.mid"
    session.stop_recording(path)
    events = [message for _, message in load(path)]
    # Aftertouch from the keyboard is not recorded: 0xA0 means a unison note.
    notes = [m for m in events if m[0] & 0xF0 == 0xA0 and m[1] == 60]
    assert [m for m in notes if m[2] in (0, 127)] == [
        [0xA0, 60, 127], [0xA1, 60, 127], [0xA0, 60, 0], [0xA1, 60, 0]]
    # The keys of I itself (126 on, 1 off) are told apart: II only hears them
    # through the coupler.
    assert [m for m in notes if m[2] not in (0, 127)] == [
        [0xA0, 60, 126], [0xA0, 60, 1]]

    midi.driver.set_keyboard_couplers(OWN)  # the take, not the organ, decides
    sent = []
    monkeypatch.setattr(midi.driver, "_send_virtual_message", sent.append)
    replayed = heard_from(
        midi, lambda: [session.play_message(message) for message in events])
    # The key still down at the end is closed by the take.
    assert replayed[:len(recorded)] == recorded
    assert replayed[len(recorded):] == [(1, 64, False), (2, 64, False)]
    assert not [m for m in sent if m[0] & 0xF0 == 0xA0]


def test_a_take_carries_the_sections_switches(rig, tmp_path):
    organ, midi = _two_manuals(rig)
    organ.add_keyboard("Pedal", "Pedal", "Keys")
    great, _swell, pedal = organ.state.keyboards
    keys = {stop_key(257), couple_key(great.object_id),
            accessory_key("glocken", great.object_id),
            accessory_key("orage", pedal.object_id)}
    for key in keys:
        organ.set_aux_enabled(key, True)
    recording = MidiRecording(organ, midi)
    recording.start_recording()
    recording.stop_recording(tmp_path / "take.mid")
    for key in keys:
        organ.set_aux_enabled(key, False)

    heard = {}
    recording.register_played.connect(lambda control, on: heard.update({control: on}))
    for _time, message in load(tmp_path / "take.mid"):
        recording.play_message(message)
    assert {control for control, on in heard.items() if on} >= {
        midi_control_id("aux", key) for key in keys}


def test_direct_notes_are_a_keyboards_own_keys_only(rig):
    _organ, midi = _two_manuals(rig, OWN + [(2, 1, 0)])  # a key on I reaches II
    heard = []
    midi.driver.add_direct_note_listener(
        lambda channel, note, state: heard.append((channel, note, state)))
    unison = play(midi, "Keys", on(60), off(60))
    assert (2, 60, True) in unison  # the coupler reaches II
    assert heard == [(1, 60, True), (1, 60, False)]
