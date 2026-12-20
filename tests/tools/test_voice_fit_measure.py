import csv
from pathlib import Path

import numpy as np
import pytest

from tools.voice_fit.__main__ import main
from tools.voice_fit.measure import energy_above, mixture_ratios, measure_type
from tools.voice_fit.samples import load_sample
from voicelib.wav import write_wav24

RATE = 48000


def write(path, parts, seconds=2.0):
    t = np.arange(int(seconds * RATE)) / RATE
    x = sum(a * np.sin(2 * np.pi * f * t) for f, a in parts)
    write_wav24(path, np.stack([x, x], axis=1), RATE, loops=((10000, int(seconds * RATE) - 5000),))


def test_csv_values(tmp_path):
    folder = tmp_path / "samples" / "principal"
    folder.mkdir(parents=True)
    f0 = 261.63
    write(folder / "060-c.wav", [(f0, 0.3), (2 * f0, 0.15), (3 * f0, 0.075)])
    csv_path = measure_type(tmp_path / "samples", "principal", tmp_path / "out")
    rows = list(csv.DictReader(open(csv_path)))
    assert len(rows) == 1 and len([k for k in rows[0] if k.startswith("h")]) == 32
    assert float(rows[0]["h1"]) == pytest.approx(0.0, abs=0.5)
    assert float(rows[0]["h2"]) == pytest.approx(-6.02, abs=0.5)
    assert float(rows[0]["h3"]) == pytest.approx(-12.04, abs=0.5)
    assert float(rows[0]["h10"]) < -60


def test_energy_above_h32_reported():
    t = np.arange(RATE) / RATE
    x = np.sin(2 * np.pi * 65.0 * t) + 0.1 * np.sin(2 * np.pi * 3000.0 * t)
    assert energy_above(x, RATE, 65.0) > -30
    assert energy_above(np.sin(2 * np.pi * 65.0 * t), RATE, 65.0) < -60


def test_mixture_ratios(tmp_path):
    f = 400.0
    write(tmp_path / "060-c.wav", [(f, 0.2), (1.5 * f, 0.15), (2 * f, 0.1), (3 * f, 0.1)])
    s = load_sample(tmp_path / "060-c.wav", "mixture")
    assert mixture_ratios(s) == pytest.approx([1.0, 1.5, 2.0, 3.0], abs=0.01)


def test_rejected_sample_is_listed(tmp_path):
    folder = tmp_path / "samples" / "reed"
    folder.mkdir(parents=True)
    t = np.arange(RATE // 50) / RATE
    x = 0.3 * np.sin(2 * np.pi * 261.63 * t)
    write_wav24(folder / "060-c.wav", np.stack([x, x], axis=1), RATE, loops=((100, 160),))
    rows = list(csv.DictReader(open(measure_type(tmp_path / "samples", "reed", tmp_path / "out"))))
    assert "REJECTED" in rows[0]["warnings"]


def test_cli_measure_writes_files(tmp_path):
    folder = tmp_path / "samples" / "reed"
    folder.mkdir(parents=True)
    write(folder / "060-c.wav", [(261.63, 0.3), (523.26, 0.1)])
    assert main(["measure", "--type", "reed", "--samples", str(tmp_path / "samples"), "--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "reed-harmonics.csv").exists()
    assert (tmp_path / "out" / "reed-harmonics.png").stat().st_size > 1000
