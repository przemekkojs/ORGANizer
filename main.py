"""Entry point of the app, also inside the Windows package."""
import multiprocessing
import sys


if __name__ == "__main__":
    # A spawned child of the packaged .exe runs and exits here, before Qt loads.
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--self-test"]:
        from organizer.selftest import main as entry
    else:
        from organizer.main import main as entry
    raise SystemExit(entry())
