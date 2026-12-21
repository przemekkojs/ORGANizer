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
    # 3' = 2.667th harmonic and 1 3/5' (5th) are not on the engine ladder; 2' and 1 1/3' are
    assert unsupported_ranks((3.0, 2.0, 1.6, 4 / 3)) == pytest.approx((2.667, 5.0), abs=0.001)


def test_layout_and_mismatch(tmp_path):
    (tmp_path / "ladder.txt").write_text("2\n1 1/3\n1\n2/3\n", encoding="utf-8")
    assert read_layout(tmp_path) == ("2", 4)
    assert ladder_mismatch(read_ladder(tmp_path)) is None
    (tmp_path / "ladder.txt").write_text("2 2/3\n2\n1 3/5\n1 1/3\n", encoding="utf-8")  # tierce: not playable
    assert "plays [3, 4, 6, 8]" in ladder_mismatch(read_ladder(tmp_path))


def test_refuses_without_ladder(tmp_path):
    (tmp_path / "mixture").mkdir()
    with pytest.raises(SystemExit) as exc:
        fit_mixture(tmp_path, trials=3, jobs=1, out=tmp_path / "o")
    assert "ladder.txt" in str(exc.value)


PERCEPTUAL_NOTES = [n for base in (48, 60, 72, 84) for n in (base, base + 1, base + 2)]


def write_mixture_set(tmp_path, notes, rank_fall=2.5):
    folder = tmp_path / "mixture"
    folder.mkdir()
    (folder / "ladder.txt").write_text("2\n1 1/3\n1\n2/3\n", encoding="utf-8")
    base = voicing.VOICINGS["mixture"]
    for midi in notes:
        f0 = 4.0 * 440.0 * 2.0 ** ((midi - 69) / 12.0)
        s = Sample("mixture", midi, None, RATE, np.zeros(1), slice(0, 1), slice(0, 1), f0, f0, ())
        with mixture_installed(mixture.MIX_TOP_HZ, rank_fall):
            x = render_window(s, base, 3.0, 0.0, clean=False)
        n = len(x)
        write_wav24(folder / f"{midi:03d}-x.wav", np.stack([x, x], axis=1), RATE, loops=((n // 3, n - n // 10),))


def test_perceptual_mixture_returns_mix_constants(tmp_path):
    load_native_or_skip()
    write_mixture_set(tmp_path, PERCEPTUAL_NOTES)
    fit = fit_mixture(tmp_path, trials=3, jobs=1, out=tmp_path / "o")
    assert 0.0 <= fit.rank_fall_db <= 3.0 and 2500.0 <= fit.mix_top_hz <= 10000.0
    assert fit.result.perceptual is not None and fit.result.mix == (fit.mix_top_hz, fit.rank_fall_db)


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
    fit = fit_mixture(tmp_path, trials=80, jobs=1, out=tmp_path / "o", metric="sc")
    assert abs(fit.rank_fall_db - 2.5) < 0.8
    assert np.mean(list(fit.result.train_sc.values())) < 0.15
