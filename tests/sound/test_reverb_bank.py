from sound.reverb.bank import NONE_ID, builtin_entries


def test_builtin_entries_order_and_ids():
    entries = builtin_entries()
    assert [e.id for e in entries] == ["builtin:small", "builtin:medium", "builtin:large"]
    assert [e.name for e in entries] == ["Small", "Medium", "Large"]
    assert {e.kind for e in entries} == {"builtin"}
    assert NONE_ID == "none"
