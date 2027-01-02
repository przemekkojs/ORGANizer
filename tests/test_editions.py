import pytest

import edition
from tools import editions
from tools.editions import Edition, load, override, write_package


def test_source_tree_is_full():
    assert (edition.SYNTH, edition.SAMPLER, edition.VOICE_PARAMS, edition.FIT) == (True,) * 4
    assert (edition.MAX_VOICES, edition.MAX_POLYPHONY) == (256, 16384)
    assert edition.NAME == "full"
    assert edition.sound() and edition.library()


@pytest.mark.parametrize("synth, sampler, fit, sound, library", [
    (True, False, False, True, False),
    (False, True, False, True, True),
    (True, False, True, True, True),
    (False, False, False, False, False),
])
def test_derived_capabilities_read_the_current_values(monkeypatch, synth, sampler, fit,
                                                      sound, library):
    monkeypatch.setattr(edition, "SYNTH", synth)
    monkeypatch.setattr(edition, "SAMPLER", sampler)
    monkeypatch.setattr(edition, "FIT", fit)
    assert (edition.sound(), edition.library()) == (sound, library)


def test_file_holds_the_three_editions():
    defs = load()
    assert list(defs) == ["lite", "standard", "full"]
    assert defs["lite"] == Edition("lite", synth=True, sampler=False, voice_params=False,
                                   fit=False, harmonizer=False, max_voices=32, max_polyphony=256)
    assert defs["standard"] == Edition("standard", synth=True, sampler=True, voice_params=True,
                                       fit=False, harmonizer=False, max_voices=128,
                                       max_polyphony=2048)
    assert defs["full"] == Edition("full", synth=True, sampler=True, voice_params=True,
                                   fit=True, harmonizer=True, max_voices=256,
                                   max_polyphony=16384)


def _toml(tmp_path, **values):
    table = dict(synth=True, sampler=True, voice_params=True, fit=True, harmonizer=True,
                 max_voices=256, max_polyphony=16384)
    table.update(values)
    lines = ["[full]"] + [f"{key} = {str(value).lower() if isinstance(value, bool) else value}"
                          for key, value in table.items() if value is not None]
    path = tmp_path / "editions.toml"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


@pytest.mark.parametrize("values", [
    {"synth": False},
    {"voice_params": False},
    {"max_voices": 257}, {"max_voices": 0},
    {"max_polyphony": 16385}, {"max_polyphony": 0},
    {"sampler": None},
    {"colour": 1},
    {"sampler": '"yes"'},
    {"max_voices": True},
])
def test_broken_definition_is_refused(tmp_path, values):
    with pytest.raises(ValueError):
        load(_toml(tmp_path, **values))


def test_override_cascades():
    full = load()["full"]
    cut = override(full, no_synth=True)
    assert (cut.synth, cut.voice_params, cut.fit, cut.sampler, cut.custom) == (
        False, False, False, True, True)
    assert override(full, no_voice_params=True).fit is False
    assert override(full, no_sampler=True).fit is True
    assert override(full, max_voices=10, max_polyphony=20).max_polyphony == 20
    assert override(full).custom is False


def test_override_of_an_absent_feature_changes_nothing():
    lite = load()["lite"]
    assert override(lite, no_sampler=True, no_fit=True, max_voices=32) == lite


def test_override_refuses_a_bad_limit():
    with pytest.raises(ValueError):
        override(load()["full"], max_voices=257)


@pytest.mark.parametrize("name", ["lite", "standard", "full"])
def test_written_package_matches(tmp_path, name):
    wanted = load()[name]
    write_package(wanted, tmp_path)
    code = (tmp_path / "edition" / "__init__.py").read_text(encoding="utf-8")
    values: dict = {}
    exec(compile(code, "edition", "exec"), values)
    assert (values["NAME"], values["SYNTH"], values["SAMPLER"], values["VOICE_PARAMS"],
            values["FIT"], values["MAX_VOICES"], values["MAX_POLYPHONY"]) == (
        wanted.name, wanted.synth, wanted.sampler, wanted.voice_params, wanted.fit,
        wanted.max_voices, wanted.max_polyphony)
    assert values["sound"]() is (wanted.synth or wanted.sampler)
    assert values["library"]() is (wanted.sampler or wanted.fit)


def test_the_definition_file_is_in_packaging():
    assert editions.EDITIONS_FILE.name == "editions.toml"
    assert editions.EDITIONS_FILE.parent.name == "packaging"
