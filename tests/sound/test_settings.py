from pathlib import Path

from sound.settings import SoundSettings, SoundSettingsStore, default_settings_path


def test_defaults_when_missing(tmp_path):
    assert SoundSettingsStore(tmp_path / "x.json").load() == SoundSettings()


def test_round_trip_creates_parent(tmp_path):
    store = SoundSettingsStore(tmp_path / "sub" / "s.json")
    s = SoundSettings(enabled=False, device="Dev", buffer_size=256,
                      sample_rate=44100, max_polyphony=64, master_volume=0.5)
    store.save(s)
    assert store.load() == s
    assert [p.name for p in (tmp_path / "sub").iterdir()] == ["s.json"]


def test_corrupt_gives_defaults(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("{not json", encoding="utf-8")
    assert SoundSettingsStore(p).load() == SoundSettings()
    p.write_text("[1]", encoding="utf-8")
    assert SoundSettingsStore(p).load() == SoundSettings()


def test_clamping(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"buffer_size": 99999, "sample_rate": 12345, '
                 '"max_polyphony": 1, "master_volume": 5}', encoding="utf-8")
    s = SoundSettingsStore(p).load()
    assert s.buffer_size == 4096
    assert s.sample_rate == 48000
    assert s.max_polyphony == 8
    assert s.master_volume == 1.0
    p.write_text('{"buffer_size": 1, "master_volume": -1}', encoding="utf-8")
    s = SoundSettingsStore(p).load()
    assert s.buffer_size == 64 and s.master_volume == 0.0


def test_unknown_keys_and_bad_types_ignored(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"foo": 1, "enabled": "yes", "buffer_size": "x", "device": 3}',
                 encoding="utf-8")
    assert SoundSettingsStore(p).load() == SoundSettings()


def test_default_path():
    assert default_settings_path() == Path.home() / ".organizer" / "sound-engine.json"


def test_bool_in_int_field_keeps_default(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"buffer_size": true, "max_polyphony": false}', encoding="utf-8")
    assert SoundSettingsStore(p).load() == SoundSettings()


def test_huge_integers_keep_defaults(tmp_path):
    # math.isfinite raises OverflowError for ints beyond float range.
    p = tmp_path / "s.json"
    huge = "9" * 400
    for key in ("buffer_size", "sample_rate", "max_polyphony", "master_volume"):
        p.write_text('{"%s": %s}' % (key, huge), encoding="utf-8")
        assert SoundSettingsStore(p).load() == SoundSettings()


def test_non_finite_values_keep_defaults(tmp_path):
    p = tmp_path / "s.json"
    for key in ("buffer_size", "sample_rate", "max_polyphony", "master_volume"):
        for bad in ("NaN", "Infinity", "-Infinity", "1e999"):
            p.write_text('{"%s": %s}' % (key, bad), encoding="utf-8")
            assert SoundSettingsStore(p).load() == SoundSettings()
