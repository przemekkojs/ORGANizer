from tests.voicelib.compass_lib import VOICE, make_voice_library
from tools.dev import compass_listen
from voicelib.wav import read_wav_info


def test_tool_writes_pairs(tmp_path):
    library = make_voice_library(tmp_path / "lib", keys=range(66, 90), seconds=1.2)
    out = tmp_path / "out"
    lines = compass_listen.run(library.root / VOICE, out, [0.0, 1.0], 1.0)
    pairs = (out / "pairs.txt").read_text("utf-8")
    assert len(lines) == 6 and "envelope error" in pairs
    names = {p.name for p in out.glob("*.wav")}
    assert "89-real.wav" in names or any(n.endswith("-real.wav") for n in names)
    assert any("-gen-s0.wav" in n for n in names) and any("-gen-s1.wav" in n for n in names)
    info = read_wav_info(next(out.glob("*-gen-s1.wav")))
    assert info.bits == 24 and info.frames > 0
    assert not (out / ".work").exists()
    assert not (library.root / "imp" / "audio" / "generated").exists()  # library untouched
    for line in lines:
        assert "nan" not in line
