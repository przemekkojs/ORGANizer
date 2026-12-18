"""RIFF/WAVE header reader. numpy is imported only when samples are read."""
import os
import struct
from dataclasses import dataclass
from pathlib import Path

_PCM = 1
_FLOAT = 3
_EXTENSIBLE = 0xFFFE


class UnsupportedAudio(Exception):
    """The file is not audio this package can read."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Loop:
    start: int
    end: int  # exclusive


@dataclass(frozen=True)
class WavInfo:
    path: Path
    format_tag: int  # 1 PCM, 3 float (the subformat when extensible)
    channels: int
    sample_rate: int
    bits: int
    block_align: int
    data_offset: int
    frames: int
    loops: tuple[Loop, ...]
    unity_note: int | None
    pitch_fraction: int  # smpl dwMIDIPitchFraction
    cues: dict[int, int]  # cue id -> frame
    truncated: bool
    file_size: int


def read_wav_info(path: Path) -> WavInfo:
    """Read the headers of a WAV file; the sample data is not read."""
    chunks: dict[bytes, bytes] = {}  # fmt, smpl and cue payloads
    data = None  # (offset, declared size)
    with open(path, "rb") as file:
        file_size = os.fstat(file.fileno()).st_size
        head = file.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:] != b"WAVE":
            raise UnsupportedAudio("not RIFF/WAVE")
        position = 12
        while position + 8 <= file_size:
            file.seek(position)
            name, size = struct.unpack("<4sI", file.read(8))
            position += 8
            if name == b"data":
                data = data or (position, size)
            elif name in (b"fmt ", b"smpl", b"cue "):
                chunks.setdefault(name, file.read(min(size, file_size - position)))
            position += size + (size & 1)  # odd chunks have a pad byte

    format_tag, channels, sample_rate, bits, block_align = _parse_fmt(chunks.get(b"fmt "))
    if data is None:
        raise UnsupportedAudio("no data chunk")
    data_offset, declared = data
    available = file_size - data_offset
    loops, unity_note, pitch_fraction = _parse_smpl(chunks.get(b"smpl", b""))
    return WavInfo(
        path=Path(path), format_tag=format_tag, channels=channels,
        sample_rate=sample_rate, bits=bits, block_align=block_align,
        data_offset=data_offset, frames=min(declared, available) // block_align,
        loops=loops, unity_note=unity_note, pitch_fraction=pitch_fraction,
        cues=_parse_cue(chunks.get(b"cue ", b"")), truncated=declared > available,
        file_size=file_size)


def read_frames(path: Path, info: WavInfo, start: int, count: int) -> "numpy.ndarray":
    """Frames [start, start + count) as float32 (n, channels), clamped to the data."""
    import numpy as np

    start = max(0, min(start, info.frames))
    count = max(0, min(count, info.frames - start))
    with open(path, "rb") as file:
        file.seek(info.data_offset + start * info.block_align)
        raw = file.read(count * info.block_align)
    raw = raw[:len(raw) - len(raw) % info.block_align]

    if info.format_tag == _FLOAT:
        samples = np.frombuffer(raw, dtype="<f4").astype(np.float32)
    elif info.bits == 16:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif info.bits == 32:
        samples = (np.frombuffer(raw, dtype="<i4") / 2147483648.0).astype(np.float32)
    else:  # 24-bit: place the three bytes at the top of an int32
        parts = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = (parts[:, 0] << 8) | (parts[:, 1] << 16) | (parts[:, 2] << 24)
        samples = (values / 2147483648.0).astype(np.float32)
    return samples.reshape(-1, info.channels)


def _parse_fmt(fmt: bytes | None) -> tuple[int, int, int, int, int]:
    """(format tag, channels, sample rate, bits, block align) of a supported format."""
    if fmt is None or len(fmt) < 16:
        raise UnsupportedAudio("no fmt chunk")
    tag, channels, sample_rate, _, block_align, bits = struct.unpack_from("<HHIIHH", fmt)
    if tag == _EXTENSIBLE:
        if len(fmt) < 40:
            raise UnsupportedAudio("short extensible fmt chunk")
        tag = struct.unpack_from("<H", fmt, 24)[0]  # start of the subformat GUID
    if tag == _PCM:
        if bits not in (16, 24, 32):
            raise UnsupportedAudio(f"{bits}-bit PCM")
    elif tag == _FLOAT:
        if bits != 32:
            raise UnsupportedAudio(f"{bits}-bit float")
    else:
        raise UnsupportedAudio(f"format tag {tag}")
    if channels < 1 or sample_rate < 1 or block_align != channels * bits // 8:
        raise UnsupportedAudio("inconsistent fmt chunk")
    return tag, channels, sample_rate, bits, block_align


def _parse_smpl(smpl: bytes) -> tuple[tuple[Loop, ...], int | None, int]:
    """(loops, unity note, pitch fraction); a missing or short chunk gives none."""
    if len(smpl) < 36:
        return (), None, 0
    unity_note, pitch_fraction = struct.unpack_from("<II", smpl, 12)
    count = min(struct.unpack_from("<I", smpl, 28)[0], (len(smpl) - 36) // 24)
    loops = []
    for index in range(count):
        start, end = struct.unpack_from("<II", smpl, 36 + index * 24 + 8)
        loops.append(Loop(start, end + 1))  # smpl stores the last frame played
    return tuple(loops), unity_note, pitch_fraction


def _parse_cue(cue: bytes) -> dict[int, int]:
    if len(cue) < 4:
        return {}
    count = min(struct.unpack_from("<I", cue)[0], (len(cue) - 4) // 24)
    points = {}
    for index in range(count):
        offset = 4 + index * 24
        points[struct.unpack_from("<I", cue, offset)[0]] = struct.unpack_from(
            "<I", cue, offset + 20)[0]
    return points


def write_wav24(path: Path, frames: "numpy.ndarray", sample_rate: int, *,
                loops: tuple[tuple[int, int], ...] = (), unity_note: int | None = None) -> None:
    """24-bit PCM file from float frames (n, channels); loops are (start, end exclusive).

    Deterministic: plain rounding, no time stamps. A smpl chunk is written when there is
    a loop or a unity note (the loop end is stored inclusive, as the format wants).
    """
    import numpy as np

    frames = np.asarray(frames, dtype=np.float64)
    if frames.ndim == 1:
        frames = frames[:, None]
    channels = frames.shape[1]
    values = np.clip(np.rint(frames * 8388608.0), -8388608, 8388607).astype(np.int32)
    raw = values.reshape(-1).astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    block = 3 * channels
    fmt = struct.pack("<HHIIHH", 1, channels, sample_rate, sample_rate * block, block, 24)
    chunks = [(b"fmt ", fmt)]
    if loops or unity_note is not None:
        smpl = struct.pack("<9I", 0, 0, 10 ** 9 // sample_rate,
                           60 if unity_note is None else unity_note, 0, 0, 0, len(loops), 0)
        for index, (start, end) in enumerate(loops):
            smpl += struct.pack("<6I", index, 0, start, end - 1, 0, 0)
        chunks.append((b"smpl", smpl))
    chunks.append((b"data", raw))
    body = bytearray(b"WAVE")
    for name, payload in chunks:
        body += name + struct.pack("<I", len(payload)) + payload + b"\x00" * (len(payload) & 1)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + bytes(body))
