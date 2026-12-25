"""Voice library: reading and importing sample sets (no Qt, no app imports).

The names below are imported on first use: an edition without the sample sets
ships only `reverbs`, `temperaments` and what they need."""
import importlib

FORMAT_VERSION = 1

_EXPORTS = {
    "importer": ("ImportChoices", "ImportReport", "InsufficientSpace", "VoiceOverride",
                 "repair_library", "run_import"),
    "library": ("ImportInfo", "Library", "VoiceRef", "default_library_root"),
    "preview": ("ImportPreview", "Problem", "VoicePreview", "build_preview"),
    "odf.reader": ("DefinitionError",),
    "organ.model": ("KeyboardInfo", "TremulantInfo"),
    "progress": ("CancelToken", "ImportCancelled", "Progress", "ProgressFn"),
    "pitch": ("SourceTuning",),
    "source": ("DefinitionEntry", "SampleSetSource", "scan_installation"),
    "temperament": ("BUILTIN_TEMPERAMENTS", "Temperament"),
    "voicefile": ("AttackData", "ImportManifest", "KeyLayers", "LayerData", "ReleaseData",
                  "SourceInfo", "VoiceFile", "VoiceFormatError"),
    "wav": ("Loop", "UnsupportedAudio", "WavInfo", "read_frames", "read_wav_info"),
}
_MODULES = {name: module for module, names in _EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _MODULES.get(name)
    if module is None:
        raise AttributeError(f"module 'voicelib' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"voicelib.{module}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_MODULES})
