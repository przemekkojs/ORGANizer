"""Stage 4 import: several loops, the recorded tremulant and noise voices."""
import pytest

from tests.voicelib.realism_set import make_realism_set
from voicelib.archives.source import needed_files
from voicelib.organ.structure import build_structure
from voicelib.odf.reader import read_definition
from voicelib.importer import ImportChoices, run_import
from voicelib.library import Library
from voicelib.names import noise_keyboard, noise_kind, noise_pair_name
from voicelib.preview import build_preview
from voicelib.source import SampleSetSource
from voicelib.voicefile import dumps, load_voice
from voicelib.compass.targets import plan_extension


@pytest.mark.parametrize("name, expected", [
    ("Special: BlowerNoise", ("blower", False)),
    ("27 Noise: Blower", ("blower", False)),
    ("Special: DrawStop-On noise", ("stop", False)),
    ("Special: DrawStop-Off noise", ("stop", True)),
    ("087. Stop action noises Attack (close)", ("stop", False)),
    ("50.  Stop Action Release", ("stop", True)),
    ("41.  P Key Action Attack", ("key", False)),
    ("Special: Tracker 1.man.  KeyOff noise", ("key", True)),
    ("Special: TrackerPed_0 Key-On noise", ("key", False)),
    ("086. Noises (close)", ("mixed", False)),
    ("51.  Noises", ("mixed", False)),
    ("30 Noise: Tremulant Mechanism", (None, False)),
    ("31 Noise: Swell Box Shutters", (None, False)),
])
def test_noise_rank_kind(name, expected):
    assert noise_kind(name) == expected


@pytest.mark.parametrize("press, release", [
    ("49.  Stop Action Attack", "50.  Stop Action Release"),
    ("Special: DrawStop-On noise", "Special: DrawStop-Off noise"),
    ("Special: Tracker  Pedal  KeyOn noise", "Special: Tracker  Pedal  KeyOff noise"),
    ("Special: TrackerMan_1 Key-On noise", "Special: TrackerMan_1 Key-Off noise"),
    ("087. Stop action noises Attack (close)", "088. Stop action noises Release (close)"),
])
def test_press_and_release_ranks_have_one_pair_name(press, release):
    assert noise_pair_name(press) == noise_pair_name(release)


def test_pair_names_of_different_keyboards_differ():
    assert noise_pair_name("43.  I Key Action Attack") != noise_pair_name(
        "45.  II Key Action Attack")


_BOARDS = ((1, "1. Pedal"), (2, "2. Hauptwerk"), (3, "3. Schwellwerk"), (4, "4. Positiv"))


@pytest.mark.parametrize("name, keyboard", [
    ("089. P  Key action noises Attack (close)", 1),
    ("091. HW  Key action noises Attack (close)", 2),
    ("093. SW  Key action noises Attack (close)", 3),
    ("095. PO  Key action noises Attack (close)", 4),
    ("Special: TrackerPed_0 Key-On noise", 1),
    ("Special: Tracker  Pedal  KeyOn noise", 1),
    ("Special: TrackerMan_1 Key-On noise", 2),
    ("Special: Tracker 3.man.  KeyOn noise", 4),
    ("43.  I Key Action Attack", 2),
    ("47.  III Key Action Attack", 4),
    ("Special: BlowerNoise", None),
    ("49.  Stop Action Attack", None),
])
def test_keyboard_of_a_noise_rank(name, keyboard):
    assert noise_keyboard(name, _BOARDS) == keyboard


@pytest.fixture
def real(tmp_path):
    root = tmp_path / "set"
    definition = make_realism_set(root)
    return build_preview(SampleSetSource.installed(root), definition)


def _named(preview, name):
    return next(v for v in preview.voices if v.name == name)


def _import(preview, tmp_path, **options):
    library = Library(tmp_path / "library")
    chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    report = run_import(preview, ImportChoices(chosen, **options), library)
    voices = {r.name: library.load_voice(r.rel_path) for r in report.voices}
    return voices, library, report


def test_preview_offers_the_noise_ranks_as_voices(real):
    noises = {v.name: (v.noise_role, v.keyboard_id, v.selected)
              for v in real.voices if v.noise_role}
    assert noises == {
        "Key noise Pedal": ("key", 1, True),
        "Key noise I Manual": ("key", 2, True),
        "Stop noise": ("stop", 2, True),  # the first keyboard with stops
        "Blower": ("blower", 2, True),
    }
    assert all(v.stop_id < 0 for v in real.voices if v.noise_role)
    assert not _named(real, "Principal 8").noise_role


def test_key_noise_voice_has_press_and_release_per_key(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    pedal = voices["Key noise Pedal"]
    assert pedal.noise_role == "key" and [k.key for k in pedal.keys] == [36, 37]
    layer = pedal.keys[0].layers[0]
    assert layer.attack.file.endswith("r11/036.wav")
    # a release rank that waits with a blank loop sounds its release sample
    assert layer.release.file.endswith("r12/036-real.wav")
    manual = voices["Key noise I Manual"].keys[0].layers[0]
    assert manual.release.file.endswith("r14/036.wav")


def test_blower_is_the_blower_file_of_a_mixed_rank(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    blower = voices["Blower"]
    assert [k.key for k in blower.keys] == [37]
    layer = blower.keys[0].layers[0]
    assert layer.attack.file.endswith("Noises/Blower.wav") and layer.attack.loop == (100, 2001)


def test_loops_are_kept_beside_the_longest(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    attack = voices["Principal 8"].keys[0].layers[0].attack
    assert attack.loop == (1000, 4800)
    assert attack.loops == ((1000, 4800), (1200, 2400), (2400, 4000))


def test_at_most_the_eight_longest_loops(tmp_path):
    loops = [(100 + 10 * i, 4700 - 100 * i) for i in range(10)]
    definition = make_realism_set(tmp_path / "set", loops=loops)
    preview = build_preview(SampleSetSource.installed(tmp_path / "set"), definition)
    voices, _, _ = _import(preview, tmp_path)
    kept = voices["Principal 8"].keys[0].layers[0].attack.loops
    assert kept == tuple((a, b + 1) for a, b in loops[:8])


def test_one_loop_writes_no_loop_list(tmp_path):
    definition = make_realism_set(tmp_path / "set", loops=[(1000, 4799)])
    preview = build_preview(SampleSetSource.installed(tmp_path / "set"), definition)
    voices, _, _ = _import(preview, tmp_path)
    assert voices["Principal 8"].keys[0].layers[0].attack.loops == ()


def test_tremmed_rank_is_imported_beside_its_pipe(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    keys = {k.key: k.layers for k in voices["Principal 8"].keys}
    assert len(keys[36]) == 1
    tremmed = keys[36][0].tremmed
    assert tremmed.attack.file.endswith("r2/036.wav")
    assert tremmed.release.file.endswith("r2/036-rel.wav")
    assert tremmed.attack.loop == (1000, 4800) and len(tremmed.attack.loops) == 3
    assert keys[39][0].tremmed is None  # no recording of this key


def test_tremulant_recordings_can_be_left_out(real, tmp_path):
    with_bytes = real.ram_16_selected
    real.recompute_totals(tremmed=False)
    assert real.ram_16_selected < with_bytes
    voices, library, report = _import(real, tmp_path, tremmed=False)
    assert voices["Principal 8"].keys[0].layers[0].tremmed is None
    assert not list((library.root / report.folder).rglob("r2/*.wav"))


def test_voice_file_round_trip_keeps_the_new_fields(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    for voice in voices.values():
        assert load_voice(dumps(voice)) == voice


def test_noise_voices_get_no_compass_extension(real, tmp_path):
    voices, _, _ = _import(real, tmp_path)
    assert not plan_extension(voices["Key noise Pedal"]).keys


def test_an_archive_extracts_the_recordings_and_the_noises(tmp_path):
    definition = make_realism_set(tmp_path / "zipped")
    structure = build_structure(read_definition(definition))
    preview = build_preview(SampleSetSource.installed(tmp_path / "zipped"), definition)
    assert needed_files(structure, preview.perspective) == set(preview.wav_info)


def test_a_lost_tremulant_recording_is_reported_missing(real, tmp_path):
    voices, library, report = _import(real, tmp_path)
    ref = next(r for r in library.voices()[0] if r.name == "Principal 8")
    lost = voices["Principal 8"].keys[0].layers[0].tremmed.attack.file
    library.audio_path(ref.rel_path, lost).unlink()
    assert library.missing_audio(ref.rel_path) == [lost]
