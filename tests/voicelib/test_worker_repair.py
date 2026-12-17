from voicelib.worker_repair import library_snapshot, repair_after_kill


def folder(root, name, files=()):
    path = root / name
    path.mkdir()
    for file in files:
        (path / file).write_text("x")
    return path


def test_new_tmp_folders_are_removed_old_ones_kept(tmp_path):
    folder(tmp_path, ".tmp-old")
    before = library_snapshot(tmp_path)
    folder(tmp_path, ".tmp-new", ["a.wav"])
    folder(tmp_path, "caen-front", ["import.json"])
    actions = repair_after_kill(tmp_path, before, None)
    assert not (tmp_path / ".tmp-new").exists()
    assert (tmp_path / ".tmp-old").exists() and (tmp_path / "caen-front").exists()
    assert actions == ["removed .tmp-new"]


def test_kill_during_replace_restores_the_old_folder(tmp_path):
    before = library_snapshot(tmp_path)
    folder(tmp_path, ".trash-x", ["import.json"])
    actions = repair_after_kill(tmp_path, before, "caen-front")
    assert (tmp_path / "caen-front" / "import.json").exists()
    assert not (tmp_path / ".trash-x").exists()
    assert any("restored caen-front" in a for a in actions)


def test_replace_folder_still_there_is_left_alone(tmp_path):
    before = library_snapshot(tmp_path)
    folder(tmp_path, "caen-front", ["import.json"])
    folder(tmp_path, ".trash-x", ["import.json"])
    repair_after_kill(tmp_path, before, "caen-front")
    assert (tmp_path / ".trash-x").exists()


def test_ambiguous_trash_is_left_alone(tmp_path):
    before = library_snapshot(tmp_path)
    folder(tmp_path, ".trash-a")
    folder(tmp_path, ".trash-b")
    actions = repair_after_kill(tmp_path, before, "caen-front")
    assert not (tmp_path / "caen-front").exists()
    assert (tmp_path / ".trash-a").exists() and (tmp_path / ".trash-b").exists()
    assert len(actions) == 1 and ".trash-a" in actions[0] and ".trash-b" in actions[0]


def test_missing_root_is_fine(tmp_path):
    assert library_snapshot(tmp_path / "nope") == frozenset()
    assert repair_after_kill(tmp_path / "nope", frozenset(), None) == []
