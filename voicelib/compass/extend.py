"""Extend, regenerate and remove the generated compass pipes of a voice.

numpy (via render/dsp); imported only in the import worker process. Generated audio lives
in audio/generated/<voice file stem>/; originals are never touched.
"""
import os
import shutil
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from voicelib.compass.dsp import ALGORITHM_VERSION, ShiftParams
from voicelib.compass.render import level_slope, render_layer, sustain_db
from voicelib.compass.targets import (EXTENSION_KEY, is_extended, plan_extension,
                                      target_top)
from voicelib.library import Library
from voicelib.progress import CancelToken, ImportCancelled, Progress, ProgressFn
from voicelib.voicefile import KeyLayers, VoiceFile
from voicelib.worker_protocol import ReportSummary

RECORD = EXTENSION_KEY
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@dataclass(frozen=True)
class ExtensionResult:
    rel_path: str
    keys: tuple[int, ...]
    skipped: tuple[int, ...]
    notes: tuple[str, ...]


def _note_name(key: int) -> str:
    return f"{_NOTE_NAMES[key % 12]}{key // 12 - 1}"


def _folder(rel_path: str) -> tuple[str, str]:
    parts = rel_path.replace("\\", "/").split("/")
    return parts[0], Path(parts[-1]).stem


def _strip(voice: VoiceFile) -> VoiceFile:
    """The voice as imported: generated layers, empty keys and the record gone."""
    keys = []
    for key in voice.keys:
        layers = tuple(l for l in key.layers if not l.generated)
        if layers:
            keys.append(key if len(layers) == len(key.layers) else replace(key, layers=layers))
    extra = {k: v for k, v in voice.extra.items() if k != RECORD}
    return replace(voice, keys=tuple(keys), extra=extra)


def remove_extension(library: Library, rel_path: str) -> bool:
    voice = library.load_voice(rel_path)
    if not is_extended(voice):
        return False
    library.save_voice(rel_path, _strip(voice))
    folder, stem = _folder(rel_path)
    shutil.rmtree(library.root / folder / "audio" / "generated" / stem, ignore_errors=True)
    return True


def _rank_levels(library, folder, voice) -> dict[str, dict[int, float]]:
    from voicelib.compass.render import _read

    levels: dict[str, dict[int, float]] = {}
    real = sorted((k for k in voice.keys), key=lambda k: k.key)[-12:]
    for entry in real:
        for layer in entry.layers:
            a = layer.attack
            loop = a.loop
            frames, _ = _read(library, folder, a.file, a.start, loop[1] if loop else a.end)
            rel = (loop[0] - a.start, loop[1] - a.start) if loop else None
            levels.setdefault(layer.rank, {})[entry.key] = sustain_db(frames, rel)
    return levels


def extend_voice(library: Library, rel_path: str, *, params: ShiftParams = ShiftParams(),
                 progress: ProgressFn | None = None,
                 cancel: CancelToken | None = None) -> ExtensionResult:
    folder, stem = _folder(rel_path)
    base = _strip(library.load_voice(rel_path))
    plan = plan_extension(base)
    if not plan.keys:
        remove_extension(library, rel_path)
        return ExtensionResult(rel_path, (), plan.skipped, ())

    levels = _rank_levels(library, folder, base)
    slopes = {rank: level_slope(values) for rank, values in levels.items()}
    by_key = {k.key: k for k in base.keys}
    generated_root = library.root / folder / "audio" / "generated"
    tmp_name = f".tmp-{uuid.uuid4().hex}"
    tmp = generated_root / tmp_name
    final = generated_root / stem
    prefix_tmp, prefix_final = f"audio/generated/{tmp_name}/", f"audio/generated/{stem}/"
    notes: list[str] = []
    new_keys: list[KeyLayers] = []
    moved: list[Path] = []
    try:
        for index, key_plan in enumerate(plan.keys):
            if progress:
                progress(Progress("extend", index, len(plan.keys), name=base.name,
                                  current=f"{base.name}: {_note_name(key_plan.target)}"))
            if cancel:
                cancel.check()
            source = by_key[key_plan.source]
            layers = []
            for layer_plan in key_plan.layers:
                layer = source.layers[layer_plan.layer_index]
                if layer_plan.mode == "transpose":
                    level = slopes.get(layer.rank, 0.0) * 12 * layer_plan.octaves
                    rendered = render_layer(library, folder, tmp_name, layer,
                                            key_plan.target, layer_plan.octaves, level, params)
                    notes.extend(rendered.notes)
                    new = rendered.layer
                    new = replace(new, attack=replace(new.attack, file=new.attack.file.replace(
                        prefix_tmp, prefix_final)))
                    if new.release is not None:
                        new = replace(new, release=replace(new.release, file=new.release.file
                                                           .replace(prefix_tmp, prefix_final)))
                    layers.append(new)
                else:  # "reuse" and "break": the source layer as it is, flagged generated
                    layers.append(replace(layer, generated=True))
            new_keys.append(KeyLayers(key_plan.target, tuple(layers)))
        if progress:
            progress(Progress("extend", len(plan.keys), len(plan.keys), name=base.name,
                              current=f"{base.name}: done"))
        if cancel:
            cancel.check()

        record = {"algorithm": ALGORITHM_VERSION, "params": asdict(params),
                  "target_top": target_top(base.compass),
                  "keys": [k.key for k in new_keys], "skipped": list(plan.skipped)}
        voice = replace(base, keys=base.keys + tuple(new_keys),
                        extra={**base.extra, RECORD: record})
        final.mkdir(parents=True, exist_ok=True)
        if tmp.is_dir():
            for source_file in sorted(tmp.iterdir()):
                target = final / source_file.name
                if not target.exists():
                    moved.append(target)
                os.replace(source_file, target)
        library.save_voice(rel_path, voice)
    except BaseException:
        for path in moved:
            path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    used = {Path(*part.file.split("/")).name for k in new_keys for l in k.layers
            if l.generated and l.attack.file.startswith(prefix_final)
            for part in (l.attack, l.release) if part and part.file.startswith(prefix_final)}
    for leftover in final.iterdir():
        if leftover.name not in used:
            leftover.unlink(missing_ok=True)
    if plan.skipped:
        notes.append(f"keys {plan.skipped[0]}-{plan.skipped[-1]} skipped (no pipe within "
                     f"two octaves)")
    return ExtensionResult(rel_path, tuple(k.key for k in new_keys), plan.skipped, tuple(notes))


def regenerate(library: Library, rel_path: str, **kw) -> ExtensionResult:
    return extend_voice(library, rel_path, **kw)  # extend_voice replaces what exists


def numbered(progress: ProgressFn, item: int, items: int) -> ProgressFn:
    """``progress`` that says which voice of how many is being extended."""
    return lambda report: progress(replace(report, item=item, items=items))


def worker_hook(library: Library, report: ReportSummary, extend_stop_ids: frozenset,
                progress: ProgressFn, cancel: CancelToken) -> ReportSummary:
    notes = []
    chosen = [v for v in report.voices if v.stop_id in extend_stop_ids]
    for index, voice in enumerate(chosen, 1):
        try:
            result = extend_voice(library, voice.rel_path,
                                  progress=numbered(progress, index, len(chosen)),
                                  cancel=cancel)
        except ImportCancelled:
            raise
        except Exception as error:  # the import itself stays done
            notes.append(f"{voice.name}: compass extension failed ({error})")
            continue
        if result.notes:
            notes.append(f"{voice.name}: " + "; ".join(result.notes))
    return replace(report, extension_notes=report.extension_notes + tuple(notes))
