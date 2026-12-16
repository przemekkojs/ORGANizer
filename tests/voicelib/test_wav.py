import pytest

from tests.voicelib.builders import write_wav
from voicelib.wav import Loop, UnsupportedAudio, read_frames, read_wav_info


def test_pcm24_stereo_with_loop_and_smpl(tmp_path):
    p = write_wav(tmp_path / "a.wav", [(0.1, -0.1)] * 1000, bits=24, channels=2,
                  loops=[(100, 899)], unity_note=57, pitch_fraction=2**31)
    info = read_wav_info(p)
    assert (info.format_tag, info.channels, info.bits, info.sample_rate) == (1, 2, 24, 48000)
    assert info.frames == 1000 and info.loops == (Loop(100, 900),)
    assert info.unity_note == 57 and info.pitch_fraction == 2**31
    assert info.path == p and info.block_align == 6 and not info.truncated
    assert info.file_size == p.stat().st_size


def test_odd_chunk_padding_and_fmt_after_data(tmp_path):
    p = write_wav(tmp_path / "b.wav", [0.0] * 10, odd_junk=True,
                  chunk_order=("JUNK", "data", "smpl", "fmt "), loops=[(2, 5)])
    info = read_wav_info(p)
    assert info.frames == 10 and info.loops == (Loop(2, 6),)


def test_extensible_float_mono(tmp_path):
    p = write_wav(tmp_path / "c.wav", [0.5] * 8, bits=32, float32=True, extensible=True)
    info = read_wav_info(p)
    assert info.format_tag == 3 and info.channels == 1
    assert read_frames(p, info, 0, 8)[:, 0].tolist() == [0.5] * 8


@pytest.mark.parametrize("bits", [16, 24, 32])
def test_read_frames_scales_pcm(tmp_path, bits):
    p = write_wav(tmp_path / "s.wav", [(0.0, 0.0), (0.5, -0.5), (-1.0, 0.25)],
                  bits=bits, channels=2)
    frames = read_frames(p, read_wav_info(p), 1, 10)  # count past the end is clamped
    assert frames.dtype.name == "float32" and frames.shape == (2, 2)
    assert frames.tolist() == [[0.5, -0.5], [-1.0, 0.25]]


def test_cue_points_are_frames(tmp_path):
    p = write_wav(tmp_path / "d.wav", [0.0] * 100, cues={1: 40})
    info = read_wav_info(p)
    assert info.cues == {1: 40}
    assert info.loops == () and info.unity_note is None and info.pitch_fraction == 0


def test_truncated_data_is_clamped_and_flagged(tmp_path):
    p = write_wav(tmp_path / "e.wav", [0.0] * 100, bits=16, declared_data_bytes=1000)
    info = read_wav_info(p)
    assert info.frames == 100 and info.truncated


@pytest.mark.parametrize("head", [b"\xff\xff\xff\xffHPW3", b"RIFF\x00\x00\x00\x00WAVX", b""])
def test_not_a_wave_raises_unsupported(tmp_path, head):
    p = tmp_path / "x.wav"
    p.write_bytes(head + b"\x00" * 64)
    with pytest.raises(UnsupportedAudio):
        read_wav_info(p)


@pytest.mark.parametrize("bits", [8, 20])
def test_unsupported_bit_depth_raises(tmp_path, bits):
    p = write_wav(tmp_path / "f.wav", [0.0] * 10, bits=bits)
    with pytest.raises(UnsupportedAudio) as error:
        read_wav_info(p)
    assert error.value.reason == f"{bits}-bit PCM"


@pytest.mark.parametrize("chunk, reason", [(b"fmt ", "no fmt chunk"),
                                           (b"data", "no data chunk")])
def test_missing_chunk_raises(tmp_path, chunk, reason):
    p = write_wav(tmp_path / "g.wav", [0.0] * 10)
    p.write_bytes(p.read_bytes().replace(chunk, b"skip"))
    with pytest.raises(UnsupportedAudio) as error:
        read_wav_info(p)
    assert error.value.reason == reason
