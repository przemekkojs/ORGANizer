"""Synthetic test files. Written independently of voicelib.wav on purpose."""
import struct
from pathlib import Path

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
