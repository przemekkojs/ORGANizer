"""Checks against an installed Hauptwerk folder (read-only); skipped without one.

The expected numbers are the Reference table of plan 3. Reading a set's sample
headers takes minutes on a cold disk; each set is previewed once per run.
"""
from functools import cache

import pytest

from tools.dev.voicelib_survey import DEFAULT_ROOT as ROOT
from voicelib import (ImportChoices, Library, SampleSetSource, build_preview, run_import,
                      scan_installation)

pytestmark = [pytest.mark.skipif(not ROOT.exists(), reason="no Hauptwerk installation"),
              pytest.mark.slow]


def _source():
    return SampleSetSource.installed(ROOT)


@cache
def _preview(name):
    found = [e for e in scan_installation(_source()) if e.path.name.startswith(name)]
    if not found:
        pytest.skip(f"{name} is not installed")
    return build_preview(_source(), found[0].path)


# RAM: attacks trimmed at the loop end (measured), not whole attack files.
# (all releases, only the release of the longest hold)
@pytest.mark.parametrize("name,stops,ram16_gib,single_gib", [
    ("Caen", 55, 13.23, 7.49), ("Erfurt", 57, 10.62, 5.03),
    ("St. Maximin, Surround Extended", 51, 6.94, 4.11),
    ("St. Maximin, Surround Original", 43, 6.49, 3.83), ("Cracov", 40, 8.92, 5.20),
    ("Lipiny", 25, 4.71, 2.57), ("Szczecinek", 35, 4.45, 2.79)])
def test_real_set_preview(name, stops, ram16_gib, single_gib):
    preview = _preview(name)
    assert sum(not v.noise for v in preview.voices) == stops
    assert preview.ram_16_selected / 1024 ** 3 == pytest.approx(ram16_gib, rel=0.07)
    preview.recompute_totals(multiple_releases=False)
    assert preview.ram_16_selected / 1024 ** 3 == pytest.approx(single_gib, rel=0.07)
    preview.recompute_totals()  # the preview is cached for other tests


def test_st_maximin_uses_its_temperament_file():
    tuning = _preview("St. Maximin, Surround Extended").tuning
    assert tuning.source == "file"
    assert tuning.a4_hz == pytest.approx(390.0, abs=0.5)


def test_erfurt_tuning_from_definition():
    tuning = _preview("Erfurt").tuning
    assert tuning.source == "definition"
    assert tuning.a4_hz == pytest.approx(434.96, abs=0.5)


def test_st_annes_reports_hbw():
    preview = _preview("StAnnesMoseley")
    assert preview.voices
    assert all(not v.selected and v.layer_count == 0 for v in preview.voices)
    assert any(p.code == "unsupported-audio" for v in preview.voices for p in v.problems)


def test_polyphony_512_imports(tmp_path):
    preview = _preview("PolyphonyTestingOrgan-For512MB")
    chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    library = Library(tmp_path / "library")
    report = run_import(preview, ImportChoices(chosen), library)
    assert len(report.voices) == 2
    for voice in report.voices:
        assert library.missing_audio(voice.rel_path) == []
