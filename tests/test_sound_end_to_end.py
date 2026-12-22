"""End to end: keyboard MIDI -> driver tap -> SoundService -> engine core -> audio.

In-process: a real ``OrganService`` model, a real ``MidiCommunicationDriver``
on the rtmidi fakes, and a fake engine channel that hands every message the
service sends to a real ``SoundEngineCore`` + ``NativeMixer`` + Rust engine
(skipped without a build). No audio device and no child process; audio is
checked by FFT peaks.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import queue  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from midi import MidiCommunicationDriver, MidiDevice  # noqa: E402
from midi.messages import ControlKey  # noqa: E402
from organizer.models.voice_types import VoiceType  # noqa: E402
from organizer.services.organ_service import OrganService  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from sound.core import DEFAULT_SAMPLE_RATE, SoundEngineCore  # noqa: E402
from sound.native_mixer import NativeMixer  # noqa: E402
from sound.protocol import NoteEvent, Ready, StreamStatus  # noqa: E402
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402
from tests.fakes import FakeRtMidi  # noqa: E402
from tests.sound.conftest import load_native_or_skip  # noqa: E402

INPUT = "ORGANizer-Input 1"
OUTPUT = "ORGANizer-Output 2"
NOTE = 60
C4 = 440.0 * 2.0 ** ((NOTE - 69) / 12.0)  # 261.63 Hz: 8' at note 60
QUINT = 3.0 * C4  # 2 2/3'
FLUTE_4 = 2.0 * C4  # 4'
RATE = DEFAULT_SAMPLE_RATE
FRAMES = RATE  # 1 s buffer: 1 Hz FFT bins


def wait_for(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class CoreChannel:
    """Fake engine process: app -> engine messages are queued for the core."""

    def __init__(self, core):
        self.core = core
        self.inbox: queue.SimpleQueue = queue.SimpleQueue()
        self.outbox = [StreamStatus(True, None, "shared"), Ready()]
        self.handled: list = []
        self.alive = True

    def send(self, msg):  # sender thread
        self.inbox.put(msg)

    def pump(self):
        """Apply everything sent so far to the core (test thread)."""
        while True:
            try:
                msg = self.inbox.get_nowait()
            except queue.Empty:
                return
            self.core.handle(msg)
            self.handled.append(msg)

    def poll(self):
        return bool(self.outbox)

    def recv(self):
        return self.outbox.pop(0)

    def is_alive(self):
        return self.alive

    def join(self, timeout=None):
        pass

    def terminate(self):
        self.alive = False

    def close(self):
        self.alive = False

    def notes(self):
        return [m for m in self.handled if isinstance(m, NoteEvent)]


@pytest.fixture
def native():
    return load_native_or_skip()


class Rig:
    def __init__(self, tmp_path, native):
        QApplication.instance() or QApplication([])
        self.organ = OrganService(tmp_path / "organizer.json")
        self.organ.create_empty_profile("Sound")
        self.great = self.organ.add_keyboard("Great", "Manual", "great", 1)
        self.swell = self.organ.add_keyboard("Swell", "Manual", "swell", 2)
        self.principal = self.organ.add_voice(
            self.great.object_id, "Principal 8'", VoiceType.FLUTE, "8")
        self.quint = self.organ.add_voice(
            self.great.object_id, "Quinte 2 2/3'", VoiceType.FLUTE, "2 2/3")
        self.flute = self.organ.add_voice(
            self.swell.object_id, "Flute 4'", VoiceType.FLUTE, "4")
        for voice in (self.principal, self.quint):
            self.organ.set_voice_enabled(voice.voice_id, True)
        assert self.principal.is_enabled and self.quint.is_enabled

        ports = [INPUT, OUTPUT, "Great", "Swell"]
        self.rtmidi = FakeRtMidi(ports, ports)
        self.driver = MidiCommunicationDriver(
            config_path=tmp_path / "midi.json", rtmidi_module=self.rtmidi)
        self.driver.register_device(
            MidiDevice("Great", "great", rtmidi_module=self.rtmidi),
            channel=self.great.channel)
        self.driver.register_device(
            MidiDevice("Swell", "swell", rtmidi_module=self.rtmidi),
            channel=self.swell.channel)

        self.engine = native.Engine(RATE, 256, seed=1)
        self.core = SoundEngineCore(
            lambda rate, poly: NativeMixer(self.engine, rate, poly))
        self.channel = CoreChannel(self.core)
        store = SoundSettingsStore(tmp_path / "sound-engine.json")
        store.save(SoundSettings())
        self.service = SoundService(
            self.organ, SimpleNamespace(driver=self.driver), store,
            process_factory=lambda settings: self.channel)

        self.driver.start()
        self.service.start()
        self.service.poll()  # Ready -> FullSync
        assert self.service.status == "running"
        self.settle()

    def close(self):
        self.service.shutdown()
        self.driver.stop()
        self.engine.close()

    def settle(self, delay=0.05):
        """Let the MIDI input and sender threads drain, then feed the core."""
        time.sleep(delay)
        self.channel.pump()

    def play(self, port, on=True, note=NOTE):
        status = 0x90 if on else 0x80
        self.rtmidi.fire_port(port, [status, note, 100 if on else 0])
        expected = len(self.channel.notes()) + 1
        assert wait_for(lambda: (self.channel.pump(), len(self.channel.notes()))[1]
                        >= expected)

    def sync(self):
        self.service.poll()  # the 30 ms poll: incremental sync
        self.settle()

    def render(self, frames):
        out = np.zeros((frames, 2), np.float32)
        self.engine.render(out)
        return out

    def spectrum(self):
        # Past the attack and the synth release tails (about 1 s to -80 dB).
        self.render(2 * RATE)
        audio = np.array(self.render(FRAMES)[:, 0], dtype=np.float64)
        return np.abs(np.fft.rfft(audio * np.hanning(audio.size))) / audio.size

    @staticmethod
    def peak(spectrum, frequency):
        bin_ = int(round(frequency * FRAMES / RATE))
        return float(spectrum[bin_ - 2:bin_ + 3].max())


@pytest.fixture
def rig(tmp_path, native):
    r = Rig(tmp_path, native)
    yield r
    r.close()


def test_key_sounds_both_drawn_voices_at_their_footage(rig):
    assert rig.peak(rig.spectrum(), C4) < 1e-6  # silent before the key
    rig.play("Great")
    assert rig.channel.notes() == [NoteEvent(rig.great.channel, NOTE, True)]
    s = rig.spectrum()
    floor = float(np.median(s))
    assert rig.peak(s, C4) > 100 * floor
    assert rig.peak(s, QUINT) > 100 * floor
    # 3 x C4 is the Quinte's own pitch, far above the Principal's 3rd harmonic.
    # (Same note, same place: the two voices share one stereo position.)
    rig.organ.set_voice_enabled(rig.quint.voice_id, False)
    rig.sync()
    assert rig.peak(s, QUINT) > 3 * rig.peak(rig.spectrum(), QUINT)

    rig.play("Great", on=False)
    assert rig.peak(rig.spectrum(), C4) < 1e-6


def test_synth_pipes_are_placed_within_the_stereo_field(rig):
    # Synth pipes are placed slightly off centre (plan 7), so L and R differ;
    # the placement stays moderate and both channels carry sound.
    rig.play("Great")
    out = rig.render(RATE // 2)[RATE // 10:]
    assert np.abs(out).max() > 0.01
    left, right = float(np.sqrt(np.mean(out[:, 0] ** 2))), float(np.sqrt(np.mean(out[:, 1] ** 2)))
    assert 0.25 < left / right < 4.0


def test_toggling_a_voice_off_removes_its_peak(rig):
    rig.play("Great")
    with_quint = rig.spectrum()

    rig.organ.set_voice_enabled(rig.quint.voice_id, False)
    rig.sync()
    without_quint = rig.spectrum()
    assert rig.peak(without_quint, C4) == pytest.approx(rig.peak(with_quint, C4), rel=0.05)
    # Only the Principal's weak 3rd harmonic is left at 3 x C4.
    assert rig.peak(without_quint, QUINT) < 0.5 * rig.peak(without_quint, C4)
    assert rig.peak(with_quint, QUINT) > 3 * rig.peak(without_quint, QUINT)

    rig.organ.set_voice_enabled(rig.quint.voice_id, True)
    rig.organ.set_voice_enabled(rig.principal.voice_id, False)
    rig.sync()
    only_quint = rig.spectrum()
    assert rig.peak(only_quint, C4) < 1e-3 * rig.peak(only_quint, QUINT)


def test_new_voice_reaches_the_mirror_after_sync(rig):
    rig.organ.set_voice_enabled(rig.principal.voice_id, False)
    rig.organ.set_voice_enabled(rig.quint.voice_id, False)
    rig.sync()
    octave = rig.organ.add_voice(
        rig.great.object_id, "Octave 4'", VoiceType.FLUTE, "4")
    rig.organ.set_voice_enabled(octave.voice_id, True)
    assert octave.voice_id not in rig.core._voices
    rig.play("Great")
    assert rig.peak(rig.spectrum(), FLUTE_4) < 1e-6  # not mirrored yet

    rig.sync()
    assert octave.voice_id in rig.core._voices
    s = rig.spectrum()
    assert int(np.argmax(s)) == pytest.approx(FLUTE_4, abs=2)


def test_channel_coupler_sounds_the_coupled_keyboards_voices(rig):
    rig.organ.set_voice_enabled(rig.principal.voice_id, False)
    rig.organ.set_voice_enabled(rig.quint.voice_id, False)
    rig.organ.set_voice_enabled(rig.flute.voice_id, True)
    rig.sync()

    rig.play("Great")  # uncoupled: the Swell flute stays silent
    rig.play("Great", on=False)
    assert rig.peak(rig.spectrum(), FLUTE_4) < 1e-6

    # Coupler Swell/Great: playing Great also plays on Swell.
    rig.driver.set_channel_couplers([("swell", "great", 0)])
    rig.play("Great")
    rig.settle()
    assert NoteEvent(rig.swell.channel, NOTE, True) in rig.channel.notes()
    s = rig.spectrum()
    assert int(np.argmax(s)) == pytest.approx(FLUTE_4, abs=2)
    assert rig.peak(s, FLUTE_4) > 100 * float(np.median(s))


def test_control_note_on_keyboard_channel_does_not_sound(rig):
    # A host-confirmed General on Great's channel goes out on the virtual port
    # but never through the keyboard tap.
    general = ControlKey("note", rig.great.channel, NOTE)
    rig.driver.set_control_confirmers(
        lambda key: {"host"} if key == general else set())
    (out,) = rig.rtmidi.outputs_opened_on(OUTPUT)
    rig.driver.request_change(general, 1, 0)
    assert wait_for(lambda: [0x90 | (rig.great.channel - 1), NOTE, 100] in out.sent)
    rig.settle(0.1)
    assert rig.channel.notes() == []
    assert rig.peak(rig.spectrum(), C4) < 1e-6
