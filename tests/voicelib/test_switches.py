from tests.voicelib.builders import OdfBuilder
from voicelib.odf.reader import read_definition
from voicelib.organ.structure import build_structure
from voicelib.organ.switches import SwitchWalker, walk_pallets

KF, VDG = "Koppelflöte 8'", "Viola di Gamba 8'"


def stop(structure, name):
    return next(s for s in structure.stops if s.raw_name == name)


def rank_names(structure, pipes):
    return {structure.ranks[p.rank_id].name for p in pipes}


def test_walk_finds_stop_and_key_through_conditions(switch_set):
    doc = read_definition(switch_set.definition)
    stops, notes = SwitchWalker(doc).walk(switch_set.pallet_of(f"{VDG} (front)", 36))
    assert stops == {switch_set.stop_id(VDG), switch_set.stop_id(KF)}
    assert notes == {36}


def test_borrowed_bass_pipes_join_the_other_stop(switch_set):
    s = build_structure(read_definition(switch_set.definition))
    front = s.filtered_keys(stop(s, KF), "front")
    assert sorted(front) == [36, 37, 38, 39]
    assert rank_names(s, front[36]) == {f"{VDG} (front)"}
    assert rank_names(s, front[38]) == {f"{KF} (front)"}
    gamba = s.filtered_keys(stop(s, VDG), "front")
    assert all(rank_names(s, pipes) == {f"{VDG} (front)"} for pipes in gamba.values())


def test_tremmed_and_noise_ranks_are_dropped(switch_set):
    s = build_structure(read_definition(switch_set.definition))
    gamba = stop(s, VDG)
    # the walk finds them all; the noise pallet has no key, so its own note is used
    assert rank_names(s, gamba.keys[37]) == {
        f"{VDG} (front)", f"{VDG} (rear)", f"{VDG} (front, tremmed)", "Stop action noises"}
    assert rank_names(s, s.filtered_keys(gamba, "front")[37]) == {f"{VDG} (front)"}
    assert rank_names(s, s.filtered_keys(gamba, "rear")[37]) == {f"{VDG} (rear)"}
    assert not gamba.noise and s.perspectives() == ("front", "rear")


def test_cycle_does_not_hang(switch_set):
    doc = read_definition(switch_set.definition)
    walker = SwitchWalker(doc)
    for switch in doc.records("Switch"):
        stops, notes = walker.walk(switch.int("switch_id"))
        assert stops <= {1, 2} and notes <= {36, 37, 38, 39}
    assert walk_pallets(doc).keys() == {1, 2}


def network(tmp_path, links, stop_switch, key_switches=()):
    odf = OdfBuilder()
    odf.add("Stop", stop_id=1, switch_id=stop_switch)
    for switch_id, note in key_switches:
        odf.add("KeyboardKey", keyboard_id=1, switch_id=switch_id, note=note)
    for source, dest in links:
        attrs = {} if source is None else {"source_switch_id": source}
        odf.add("SwitchLinkage", dest_switch_id=dest, **attrs)
    return read_definition(odf.write(tmp_path / "net.xml"))


def test_every_member_of_a_cycle_gets_the_whole_result(tmp_path):
    doc = network(tmp_path, [(2, 1), (1, 2), (3, 2), (4, 1), (None, 1)], 3, [(4, 40)])
    found = (frozenset({1}), frozenset({40}))
    for order in ((1, 2), (2, 1)):
        walker = SwitchWalker(doc)
        assert [walker.walk(s) for s in order] == [found, found]


def test_long_chain_does_not_recurse(tmp_path):
    doc = network(tmp_path, [(i + 1, i) for i in range(1, 5000)], 5000)
    assert SwitchWalker(doc).walk(1) == (frozenset({1}), frozenset())


def test_expansion_stops_at_stop_and_key_switches(tmp_path):
    doc = network(tmp_path, [(2, 1), (3, 2), (4, 3)], 2, [(4, 40)])
    assert SwitchWalker(doc).walk(1) == (frozenset({1}), frozenset())


def test_stoprank_sets_unchanged_by_walk(mini_set):
    doc = read_definition(mini_set.definition)

    def keys(structure):
        return {s.stop_id: {k: [p.pipe_id for p in v] for k, v in s.keys.items()}
                for s in structure.stops}

    assert keys(build_structure(doc)) == keys(build_structure(doc, switch_walker=None))
