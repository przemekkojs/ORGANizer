"""Text checks of .github/workflows/release.yml (no YAML library needed)."""
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"


@pytest.mark.parametrize("needed", [
    'tags: ["v*"]', "workflow_dispatch", "windows-latest", "macos-15",
    "ubuntu-22.04", "--edition full", "ORGANIZER_SELF_TEST_NO_AUDIO", "--draft",
    "--clobber", "__version__",
    # python-rtmidi 1.5.8 has ready wheels only up to 3.12.
    'python-version: "3.12"'])
def test_release_workflow_has(needed):
    assert needed in WORKFLOW.read_text(encoding="utf-8")


@pytest.mark.parametrize("needed", [
    "windows-11-arm", "ubuntu-22.04-arm", "debian:12", "setup-args=--vsenv", "debian:13", "libqxcb.so", "QT_QPA_PLATFORM=xcb",
    "cargo test --release", "0x4000", "if: ${{ !cancelled() }}", "libwayland-cursor0 libwayland-egl1", "needs: [build, debian]",
    "continue-on-error: ${{ matrix.os == 'windows-11-arm' }}"])
def test_release_workflow_covers_arm_and_debian(needed):
    assert needed in WORKFLOW.read_text(encoding="utf-8")
