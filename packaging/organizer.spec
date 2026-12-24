# PyInstaller spec of the Windows package; run it through tools/build_app.py.
import shutil
from pathlib import Path

ROOT = Path(SPECPATH).parent
APP = "ORGANizer"
ICON = str(ROOT / "organizer" / "ui" / "favicon.ico")

# Data keeps its path relative to the sources: the code finds it via __file__.
datas = [(str(ROOT / "organizer" / name), f"organizer/{name}")
         for name in ("themes", "styles", "assets")]
datas.append((ICON, "organizer/ui"))

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT), str(ROOT / "native" / "organ_engine" / "build" / "site")],
    datas=datas,
    # Imported by name or only inside a child process.
    hiddenimports=["organ_engine", "sound.process", "voicelib.worker_session",
                   "voicelib.compass.extend", "sound.fit.fitter"],
    excludes=["pytest", "optuna", "matplotlib", "librosa", "scipy", "tkinter"],
)
exe = EXE(PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True,
          name=APP, console=False, icon=ICON, upx=False)
COLLECT(exe, analysis.binaries, analysis.datas, name=APP, upx=False)
shutil.copy(ROOT / "LICENSE", Path(DISTPATH) / APP / "LICENSE")
