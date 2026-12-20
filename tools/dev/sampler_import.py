"""Import stops of an installed Hauptwerk set into the voice library (read-only source).

``python -m tools.dev.sampler_import --definition NAME [--root PATH] [--perspective P]
[--stops "Montre 8,Bourdon 16"] [--library PATH]``

``NAME`` matches the start of the definition's file name or organ name (case
insensitive). Without ``--stops`` every selected stop is imported. Nothing is
ever written under the root.
"""
import argparse
import os
import sys
from pathlib import Path

from voicelib import (ImportChoices, Library, SampleSetSource, build_preview, run_import,
                      scan_installation)

DEFAULT_ROOT = Path(os.environ.get("ORGANIZER_HAUPTWERK_ROOT") or
                    r"D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents")
_GIB = 1024 ** 3


def _default_library() -> Path:
    from organizer.ui.theming.settings import UiSettings
    return UiSettings().library_directory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--definition", required=True)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--perspective")
    parser.add_argument("--stops", help="comma-separated stop names (default: every selected)")
    parser.add_argument("--library", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace", line_buffering=True)

    source = SampleSetSource.installed(args.root)
    needle = args.definition.lower()
    found = [e for e in scan_installation(source)
             if e.path.name.lower().startswith(needle) or e.organ.lower().startswith(needle)]
    if not found:
        print(f"no definition matching {args.definition!r} under {args.root}; available:")
        for entry in scan_installation(source):
            print(f"  {entry.path.name}")
        return 1
    if len(found) > 1:
        print("several definitions match; be more specific:")
        for entry in found:
            print(f"  {entry.path.name}")
        return 1
    preview = (build_preview(source, found[0].path, perspective=args.perspective)
               if args.perspective else build_preview(source, found[0].path))
    if args.stops:
        wanted = [name.strip().lower() for name in args.stops.split(",") if name.strip()]
        by_name = {v.name.lower(): v for v in preview.voices}
        missing = [name for name in wanted if name not in by_name]
        if missing:
            print(f"unknown stops: {', '.join(missing)}; available:")
            for voice in preview.voices:
                print(f"  {voice.name}")
            return 1
        chosen = frozenset(by_name[name].stop_id for name in wanted)
    else:
        chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    library = Library(args.library or _default_library())
    report = run_import(preview, ImportChoices(chosen), library)
    print(f"imported into {library.root / report.folder}")
    for voice in report.voices:
        print(f"  {voice.name}  id {voice.voice_id}")
    print(f"{report.copied_files} files, {report.copied_bytes / _GIB:.2f} GB copied")
    for problem in report.skipped:
        print(f"  skipped: {problem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
