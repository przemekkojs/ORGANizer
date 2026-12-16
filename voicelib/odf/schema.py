"""Verified field tables of compacted definitions: object type -> letter -> attr.

Source: "Reference: the Hauptwerk definition format" in the library import plan.
Letters not listed there are not mapped. `_General` always uses full names.
"""

_SAMPLE_REF = {"a": "uid", "b": "layer_id", "c": "sample_id", "d": "start_type",
               "e": "start_value", "f": "end_type", "g": "end_value"}

FIELDS: dict[str, dict[str, str]] = {
    "Stop": {"a": "stop_id", "b": "name", "c": "division_id", "d": "switch_id"},
    "StopRank": {"a": "stop_id", "b": "name", "d": "rank_id", "h": "first_input_note",
                 "i": "input_count", "j": "note_increment"},
    "Rank": {"a": "rank_id", "b": "name"},
    "Pipe_SoundEngine01": {"a": "pipe_id", "b": "rank_id", "c": "pallet_switch_id", "d": "note",
                           "e": "tuning_scheme", "f": "harmonic", "g": "tuning_deviation"},
    "Pipe_SoundEngine01_Layer": {"a": "layer_id", "b": "pipe_id", "e": "attack_control_id",
                                 "h": "gain_db"},
    "Pipe_SoundEngine01_AttackSample": {**_SAMPLE_REF, "h": "highest_velocity",
                                        "i": "min_ms_since_close", "j": "max_control_value",
                                        "k": "loop_crossfade_ms"},
    "Pipe_SoundEngine01_ReleaseSample": {**_SAMPLE_REF, "k": "auto_scale", "m": "phase_align",
                                         "n": "release_crossfade_ms", "q": "max_key_release_ms"},
    "Sample": {"a": "sample_id", "b": "package_id", "c": "path", "d": "pitch_method",
               "e": "pitch_harmonic", "f": "pitch_note", "g": "pitch_value"},
    "Keyboard": {"a": "keyboard_id", "b": "name", "g": "generate_keys", "h": "key_count",
                 "i": "first_note", "x": "division_id", "z": "second_division_id"},
    "KeyboardKey": {"a": "keyboard_id", "b": "switch_id", "c": "note"},
    "Division": {"a": "division_id", "b": "name", "d": "input_count", "e": "first_input_note"},
    "DivisionInput": {"a": "division_id", "b": "switch_id", "c": "note"},
    "KeyAction": {"a": "source_keyboard_id", "d": "dest_division_id",
                  "f": "condition_switch_id"},
    "Switch": {"a": "switch_id", "b": "name"},
    "SwitchLinkage": {"a": "source_switch_id", "b": "dest_switch_id", "c": "condition_switch_id"},
    "ContinuousControl": {"a": "control_id", "b": "name", "f": "default_value"},
    "Tremulant": {"a": "tremulant_id", "b": "name", "c": "switch_id", "d": "frequency_hz"},
    "TremulantWaveform": {"a": "waveform_id", "c": "tremulant_id"},
    "TremulantWaveformPipe": {"a": "pipe_id", "b": "waveform_id"},
    "Enclosure": {"a": "enclosure_id", "b": "name"},
    "EnclosurePipe": {"a": "enclosure_id", "b": "pipe_id"},
    "RequiredInstallationPackage": {"a": "package_id", "b": "name"},
}

# Letters the Reference describes but the importer does not read; they are not "unknown".
IGNORED: dict[str, str] = {
    "Stop": "e f",
    "StopRank": "f g",
    "Rank": "c d e f h i j k",
    "Pipe_SoundEngine01": "h i j k l m n p q r s t u v w x y z a1 b1 c1 d1 e1 f1 g1 h1 i1 j1",
    "Pipe_SoundEngine01_Layer": "c d g i k l",
    "Pipe_SoundEngine01_ReleaseSample": "l s",
    "Sample": "h",
    "Keyboard": "c d",
    "KeyAction": "b c e h i m n",
    "Switch": "c d e f g h i j k l m",
    "SwitchLinkage": "d e f g h",
    "Tremulant": "e f g",
    "TremulantWaveformPipe": "c d",
    "Enclosure": "c",
    "EnclosurePipe": "c d e f g h",
    "RequiredInstallationPackage": "c d e f",
}

# Also present in the installed sets the format was verified on; meaning unknown.
_SEEN: dict[str, str] = {
    "ContinuousControl": "c d e g h i j k",
    "KeyAction": "g",
    "Keyboard": "j k l m",
    "Pipe_SoundEngine01_Layer": "n p s t u v x y a1 b1 c1 d1 e1 f1 g1 i1 j1 k1 m1 n1 o1 p1",
    "Tremulant": "h i j k l m n p q r s t",
    "TremulantWaveform": "d e f",
    "TremulantWaveformPipe": "e",
}
IGNORED = {kind: f"{IGNORED.get(kind, '')} {_SEEN.get(kind, '')}"
           for kind in {*IGNORED, *_SEEN}}

# Fields equal to their default are omitted from the file.
_SAMPLE_TYPES = {"start_type": "1", "end_type": "6"}

DEFAULTS: dict[str, dict[str, str]] = {
    "Pipe_SoundEngine01": {"note": "60"},
    "KeyboardKey": {"note": "60"},
    "DivisionInput": {"note": "60"},
    "StopRank": {"first_input_note": "36", "note_increment": "0"},
    "Pipe_SoundEngine01_AttackSample": {**_SAMPLE_TYPES, "max_control_value": "127"},
    "Pipe_SoundEngine01_ReleaseSample": dict(_SAMPLE_TYPES),
    "Pipe_SoundEngine01_Layer": {"gain_db": "0"},
    "Sample": {"pitch_method": "1"},
    "ContinuousControl": {"default_value": "0"},
    "Keyboard": {"generate_keys": "Y", "key_count": "61", "first_note": "36"},
}
