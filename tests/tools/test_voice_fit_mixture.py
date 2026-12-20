import numpy as np
import pytest

from sound.synth import mixture, voicing
from tests.sound.conftest import load_native_or_skip
from tools.voice_fit.mixture_fit import fit_mixture, ladder_mismatch, read_ladder, read_layout, unsupported_ranks
from tools.voice_fit.render import mixture_installed, render_window
from tools.voice_fit.samples import Sample
from voicelib.wav import write_wav24

RATE = 48000
NOTES = (48, 52, 56, 60, 64, 68, 72, 76, 84)


def test_reads_ladder(tmp_path):
    (tmp_path / "ladder.txt").write_text("# my mixture\n3\n2\n1 3/5\n\n1.333\n", encoding="utf-8")
    assert read_ladder(tmp_path) == pytest.approx((3.0, 2.0, 1.6, 1.333))
    assert read_ladder(tmp_path / "nowhere") is None


def test_unsupported_ranks():
    # 3' = 2.667th harmonic is not on the engine ladder; 2', 1 3/5' (5th) and 1 1/3' are
    assert unsupported_ranks((3.0, 2.0, 1.6, 4 / 3)) == pytest.approx((2.667,), abs=0.001)


def test_layout_and_mismatch(tmp_path):
    (tmp_path / "ladder.txt").write_text("2 2/3\n2\n1 3/5\n1 1/3\n1\n2/3\n", encoding="utf-8")
    assert read_layout(tmp_path) == ("2 2/3", 6)
    assert ladder_mismatch(read_ladder(tmp_path)) is None
    (tmp_path / "ladder.txt").write_text("2 2/3\n2\n1 1/3\n1\n2/3\n", encoding="utf-8")  # no tierce
    assert "plays [3, 4, 5, 6, 8]" in ladder_mismatch(read_ladder(tmp_path))


def test_refuses_without_ladder(tmp_path):
    (tmp_path / "mixture").mkdir()
    with pytest.raises(SystemExit) as exc:
        fit_mixture(tmp_path, trials=3, jobs=1, out=tmp_path / "o")
    assert "ladder.txt" in str(exc.value)


@pytest.mark.slow
def test_fit_recovers_rank_fall(tmp_path):
    load_native_or_skip()
    folder = tmp_path / "mixture"
    folder.mkdir()
    (folder / "ladder.txt").write_text("2\n1 1/3\n1\n2/3\n", encoding="utf-8")
    base = voicing.VOICINGS["mixture"]
    for midi in NOTES:
        f0 = 4.0 * 440.0 * 2.0 ** ((midi - 69) / 12.0)
        s = Sample("mixture", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        with mixture_installed(mixture.MIX_TOP_HZ, 2.5):
            x = render_window(s, base, 2.0, 0.0)
        n = len(x)
        write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((n // 3, n - n // 10),))
    fit = fit_mixture(tmp_path, trials=80, jobs=1, out=tmp_path / "o")
    assert abs(fit.rank_fall_db - 2.5) < 0.8
    assert np.mean(list(fit.result.train_sc.values())) < 0.15
