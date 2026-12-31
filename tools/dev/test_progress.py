"""A small window with the progress of a ``pytest -q`` run that writes into a log.

    python -m pytest -q > build/test.log 2>&1        # the run
    python -m tools.dev.test_progress build/test.log  # the window

It reads the log once a second. The percentage counts tests, not time.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

DEFAULT_LOG = "build/test.log"
POLL_MS = 1000
_PERCENT = re.compile(r"\[ *(\d+)%\]")
_DOTS = re.compile(r"^([.FEsxX]+)(?= |$)", re.MULTILINE)
_SUMMARY = re.compile(r"^=*\s*(\d+ (?:passed|failed|error)\w*[^\n]*? in [\d.]+s[^\n=]*)", re.MULTILINE)


def read_progress(log: str) -> tuple[int, int, str | None]:
    """``(percent, failures seen so far, summary line or None)``. Once the run
    has finished the failures are in the summary, so the count is 0."""
    summary = _SUMMARY.search(log)
    found = _PERCENT.findall(log)
    percent = int(found[-1]) if found else 0
    if summary:
        return percent, 0, summary.group(1).strip()
    failures = sum(run.count("F") + run.count("E") for run in _DOTS.findall(log))
    return percent, failures, None


def main(argv: list[str] | None = None) -> int:
    import tkinter as tk
    from tkinter import ttk

    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0] if args else DEFAULT_LOG)
    root = tk.Tk()
    root.title("Testy ORGANizer")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("ok.Horizontal.TProgressbar", background="#3a9d5d")
    style.configure("bad.Horizontal.TProgressbar", background="#c0392b")
    bar = ttk.Progressbar(root, length=360, maximum=100, style="ok.Horizontal.TProgressbar")
    bar.pack(padx=12, pady=(12, 4))
    text = tk.Label(root, anchor="w", justify="left", width=52, wraplength=360)
    text.pack(padx=12, pady=(0, 10))

    def poll() -> None:
        try:
            log = path.read_text(encoding="utf-8", errors="replace")
            started = path.stat().st_ctime
        except OSError:
            text.config(text=f"Czekam na {path}")
            root.after(POLL_MS, poll)
            return
        percent, failures, summary = read_progress(log)
        bar["value"] = percent
        bad = failures or (summary and re.search(r"failed|error", summary))
        bar.config(style=("bad" if bad else "ok") + ".Horizontal.TProgressbar")
        if summary:
            text.config(text=f"Koniec: {summary}")
        else:
            minutes = int((time.time() - started) // 60)
            text.config(text=f"{percent}% · błędów: {failures} · trwa {minutes} min")
        root.after(POLL_MS, poll)

    poll()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
