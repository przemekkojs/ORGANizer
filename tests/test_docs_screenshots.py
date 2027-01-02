"""tools/dev/docs_screenshots.py, run as the owner would run it (offscreen)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABS = ("instrument", "keyboards", "registers", "swells", "crescendo", "generals",
        "combinations", "engine", "harmonizer", "console", "about", "concert",
        "registers-voices", "voice-parameters", "second-console")


def test_screenshots_cover_every_tab_and_stay_in_their_own_home(tmp_path):
    home = tmp_path / "real home"
    home.mkdir()
    out = tmp_path / "out dir"
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home),
               QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [sys.executable, "tools/dev/docs_screenshots.py", "--out", str(out)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    assert {p.stem for p in out.glob("*.png")} == set(TABS)
    assert list(home.iterdir()) == []  # the caller's home is never written
