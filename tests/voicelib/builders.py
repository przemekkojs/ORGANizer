"""Synthetic test files. Written independently of voicelib.wav on purpose."""
import struct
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
