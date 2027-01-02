# PyInstaller spec of the package of this system; run it through tools/build_app.py.
# ROOT is the sources it lies in: the repository or a staged copy of an edition.
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
APP = "ORGANizer"
ICON = str(ROOT / "organizer" / "ui" / "favicon.ico")

# Data keeps its path relative to the sources: the code finds it via __file__.
datas = [(str(ROOT / "organizer" / name), f"organizer/{name}")
         for name in ("themes", "styles", "assets")]
datas.append((ICON, "organizer/ui"))
TABLES = ROOT / "harmonizer" / "tables"
if TABLES.is_dir():     # only an edition with the harmonizer has it
    datas.append((str(TABLES), "harmonizer/tables"))
if sys.platform == "darwin":
    # Only the bundle is archived there; nothing may be added to it afterwards.
    datas.append((str(ROOT / "LICENSE"), "."))

SITE = ROOT / "native" / "organ_engine" / "build" / "site"
CAPABILITIES = runpy.run_path(str(ROOT / "edition" / "__init__.py"))


def present(module):
    """A module of these sources, or the engine when it is built."""
    if module == "organ_engine":
        return SITE.is_dir()
    path = ROOT.joinpath(*module.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


# Imported by name or only inside a child process.
HIDDEN = ["organ_engine", "sound.process", "voicelib.worker_session",
          "voicelib.compass.extend", "sound.fit.fitter", "harmonizer.session"]
EXCLUDES = ["pytest", "optuna", "matplotlib", "librosa", "scipy", "tkinter"]
if not CAPABILITIES["sound"]():
    EXCLUDES += ["numpy", "sounddevice", "organ_engine"]


def linux_portaudio():
    """The system's PortAudio file: the Linux `sounddevice` wheel has none."""
    for line in subprocess.check_output(["ldconfig", "-p"], text=True).splitlines():
        name, _, path = line.partition(" => ")
        if name.split()[:1] == ["libportaudio.so.2"] and path:
            return path.strip()
    raise SystemExit("PortAudio not found; install the libportaudio2 package.")


BINARIES, HOOKS = [], []
if sys.platform == "linux" and CAPABILITIES["sound"]():
    BINARIES.append((linux_portaudio(), "."))
    HOOKS.append(str(ROOT / "packaging" / "rthook_portaudio.py"))

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT), *([str(SITE)] if SITE.is_dir() else [])],
    datas=datas,
    binaries=BINARIES,
    runtime_hooks=HOOKS,
    hiddenimports=[name for name in HIDDEN if present(name)],
    excludes=EXCLUDES,
)
if sys.platform == "linux":
    # The system's ALSA knows where this distribution keeps its sound plugins.
    analysis.binaries = [entry for entry in analysis.binaries
                         if Path(entry[0]).name != "libasound.so.2"]
exe = EXE(PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True,
          name=APP, console=False, icon=ICON, upx=False)
collected = COLLECT(exe, analysis.binaries, analysis.datas, name=APP, upx=False)
if sys.platform == "darwin":
    # PyInstaller converts the .ico with Pillow.
    BUNDLE(collected, name=f"{APP}.app", icon=ICON,
           bundle_identifier="io.github.przemekkojs.organizer",
           info_plist={"NSHighResolutionCapable": True})
shutil.copy(ROOT / "LICENSE", Path(DISTPATH) / APP / "LICENSE")
