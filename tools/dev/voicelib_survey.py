"""What voicelib sees in a Hauptwerk installation; never writes under it.

Run from the repository root: ``python -m tools.dev.voicelib_survey [--root PATH]
[--perspective P] [--import-small]``. The first run of a big set takes minutes
(every sample header is read from disk).
"""
import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from voicelib import (ImportChoices, ImportPreview, Library, SampleSetSource, build_preview,
                      run_import, scan_installation)

DEFAULT_ROOT = Path(os.environ.get("ORGANIZER_HAUPTWERK_ROOT") or
                    r"D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents")
_SMALL_BYTES = 200 * 1024 ** 2
_GIB = 1024 ** 3


def _preview(source: SampleSetSource, path: Path, perspective: str | None) -> ImportPreview:
    try:
        return build_preview(source, path, perspective=perspective)
    except ValueError as error:
        if perspective is None or "unknown perspective" not in str(error):
            raise
        print(f"  no perspective {perspective!r}; using the default")
        return build_preview(source, path)


def _report(preview: ImportPreview) -> None:
    selected = [v for v in preview.voices if v.selected]
    files = frozenset().union(*(v.files for v in selected))
    missing = unsupported = 0
    for key, info in preview.wav_info.items():
        if info is None:
            found = preview.source.sample_path(*key)
            if found is None or not found.is_file():
                missing += 1
            else:
                unsupported += 1
    tuning = preview.tuning
    print(f"  organ: {preview.organ} (id {preview.organ_id}), version {preview.version}")
    print(f"  perspectives: {', '.join(preview.perspectives) or '-'} "
          f"(chosen: {preview.perspective or '-'})")
    print(f"  stops with pipes: {sum(not v.noise for v in preview.voices)}, "
          f"selected voices: {len(selected)}, files: {len(files)}, "
          f"missing: {missing}, unsupported: {unsupported}")
    print(f"  RAM 16/24-bit: {preview.ram_16_selected / _GIB:.2f} / "
          f"{preview.ram_24_selected / _GIB:.2f} GiB, "
          f"disk: {preview.disk_bytes_selected / _GIB:.2f} GiB")
    offsets = " ".join(f"{cents:.1f}" for cents in tuning.offsets_cents)
    name = f", {tuning.temperament_name}" if tuning.temperament_name else ""
    print(f"  tuning: A4 {tuning.a4_hz:.2f} Hz, source {tuning.source}{name}; "
          f"offsets C..B: {offsets}")
    for keyboard in preview.keyboards:
        notes = keyboard.notes
        span = f"{min(notes)}-{max(notes)} ({len(notes)} keys)" if notes else "no keys"
        print(f"  keyboard: {keyboard.name}: {span}")


def _import(preview: ImportPreview) -> None:
    chosen = frozenset(v.stop_id for v in preview.voices if v.selected)
    if not chosen or preview.disk_bytes_selected >= _SMALL_BYTES:
        return
    folder = Path(tempfile.mkdtemp(prefix="voicelib-survey-"))
    started = time.perf_counter()
    try:
        report = run_import(preview, ImportChoices(chosen), Library(folder))
        print(f"  imported: {len(report.voices)} voices, {report.copied_files} files, "
              f"{report.copied_bytes / 1024 ** 2:.1f} MiB, "
              f"{report.measured_layers} layers measured, "
              f"{time.perf_counter() - started:.1f} s")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--perspective")
    parser.add_argument("--import-small", action="store_true",
                        help="also import sets under 200 MB into a temporary library")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace", line_buffering=True)

    source = SampleSetSource.installed(args.root)
    entries = scan_installation(source)
    if not entries:
        print(f"no organ definitions under {args.root}")
        return 1
    for entry in entries:
        print(f"\n{entry.path.name}")
        started = time.perf_counter()
        try:
            preview = _preview(source, entry.path, args.perspective)
            _report(preview)
            print(f"  elapsed: {time.perf_counter() - started:.1f} s")
            if args.import_small:
                _import(preview)
        except Exception as error:  # one bad set must not hide the others
            print(f"  failed: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
