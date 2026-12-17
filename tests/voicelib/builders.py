"""Synthetic test files. Written independently of voicelib.wav on purpose."""
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from voicelib.odf.schema import FIELDS

# Bytes 2..16 of the KSDATAFORMAT_SUBTYPE_* GUIDs.
_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")


def _sample_bytes(value, bits, float32):
    if float32:
        return struct.pack("<f", value)
    width = (bits + 7) // 8
    if width == 1:  # 8-bit PCM is unsigned
        return bytes([max(0, min(255, round(value * 127) + 128))])
    full = 1 << (width * 8 - 1)
    number = max(-full, min(full - 1, round(value * full)))
    return number.to_bytes(width, "little", signed=True)


def write_wav(path, samples, *, sample_rate=48000, bits=24, channels=1, float32=False,
              extensible=False, loops=(), unity_note=None, pitch_fraction=0, cues=None,
              chunk_order=("fmt ", "smpl", "cue ", "data"), extra_chunks=(),
              odd_junk=False, declared_data_bytes=None) -> Path:
    """Write a WAV file; `loops` are (start, inclusive end) as stored in smpl."""
    if float32:
        bits = 32
    block = (bits + 7) // 8 * channels
    tag = 3 if float32 else 1

    fmt = struct.pack("<HHIIHH", 0xFFFE if extensible else tag, channels, sample_rate,
                      sample_rate * block, block, bits)
    if extensible:
        fmt += struct.pack("<HHIH", 22, bits, 0, tag) + _GUID_TAIL

    data = bytearray()
    for frame in samples:
        for value in frame if isinstance(frame, (tuple, list)) else (frame,):
            data += _sample_bytes(value, bits, float32)

    chunks = {"fmt ": fmt, "data": bytes(data)}
    if loops or unity_note is not None:
        smpl = struct.pack("<9I", 0, 0, 10**9 // sample_rate,
                           60 if unity_note is None else unity_note,
                           pitch_fraction, 0, 0, len(loops), 0)
        for index, (start, end) in enumerate(loops):
            smpl += struct.pack("<6I", index, 0, start, end, 0, 0)
        chunks["smpl"] = smpl
    if cues is not None:
        cue = struct.pack("<I", len(cues))
        for cue_id, frame in cues.items():
            cue += struct.pack("<II4sIII", cue_id, frame, b"data", 0, 0, frame)
        chunks["cue "] = cue
    if odd_junk:
        chunks["JUNK"] = b"junk!"

    order = [name for name in chunk_order if name in chunks]
    if "JUNK" in chunks and "JUNK" not in order:
        order.insert(0, "JUNK")
    order += [name for name in chunks if name not in order]

    body = bytearray(b"WAVE")
    for name, payload in [(n, chunks[n]) for n in order] + list(extra_chunks):
        size = len(payload)
        if name == "data" and declared_data_bytes is not None:
            size = declared_data_bytes
        body += name.encode("ascii") + struct.pack("<I", size) + payload
        body += b"\x00" * (len(payload) & 1)

    path = Path(path)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + bytes(body))
    return path


def _xml_fields(fields):
    return "".join(f"<{tag}>{escape(str(value))}</{tag}>" for tag, value in fields.items())


def _write_xml(path, file_format, version, lists):
    """`lists` is {object type: (element tag, [fields, ...])}."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             f'<Hauptwerk FileFormat="{file_format}" FileFormatVersion="{version}">\n']
    for object_type, (element, records) in lists.items():
        parts.append(f'<ObjectList ObjectType="{object_type}">\n')
        parts += [f"<{element}>{_xml_fields(r)}</{element}>\n" for r in records]
        parts.append("</ObjectList>\n")
    parts.append("</Hauptwerk>\n")
    path = Path(path)
    path.write_text("".join(parts), encoding="utf-8")
    return path


class OdfBuilder:
    """Organ definition; attrs are FIELDS names, unknown ones are written as raw tags."""

    def __init__(self, version="9.00000", compacted=True):
        self.version = version
        self.compacted = compacted
        self._general = {}
        self._objects = {}

    def general(self, **fields):
        self._general.update(fields)

    def add(self, object_type, /, **attrs):
        if self.compacted:
            letters = {attr: letter for letter, attr in FIELDS.get(object_type, {}).items()}
            attrs = {letters.get(attr, attr): value for attr, value in attrs.items()}
        self._objects.setdefault(object_type, []).append(attrs)

    def write(self, path):
        general = {"Control_FileIsCompacted_AlwaysSetThisToNIfEditingManually":
                   "Y" if self.compacted else "N", **self._general}
        lists = {"_General": ("_General", [general])}
        for object_type, records in self._objects.items():
            lists[object_type] = ("o" if self.compacted else object_type, records)
        return _write_xml(path, "Organ", self.version, lists)


def write_temperament(path, *, name, supplier_id, a4, offsets_cents, temperament_id=900):
    """Offsets are cents from equal temperament for classes C..B, taken relative to A."""
    general = {"UniqueTemperamentID": temperament_id, "Name": name, "ShortName": name,
               "SupplierID": f"{supplier_id:06d}", "SupplierName": "Test"}
    notes = [{"MIDINoteNumberOnEightFootStop": n,
              "PitchHz": a4 * 2 ** ((n - 69) / 12
                                    + (offsets_cents[n % 12] - offsets_cents[9]) / 1200)}
             for n in range(133)]
    return _write_xml(path, "Temperament", "5.00",
                      {"_General": ("_General", [general]), "note": ("note", notes)})


_SR, _FRAMES, _LOOP_START = 48000, 4800, 1000
_LOOP_LEN = _FRAMES - _LOOP_START


@dataclass
class MiniSet:
    """Paths and ids of the miniature organ written by make_mini_set."""
    root: Path
    definition: Path
    a4: float
    offsets: tuple
    keyboards: dict = field(default_factory=lambda: {"Pedal": 1, "Manual": 2})
    divisions: dict = field(default_factory=lambda: {"Pedal": 1, "Manual": 2, "ManualAnches": 3})
    ranks: dict = field(default_factory=dict)  # name -> rank id
    stops: dict = field(default_factory=dict)  # name -> stop id
    packages: tuple = (901, 902)
    releases: dict = field(default_factory=dict)  # (rank id, note) -> q-less release uid
    cue_release_uid: int = 0  # the release without start_type, starting at cue 1

    def unlimited_release_uid(self, rank_id, note):
        return self.releases[rank_id, note]

    def tempered_hz(self, note):
        """The pitch written to the smpl chunk for a sounding note."""
        cents = self.offsets[note % 12] - self.offsets[9]
        return self.a4 * 2 ** ((note - 69) / 12 + cents / 1200)

    def tone_hz(self, note):
        """The generated tone: the nearest whole number of cycles in the loop."""
        return max(1, round(self.tempered_hz(note) * _LOOP_LEN / _SR)) * _SR / _LOOP_LEN


class _Tones:
    """Writes mono 16-bit files, rendering each distinct content once."""

    def __init__(self):
        self._files = {}

    def write(self, path, hz, **wav):
        key = (hz, repr(wav))
        path.parent.mkdir(parents=True, exist_ok=True)
        if key in self._files:
            path.write_bytes(self._files[key])
            return
        step = 2 * math.pi * hz / _SR
        samples = [0.4 * math.sin(step * (i - _LOOP_START))
                   + 0.15 * math.sin(2 * step * (i - _LOOP_START)) for i in range(_FRAMES)]
        write_wav(path, samples, bits=16, **wav)
        self._files[key] = path.read_bytes()


# rank id: (name, notes, harmonic, package)
_MINI_RANKS = {
    1: ("Front: Principal 8", range(36, 68), 8, 901),
    2: ("Rear: Principal 8", range(36, 60), 8, 902),
    3: ("Front: Bourdon 16", range(36, 41), 4, 901),
    4: ("Front: Mixtur 1 1/3", range(36, 60), 48, 901),
    5: ("Front: Mixtur 1", range(36, 60), 64, 901),
    6: ("Front: Trompette 8", range(36, 60), 8, 901),
    7: ("Front: Voix celeste 8", range(38, 60), 8, 901),
    8: ("Special: Blower noise", range(36, 37), None, 901),
}
_PRINCIPAL_RANKS = (1, 2)
# stop id: (name, division, StopRank rows)
_MINI_STOPS = {
    1: ("Principal 8", 2, ({"rank_id": 1}, {"rank_id": 2})),
    2: ("Bourdon 16", 1, ({"rank_id": 3, "first_input_note": 36, "input_count": 5},)),
    3: ("Octave 4", 2, ({"rank_id": 1, "note_increment": 12},)),
    4: ("Mixtur II", 2, ({"rank_id": 4}, {"rank_id": 5})),
    5: ("Trompette 8", 3, ({"rank_id": 6},)),
    6: ("Voix celeste 8", 2, ({"rank_id": 7},)),
    7: ("Blower", 1, ({"rank_id": 8, "input_count": 1},)),
}


def make_mini_set(root: Path, *, a4=440.0, offsets=(0.0,) * 12,
                  with_smpl_pitch=True, principal_notes=None, manual_top=59) -> MiniSet:
    """A small organ: definition plus generated WAVs in packages 000901 and 000902."""
    root = Path(root)
    (root / "OrganDefinitions").mkdir(parents=True, exist_ok=True)
    definition = root / "OrganDefinitions" / "Mini.Organ_Hauptwerk_xml"
    mini = MiniSet(root, definition, a4, tuple(offsets))
    odf = OdfBuilder()
    tones = _Tones()
    odf.general(Identification_Name="Mini", Identification_UniqueOrganID="9001",
                OrganInfo_Builder="Test", Control_OrganDefinitionSupplierID="5",
                Control_OrganDefinitionSupplierName="Test",
                AudioOut_AmplitudeLevelAdjustDecibels="-3")
    odf.add("RequiredInstallationPackage", package_id=901, name="Mini main")
    odf.add("RequiredInstallationPackage", package_id=902, name="Mini rear")

    odf.add("Keyboard", keyboard_id=1, name="Pedal", generate_keys="N", division_id=1)
    for note in range(36, 41):
        odf.add("KeyboardKey", keyboard_id=1, switch_id=1000 + note, note=note)
    odf.add("Keyboard", keyboard_id=2, name="Manual", key_count=manual_top - 35, first_note=36,
            division_id=2)
    odf.add("KeyAction", source_keyboard_id=2, dest_division_id=3)
    odf.add("KeyAction", source_keyboard_id=1, dest_division_id=2, condition_switch_id=999)
    for name, division_id in mini.divisions.items():
        odf.add("Division", division_id=division_id, name=name)
        for note in range(36, 41 if division_id == 1 else manual_top + 1):
            odf.add("DivisionInput", division_id=division_id,
                    switch_id=division_id * 1000 + 100 + note, note=note)

    for stop_id, (name, division_id, rows) in _MINI_STOPS.items():
        mini.stops[name] = stop_id
        odf.add("Stop", stop_id=stop_id, name=name, division_id=division_id,
                switch_id=500 + stop_id)
        for row in rows:
            odf.add("StopRank", stop_id=stop_id, **row)

    odf.add("ContinuousControl", control_id=14, name="Compass Selector", default_value=12)
    odf.add("Enclosure", enclosure_id=1, name="Swell")
    odf.add("Tremulant", tremulant_id=1, name="Tremulant", frequency_hz=5)
    odf.add("TremulantWaveform", waveform_id=1, tremulant_id=1)

    counters = {"pipe": 0, "sample": 0, "uid": 100}

    def new_id(kind):
        counters[kind] += 1
        return counters[kind]

    def sample(package, path, hz, **wav):
        sample_id = new_id("sample")
        tones.write(root / "OrganInstallationPackages" / f"{package:06d}" / path, hz, **wav)
        odf.add("Sample", sample_id=sample_id, package_id=package, path=path)
        return sample_id

    for rank_id, (rank_name, notes, harmonic, package) in _MINI_RANKS.items():
        mini.ranks[rank_name] = rank_id
        odf.add("Rank", rank_id=rank_id, name=rank_name)
        principal = rank_id in _PRINCIPAL_RANKS
        if rank_id == 1 and principal_notes is not None:
            notes = principal_notes
        for note in notes:
            pipe_id = layer_id = new_id("pipe")
            pipe = {"pipe_id": pipe_id, "rank_id": rank_id, "note": note}
            sounding = note
            if harmonic is None:
                pipe["pallet_switch_id"] = 700
            else:
                pipe["harmonic"] = harmonic
                sounding += round(12 * math.log2(harmonic / 8))
            if rank_id == 7:
                pipe.update(tuning_scheme=3, tuning_deviation=5)
                odf.add("TremulantWaveformPipe", pipe_id=pipe_id, waveform_id=1)
            if rank_id == 6:
                odf.add("EnclosurePipe", enclosure_id=1, pipe_id=pipe_id)
            odf.add("Pipe_SoundEngine01", **pipe)
            layer = {"layer_id": layer_id, "pipe_id": pipe_id}
            if principal:
                layer.update(gain_db=-2, attack_control_id=14)
            odf.add("Pipe_SoundEngine01_Layer", **layer)

            hz = mini.tone_hz(sounding)
            unity, fraction = 0, 0  # pitch unknown
            if with_smpl_pitch:
                midi = 69 + 12 * math.log2(mini.tempered_hz(sounding) / 440)
                unity = math.floor(midi + 1e-9)
                fraction = max(0, round((midi - unity) * 2**32)) % 2**32
            smpl = {"loops": [(_LOOP_START, _FRAMES - 1)], "unity_note": unity,
                    "pitch_fraction": fraction}
            attacks = [("", {})]
            if rank_id == 1 and note == 36:
                attacks = [("", {"uid": 10}), ("_050", {"uid": 11, "max_control_value": 50})]
            for suffix, attrs in attacks:
                attrs = attrs or {"uid": new_id("uid")}
                odf.add("Pipe_SoundEngine01_AttackSample", layer_id=layer_id,
                        sample_id=sample(package, f"pipe/r{rank_id}/{note:03d}{suffix}.wav",
                                         hz, **smpl),
                        start_type=4, end_type=7, **attrs)
            if harmonic is None:
                continue
            releases = [("rel00300", {"max_key_release_ms": 300})] if principal else []
            releases.append(("rel", {}))
            for folder, attrs in releases:
                uid = new_id("uid")
                start = {"start_type": 4}
                if folder == "rel":
                    mini.releases[rank_id, note] = uid
                    if rank_id == 6 and note == 36:
                        mini.cue_release_uid = uid
                        start = {"start_value": 1}
                odf.add("Pipe_SoundEngine01_ReleaseSample", uid=uid, layer_id=layer_id,
                        sample_id=sample(package, f"pipe/r{rank_id}/{folder}/{note:03d}.wav",
                                         hz, cues={1: 40}),
                        **start, **attrs)
    odf.write(definition)
    return mini


@dataclass
class SwitchSet:
    """Paths and ids of the Erfurt-like organ written by make_switch_set."""
    root: Path
    definition: Path
    stops: dict = field(default_factory=dict)  # name -> stop id
    pallets: dict = field(default_factory=dict)  # (rank name, note) -> pallet switch id
    package: int = 903
    shared_release: str = "pipe/VdG/front/rel/036.wav"  # two pipes, different ends

    def stop_id(self, name):
        return self.stops[name]

    def pallet_of(self, rank_name, note):
        return self.pallets[rank_name, note]


# stop name: (folder, own keys, keys also played by the other stop)
_SWITCH_STOPS = {
    "Koppelflöte 8'": ("KF", range(38, 40), ()),
    "Viola di Gamba 8'": ("VdG", range(36, 40), range(36, 38)),
}
_SWITCH_PERSPECTIVES = ("front", "rear", "front, tremmed")


def make_switch_set(root: Path) -> SwitchSet:
    """No StopRank: stops reach their pipes through a switch network only.

    Koppelflöte 8' borrows keys 36..37 from the Viola di Gamba ranks.
    """
    root = Path(root)
    (root / "OrganDefinitions").mkdir(parents=True, exist_ok=True)
    made = SwitchSet(root, root / "OrganDefinitions" / "Switch.Organ_Hauptwerk_xml")
    odf = OdfBuilder()
    tones = _Tones()
    odf.general(Identification_Name="Switch", Identification_UniqueOrganID="9002",
                AudioEngine_BasePitchHz="440")
    odf.add("RequiredInstallationPackage", package_id=made.package, name="Switch main")
    odf.add("Keyboard", keyboard_id=1, name="Manual", key_count=4, first_note=36,
            division_id=1)
    odf.add("Division", division_id=1, name="Manual")

    counters = {"switch": 100, "pipe": 0, "sample": 0, "uid": 100}

    def new_id(kind):
        counters[kind] += 1
        return counters[kind]

    def switch(name):
        switch_id = new_id("switch")
        odf.add("Switch", switch_id=switch_id, name=name)
        return switch_id

    def link(source, dest, condition=None):
        extra = {} if condition is None else {"condition_switch_id": condition}
        odf.add("SwitchLinkage", source_switch_id=source, dest_switch_id=dest, **extra)

    def sample(path, hz, **wav):
        sample_id = new_id("sample")
        tones.write(root / "OrganInstallationPackages" / f"{made.package:06d}" / path,
                    hz, **wav)
        odf.add("Sample", sample_id=sample_id, package_id=made.package, path=path,
                pitch_method=4, pitch_value=f"{hz:.6f}")
        return sample_id

    keys = {}
    for note in range(36, 40):
        keys[note] = switch(f"Keys Div:1 MIDI:{note}")
        odf.add("DivisionInput", division_id=1, switch_id=keys[note], note=note)
    tremulant = switch("Tremulant")
    odf.add("Tremulant", tremulant_id=1, name="Tremulant", switch_id=tremulant,
            frequency_hz=5)
    routing, loop = switch("Tremulant routing"), switch("Tremulant routing 2")
    link(tremulant, routing)
    link(loop, routing)
    link(routing, loop)
    walze = switch("Walze an")

    stop_switches, gates = {}, {}
    for stop_id, name in enumerate(_SWITCH_STOPS, 1):
        made.stops[name] = stop_id
        stop_switches[name] = switch(f"Stop: {name}")
        odf.add("Stop", stop_id=stop_id, name=name, division_id=1,
                switch_id=stop_switches[name])
        gates[name] = switch(f"Wykonawcze: {stop_id}")
        link(stop_switches[name], gates[name])
        crescendo = switch(f"Crescendo: {stop_id}")
        link(crescendo, gates[name], walze)

    def pipe(rank_id, rank_name, note, pallet, hz, folder, release_end):
        made.pallets[rank_name, note] = pallet
        pipe_id = layer_id = new_id("pipe")
        attrs = {"pipe_id": pipe_id, "rank_id": rank_id, "note": note,
                 "pallet_switch_id": pallet}
        if release_end is not None:
            attrs["harmonic"] = 8
        odf.add("Pipe_SoundEngine01", **attrs)
        odf.add("Pipe_SoundEngine01_Layer", layer_id=layer_id, pipe_id=pipe_id)
        odf.add("Pipe_SoundEngine01_AttackSample", uid=new_id("uid"), layer_id=layer_id,
                sample_id=sample(f"{folder}/{note:03d}.wav", hz,
                                 loops=[(_LOOP_START, _FRAMES - 1)]),
                start_type=4, end_type=7)
        if release_end is None:
            return
        path = f"{folder}/rel/{note:03d}.wav"
        if folder == "pipe/VdG/front" and note == 37:
            path = made.shared_release
        odf.add("Pipe_SoundEngine01_ReleaseSample", uid=new_id("uid"), layer_id=layer_id,
                sample_id=sample(path, hz), start_type=4, end_type=2,
                end_value=release_end)

    rank_id = 0
    for name, (folder, notes, borrowed) in _SWITCH_STOPS.items():
        for perspective in _SWITCH_PERSPECTIVES:
            rank_id += 1
            rank_name = f"{name} ({perspective})"
            odf.add("Rank", rank_id=rank_id, name=rank_name)
            for note in notes:
                pallet = switch(f"__RoutingSwTremNT {rank_id} {note}")
                delay = switch(f"__DelayStopPost {rank_id} {note}")
                link(delay, pallet, routing)
                players = list(_SWITCH_STOPS) if note in borrowed else [name]
                for player in players:
                    link(keys[note], delay, gates[player])
                pipe(rank_id, rank_name, note, pallet, 440 * 2 ** ((note - 69) / 12),
                     f"pipe/{folder}/{perspective.replace(', ', '-')}",
                     3000 + 100 * (note - 36))

    rank_id += 1
    odf.add("Rank", rank_id=rank_id, name="Stop action noises")
    for index, name in enumerate(_SWITCH_STOPS):
        pallet = switch(f"Noise: {name}")
        link(stop_switches[name], pallet)
        pipe(rank_id, "Stop action noises", 36 + index, pallet, 200.0, "noise", None)

    odf.write(made.definition)
    return made
