# PyInstaller spec of the Windows package; run it through tools/build_app.py.
# ROOT is the sources it lies in: the repository or a staged copy of an edition.
import runpy
import shutil
from pathlib import Path

ROOT = Path(SPECPATH).parent
APP = "ORGANizer"
ICON = str(ROOT / "organizer" / "ui" / "favicon.ico")

# Data keeps its path relative to the sources: the code finds it via __file__.
datas = [(str(ROOT / "organizer" / name), f"organizer/{name}")
         for name in ("themes", "styles", "assets")]
datas.append((ICON, "organizer/ui"))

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
          "voicelib.compass.extend", "sound.fit.fitter"]
EXCLUDES = ["pytest", "optuna", "matplotlib", "librosa", "scipy", "tkinter"]
if not CAPABILITIES["sound"]():
    EXCLUDES += ["numpy", "sounddevice", "organ_engine"]

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT), *([str(SITE)] if SITE.is_dir() else [])],
    datas=datas,
    hiddenimports=[name for name in HIDDEN if present(name)],
    excludes=EXCLUDES,
)
exe = EXE(PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True,
          name=APP, console=False, icon=ICON, upx=False)
COLLECT(exe, analysis.binaries, analysis.datas, name=APP, upx=False)
shutil.copy(ROOT / "LICENSE", Path(DISTPATH) / APP / "LICENSE")
