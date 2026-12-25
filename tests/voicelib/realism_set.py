"""A small organ with a recorded tremulant, several loops and noise ranks."""
from pathlib import Path

from tests.voicelib.builders import OdfBuilder, write_wav

_SR, _FRAMES = 48000, 4800
# three loops; the longest is (1000, 4800)
LOOPS = [(1000, 4799), (1200, 2399), (2400, 3999)]
NOTES = range(36, 40)
# rank id: (name, notes, kind)
_RANKS = {
    1: ("Front: Principal 8", NOTES, "pipe"),
    2: ("Principal 8 (front, tremmed)", range(36, 39), "tremmed"),
    11: ("41.  P Key Action Attack", range(36, 38), "press"),
    12: ("42.  P Key Action Release", range(36, 38), "blank-release"),
    13: ("43.  I Key Action Attack", NOTES, "press"),
    14: ("44.  I Key Action Release", NOTES, "press"),
    15: ("49.  Stop Action Attack", range(36, 39), "press"),
    16: ("50.  Stop Action Release", range(36, 39), "press"),
    17: ("51.  Noises", range(36, 38), "mixed"),
}
_MIXED = {36: "Ambient.wav", 37: "Blower.wav"}


def make_realism_set(root: Path, *, loops=LOOPS) -> Path:
    """The definition's path; samples are in package 000905."""
    root = Path(root)
    (root / "OrganDefinitions").mkdir(parents=True, exist_ok=True)
    definition = root / "OrganDefinitions" / "Real.Organ_Hauptwerk_xml"
    package = root / "OrganInstallationPackages" / "000905"
    odf = OdfBuilder()
    odf.general(Identification_Name="Real", Identification_UniqueOrganID="9005",
                OrganInfo_Builder="Test", Control_OrganDefinitionSupplierID="5",
                Control_OrganDefinitionSupplierName="Test")
    odf.add("RequiredInstallationPackage", package_id=905, name="Real")
    for keyboard_id, name in ((1, "Pedal"), (2, "I Manual")):
        odf.add("Keyboard", keyboard_id=keyboard_id, name=name, key_count=4, first_note=36,
                division_id=keyboard_id)
        odf.add("Division", division_id=keyboard_id, name=name)
        for note in NOTES:
            odf.add("DivisionInput", division_id=keyboard_id,
                    switch_id=keyboard_id * 1000 + note, note=note)
    odf.add("Stop", stop_id=1, name="Principal 8", division_id=2, switch_id=501)
    for rank_id in (1, 2):
        odf.add("StopRank", stop_id=1, rank_id=rank_id)

    counter = [0]

    def sample(path, level, smpl_loops=None, frames=_FRAMES):
        counter[0] += 1
        target = package / path
        target.parent.mkdir(parents=True, exist_ok=True)
        extra = {"loops": smpl_loops} if smpl_loops else {}
        write_wav(target, [level * ((i % 48) - 24) / 24 for i in range(frames)], bits=16,
                  **extra)
        odf.add("Sample", sample_id=counter[0], package_id=905, path=path)
        return counter[0]

    uid = [100]

    def attack(layer_id, sample_id, **attrs):
        uid[0] += 1
        odf.add("Pipe_SoundEngine01_AttackSample", uid=uid[0], layer_id=layer_id,
                sample_id=sample_id, start_type=4, end_type=6, **attrs)

    def release(layer_id, sample_id):
        uid[0] += 1
        odf.add("Pipe_SoundEngine01_ReleaseSample", uid=uid[0], layer_id=layer_id,
                sample_id=sample_id, start_type=4)

    pipe_id = 0
    for rank_id, (name, notes, kind) in _RANKS.items():
        odf.add("Rank", rank_id=rank_id, name=name)
        for note in notes:
            pipe_id += 1
            pipe = {"pipe_id": pipe_id, "rank_id": rank_id, "note": note}
            if kind in ("pipe", "tremmed"):
                pipe["harmonic"] = 8
            odf.add("Pipe_SoundEngine01", **pipe)
            odf.add("Pipe_SoundEngine01_Layer", layer_id=pipe_id, pipe_id=pipe_id)
            base = f"r{rank_id}/{note:03d}"
            if kind == "pipe":
                attack(pipe_id, sample(f"{base}.wav", 0.4, loops))
                release(pipe_id, sample(f"{base}-rel.wav", 0.3))
            elif kind == "tremmed":
                attack(pipe_id, sample(f"{base}.wav", 0.5, loops))
                release(pipe_id, sample(f"{base}-rel.wav", 0.2))
            elif kind == "press":
                attack(pipe_id, sample(f"{base}.wav", 0.1, frames=480))
            elif kind == "blank-release":
                attack(pipe_id, sample(f"{base}-BlankLoop.wav", 0.0, [(0, 99)], frames=100))
                release(pipe_id, sample(f"{base}-real.wav", 0.15, frames=600))
            else:
                attack(pipe_id, sample(f"Noises/{_MIXED[note]}", 0.2, [(100, 2000)]))
    odf.write(definition)
    return definition
