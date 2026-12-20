"""A real installed set through the real loader and engine; skipped without Hauptwerk."""
import numpy as np
import pytest

from tests.sound.conftest import native  # noqa: F401
from tests.sound.fakes import FakeProbe
from tests.sound.test_sampler_end_to_end import BLOCK, SR, Rig
from tools.dev.voicelib_survey import DEFAULT_ROOT as ROOT
from sound.protocol import NoteEvent
from voicelib import (ImportChoices, Library, SampleSetSource, build_preview, run_import,
                      scan_installation)

pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(not ROOT.exists(), reason="no Hauptwerk installation")]


def test_polyphony_512_imports_loads_and_sounds(native, tmp_path):  # noqa: F811
    from types import SimpleNamespace

    source = SampleSetSource.installed(ROOT)
    found = [e for e in scan_installation(source)
             if e.path.name.startswith("PolyphonyTestingOrgan-For512MB")]
    if not found:
        pytest.skip("PolyphonyTestingOrgan-For512MB is not installed")
    preview = build_preview(source, found[0].path)
    library = Library(tmp_path / "library")
    chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    report = run_import(preview, ImportChoices(chosen), library)
    refs = {v.name: v for v in report.voices}
    names = tuple(refs)
    rig = Rig(native, SimpleNamespace(library=library, refs=refs), probe=FakeProbe(),
              voices=names)
    try:
        rig.sync()
        assert rig.pump(rig.loaded, timeout=120)
        assert rig.status().voices == ()
        rig.core.handle(NoteEvent(1, 60, True))
        audio = rig.render(0.5)
        assert np.isfinite(audio).all()
        assert np.abs(audio).max() > 1e-4
        stats = rig.engine.stats()
        assert stats.active >= len(names)
        assert BLOCK and SR
    finally:
        rig.close()
