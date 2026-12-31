"""A key, through the driver and the sound service, into the real engine core."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from organizer.models.aux_registers import couple_key, stop_key  # noqa: E402
from organizer.services.sound_service import SoundService  # noqa: E402
from sound.core import SoundEngineCore  # noqa: E402
from sound.protocol import SectionChanged, UnisonNote  # noqa: E402
from sound.settings import SoundSettings, SoundSettingsStore  # noqa: E402
from tests.sound.fakes import MixerFactory  # noqa: E402
from tests.test_keyboard_inputs import rig, sync  # noqa: E402, F401
from tests.test_sound_service import FakeProcess, wait_for  # noqa: E402

KEY = ("floating", 257, 60)  # the Chamade 8'


@pytest.mark.parametrize("coupled, played, sounds", [
    ("II", "Pads", True),    # its own keyboard
    ("II", "Keys", False),   # II/I does not carry the floating stop to I
    ("all", "Keys", True),   # All keyboards
])
def test_a_floating_coupler_hears_only_its_own_keys(
        rig, tmp_path, coupled, played, sounds):
    organ, midi = rig
    organ.create_empty_profile("Section")
    organ.state.engine_mode = "synth"
    great = organ.add_keyboard("I", "Manual", "Keys")
    swell = organ.add_keyboard("II", "Manual", "Pads")
    sync(midi)
    midi.set_host_enabled(False)  # no Hauptwerk: a coupler applies at once
    organ.set_coupler(swell.object_id, great.object_id, 0, True)  # II/I
    assert wait_for(lambda: QApplication.processEvents() or any(
        c.source_id == swell.object_id and c.destination_id == great.object_id
        and c.octave_shift == 0 and c.sounds for c in organ.state.couplers))
    midi.sync_couplers_and_wait()

    store = SoundSettingsStore(tmp_path / "sound-engine.json")
    store.save(SoundSettings())
    processes = []

    def factory(settings):
        processes.append(FakeProcess(settings, True))
        return processes[-1]

    service = SoundService(organ, midi, store, process_factory=factory)
    try:
        service.start()
        processes[-1].started(service.settings.driver)
        service.poll()
        organ.set_aux_enabled(stop_key(257), True)
        organ.set_aux_enabled(couple_key(swell.object_id if coupled == "II" else "all"), True)
        service.sync()
        keys = next(d for d in midi.driver.devices if d.device_id == played)
        midi.driver.process_device_message(keys, [0x90, 60, 64])
        def notes():
            return processes[-1].messages(UnisonNote)

        assert wait_for(lambda: notes() and processes[-1].messages(SectionChanged))

        def heard():
            mixers = MixerFactory()
            core = SoundEngineCore(mixers)
            for message in list(processes[-1].sent):
                core.handle(message)
            core.flush_pending()
            return [key for key in mixers.mixer.sounding if key[1] >= 256]

        assert wait_for(lambda: heard() == ([KEY] if sounds else []))

        midi.driver.process_device_message(keys, [0x80, 60, 0])
        assert wait_for(lambda: any(not m.on for m in notes()))
        assert wait_for(lambda: heard() == [])
    finally:
        service.shutdown()
