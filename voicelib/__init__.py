"""Voice library: reading and importing sample sets (no Qt, no app imports)."""

FORMAT_VERSION = 1

# after FORMAT_VERSION: voicefile imports it from here
from voicelib.importer import (ImportChoices, ImportReport, InsufficientSpace,
                               VoiceOverride, run_import)
from voicelib.library import ImportInfo, Library, VoiceRef, default_library_root
from voicelib.preview import ImportPreview, Problem, VoicePreview, build_preview
from voicelib.progress import CancelToken, ImportCancelled, Progress, ProgressFn
from voicelib.pitch import SourceTuning
from voicelib.source import DefinitionEntry, SampleSetSource, scan_installation
from voicelib.temperament import BUILTIN_TEMPERAMENTS, Temperament
from voicelib.voicefile import (AttackData, ImportManifest, KeyLayers, LayerData, ReleaseData,
                                SourceInfo, VoiceFile, VoiceFormatError)
from voicelib.wav import Loop, WavInfo, read_frames, read_wav_info
