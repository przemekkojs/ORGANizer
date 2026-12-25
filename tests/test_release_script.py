"""tools/release.ps1 against a throwaway repository: a bare `origin`, a fake
`py` launcher that logs its calls, and a tiny stand-in for ORGANizer.exe."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="PowerShell script")

ROOT = Path(__file__).resolve().parents[1]

_FAKE_PY = r'''
import os, shutil, sys
from pathlib import Path

call = " ".join(sys.argv[1:])
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(call + "\n")
if os.environ.get("FAKE_FAIL") and os.environ["FAKE_FAIL"] in call:
    sys.exit(1)
if "build_docs" in call:
    Path("docs/manual/en/version.tex").write_bytes(Path("organizer/__init__.py").read_bytes())
    Path("docs/manual/ORGANizer-Manual.pdf").write_bytes(b"manual " + Path("organizer/__init__.py").read_bytes())
if "build_app" in call:
    Path("dist/ORGANizer").mkdir(parents=True, exist_ok=True)
    shutil.copy(os.environ["FAKE_EXE"], "dist/ORGANizer/ORGANizer.exe")
'''


@pytest.fixture(scope="module")
def stand_in(tmp_path_factory):
    """An .exe that exits with the code in FAKE_EXIT."""
    exe = tmp_path_factory.mktemp("exe") / "stand_in.exe"
    source = ('public class P { public static int Main() { int c; int.TryParse('
              'System.Environment.GetEnvironmentVariable("FAKE_EXIT"), out c);'
              ' return c; } }')
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"Add-Type -TypeDefinition '{source}' -OutputAssembly '{exe}' "
         "-OutputType ConsoleApplication"], check=True, timeout=120)
    return exe


class Checkout:
    def __init__(self, tmp_path: Path, exe: Path) -> None:
        self.root = tmp_path / "work tree"
        self.origin = tmp_path / "origin.git"
        self.log = tmp_path / "calls.log"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "fake_py.py").write_text(_FAKE_PY, encoding="utf-8")
        (bin_dir / "py.cmd").write_text(
            f'@"{sys.executable}" "{bin_dir / "fake_py.py"}" %*\n')
        self.env = dict(os.environ, FAKE_LOG=str(self.log), FAKE_EXE=str(exe),
                        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        (self.root / "organizer").mkdir(parents=True)
        (self.root / "tools").mkdir()
        shutil.copy(ROOT / "tools" / "release.ps1", self.root / "tools")
        (self.root / "packaging").mkdir()
        shutil.copy(ROOT / "packaging" / "editions.toml", self.root / "packaging")
        (self.root / "organizer" / "__init__.py").write_bytes(b'__version__ = "0.1.0"\n')
        (self.root / "docs" / "manual").mkdir(parents=True)
        (self.root / "docs" / "manual" / "ORGANizer-Manual.pdf").write_bytes(b"old manual")
        (self.root / "docs" / "manual" / "en").mkdir()
        (self.root / "docs" / "manual" / "en" / "version.tex").write_bytes(b"old version")
        (self.root / ".gitignore").write_text("build/\ndist/\n")
        subprocess.run(["git", "init", "-q", "--bare", str(self.origin)], check=True)
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"),
                           ("core.autocrlf", "false")):
            self.git("config", key, value)
        self.git("remote", "add", "origin", str(self.origin))
        self.git("add", "-A")
        self.git("commit", "-qm", "start")
        self.git("push", "-q", "origin", "main")

    def git(self, *args, cwd=None) -> str:
        return subprocess.run(["git", *args], cwd=cwd or self.root, check=True,
                              capture_output=True, text=True).stdout.strip()

    def release(self, *args, **env):
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(self.root / "tools" / "release.ps1"), *args],
            env=dict(self.env, **env), capture_output=True, text=True, timeout=120)

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def builds(self) -> list[str]:
        """The arguments of each build_app call."""
        return [c.split("build_app.py", 1)[1].strip() for c in self.calls()
                if "build_app.py" in c]

    def version(self) -> str:
        return (self.root / "organizer" / "__init__.py").read_text().split('"')[1]

    def manual(self) -> bytes:
        return (self.root / "docs" / "manual" / "ORGANizer-Manual.pdf").read_bytes()

    def origin_tags(self) -> str:
        return self.git("tag", "-l", cwd=self.origin)

    def origin_subject(self) -> str:
        return self.git("log", "-1", "--format=%s", "main", cwd=self.origin)


@pytest.fixture
def checkout(tmp_path, stand_in):
    return Checkout(tmp_path, stand_in)


def test_release_builds_tests_checks_and_pushes_commit_and_tag(checkout):
    result = checkout.release("-Version", "0.2.0")
    assert result.returncode == 0, result.stdout + result.stderr
    calls = checkout.calls()
    assert all(call.startswith("-3.13 ") for call in calls)
    steps = ["build_docs", "build_engine", "-m pytest", "build_app", "make_mini_set"]
    package = ["build_app", "make_mini_set"]  # each edition is checked
    assert [next(s for s in steps if s in call) for call in calls] == [
        "build_docs", "build_engine", "-m pytest", *package * 3]
    assert checkout.builds() == ["--edition lite", "--edition standard", "--edition full"]
    assert checkout.version() == "0.2.0"
    assert checkout.origin_subject() == "release: 0.2.0"
    assert checkout.origin_tags() == "v0.2.0"
    released = checkout.git("show", "--name-only", "--format=", "main", cwd=checkout.origin)
    assert sorted(released.split()) == ["docs/manual/ORGANizer-Manual.pdf",
                                       "docs/manual/en/version.tex", "organizer/__init__.py"]
    assert checkout.git("status", "--porcelain") == ""


@pytest.mark.parametrize("env", [{"FAKE_FAIL": "build_docs"},
                                 {"FAKE_FAIL": "build_engine"},
                                 {"FAKE_FAIL": "pytest"},
                                 {"FAKE_FAIL": "build_app"},
                                 {"FAKE_EXIT": "1"}])
def test_a_failed_step_stops_and_publishes_nothing(checkout, env):
    result = checkout.release("-Version", "0.2.0", **env)
    assert result.returncode != 0
    if "FAKE_FAIL" in env:
        assert env["FAKE_FAIL"] in checkout.calls()[-1]
    assert checkout.version() == "0.1.0" and checkout.manual() == b"old manual"
    assert checkout.git("status", "--porcelain") == ""
    assert checkout.origin_subject() == "start" and checkout.origin_tags() == ""


def test_uncommitted_changes_are_refused_before_anything_runs(checkout):
    (checkout.root / "stray.txt").write_text("x")
    result = checkout.release("-Version", "0.2.0")
    assert result.returncode != 0 and checkout.calls() == []


def test_an_existing_tag_is_refused_before_anything_runs(checkout):
    checkout.git("tag", "v0.2.0")
    result = checkout.release("-Version", "0.2.0")
    assert result.returncode != 0 and checkout.calls() == []


def test_no_push_rehearses_without_commit_or_tag(checkout):
    result = checkout.release("-Version", "0.2.0", "-NoPush")
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(checkout.calls()) == 9  # manual, engine, tests, 3 x (package, check)
    assert checkout.version() == "0.1.0" and checkout.git("tag", "-l") == ""
    assert checkout.git("log", "-1", "--format=%s") == "start"


def test_releasing_the_current_version_tags_without_a_new_commit(checkout):
    result = checkout.release("-Version", "0.1.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert checkout.origin_subject() == "start" and checkout.origin_tags() == "v0.1.0"
    assert not [c for c in checkout.calls() if "build_docs" in c]


@pytest.mark.parametrize("flag", ["--no-test", "-NoTest"])
def test_no_test_skips_the_tests_and_publishes_nothing(checkout, flag):
    result = checkout.release("-Version", "0.2.0", flag)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = checkout.calls()
    assert len(calls) == 7 and not [c for c in calls if "pytest" in c]
    assert not [c for c in calls if "build_engine" in c]  # each package builds its own
    assert checkout.version() == "0.1.0" and checkout.git("tag", "-l") == ""
    assert checkout.origin_subject() == "start" and checkout.origin_tags() == ""


@pytest.mark.parametrize("flags", [("--no-test", "--force-push"),
                                   ("-NoTest", "-ForcePush")])
def test_force_push_publishes_an_untested_release(checkout, flags):
    result = checkout.release("-Version", "0.2.0", *flags)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not [c for c in checkout.calls() if "pytest" in c]
    assert checkout.origin_subject() == "release: 0.2.0"
    assert checkout.origin_tags() == "v0.2.0"


@pytest.mark.parametrize("args", [("--skip-tests",), ("--force-push", "-NoPush")])
def test_unknown_or_contradicting_flags_are_refused(checkout, args):
    result = checkout.release("-Version", "0.2.0", *args)
    assert result.returncode != 0 and checkout.calls() == []


def test_a_rehearsal_leaves_the_manual_as_it_was(checkout):
    result = checkout.release("-Version", "0.2.0", "-NoPush")
    assert result.returncode == 0, result.stdout + result.stderr
    assert checkout.manual() == b"old manual"
    assert checkout.git("status", "--porcelain") == ""


def test_one_edition_can_be_built_alone(checkout):
    result = checkout.release("-Version", "0.2.0", "-NoPush", "-NoTest", "-Edition", "lite")
    assert result.returncode == 0, result.stdout + result.stderr
    assert checkout.builds() == ["--edition lite"]
    assert "ORGANizer-0.2.0-lite-win64.zip" in result.stdout


@pytest.mark.parametrize("flags, expected", [
    (("-NoFit",), "--no-fit"),
    (("--no-fit",), "--no-fit"),
    (("-NoSynth", "--no-sampler"), "--no-synth --no-sampler"),
    (("--no-voice-params",), "--no-voice-params"),
    (("-MaxVoices", "8", "-MaxPolyphony", "64"), "--max-voices 8 --max-polyphony 64"),
])
def test_overrides_build_a_custom_package(checkout, flags, expected):
    result = checkout.release("-Version", "0.2.0", "-NoPush", "-NoTest",
                              "-Edition", "full", *flags)
    assert result.returncode == 0, result.stdout + result.stderr
    assert checkout.builds() == [f"--edition full {expected}"]
    assert "ORGANizer-0.2.0-full-custom-win64.zip" in result.stdout


@pytest.mark.parametrize("flags", [("-NoFit",), ("--no-fit",), ("-MaxVoices", "8"),
                                   ("-NoTest", "-ForcePush", "-NoSampler")])
def test_an_override_is_never_published(checkout, flags):
    result = checkout.release("-Version", "0.2.0", *flags)
    assert result.returncode != 0 and checkout.calls() == []
    assert "-NoPush" in result.stdout


def test_an_unknown_edition_is_refused_before_anything_runs(checkout):
    result = checkout.release("-Version", "0.2.0", "-NoPush", "-Edition", "nothing")
    assert result.returncode != 0 and checkout.calls() == []


def test_only_a_release_needs_the_main_branch(checkout):
    checkout.git("switch", "-qc", "side")
    result = checkout.release("-Version", "0.2.0")
    assert result.returncode != 0 and checkout.calls() == []
    result = checkout.release("-Version", "0.2.0", "-NoPush", "-NoTest")
    assert result.returncode == 0, result.stdout + result.stderr
