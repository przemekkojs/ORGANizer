from organizer.models import OrganState
from organizer.models.aux_registers import accessory_key, couple_key, keys_for, stop_key
from organizer.services.organ_service import OrganService


def _organ(tmp_path):
    organ = OrganService(tmp_path / "organizer.json")
    manual = organ.add_keyboard("Great", "Manual", "a")
    pedal = organ.add_keyboard("Pedal", "Pedal", "b")
    return organ, manual, pedal


def _accessories(organ, keyboard):
    prefix, suffix = "acc:", f":{keyboard.object_id}"
    return {k[len(prefix):-len(suffix)] for k in organ.state.aux
            if k.startswith(prefix) and k.endswith(suffix)}


def test_each_keyboard_offers_the_accessories_that_fit_it(tmp_path):
    organ, manual, pedal = _organ(tmp_path)
    assert _accessories(organ, manual) == {
        "zimbelstern", "glocken", "celesta", "xylophone", "bells"}
    assert _accessories(organ, pedal) == {"zimbelstern", "orage", "grancassa", "bells"}
    assert set(keys_for(organ.state.keyboards)) == set(organ.state.aux)
    assert stop_key(257) == "stop:257"
    assert {couple_key(manual.object_id), couple_key(pedal.object_id),
            stop_key(256), stop_key(260)} <= set(organ.state.aux)


def test_ensure_aux_is_idempotent_and_drops_removed_keyboards(tmp_path):
    organ, manual, pedal = _organ(tmp_path)
    before = dict(organ.state.aux)
    organ.state.ensure_aux()
    assert organ.state.aux == before and all(organ.state.aux[k] is v for k, v in before.items())
    organ.remove_keyboard(manual.object_id)
    assert not [k for k in organ.state.aux if manual.object_id in k]
    assert accessory_key("orage", pedal.object_id) in organ.state.aux


def test_aux_switch_notifies_once_and_not_under_a_general(tmp_path):
    organ, manual, _pedal = _organ(tmp_path)
    key = accessory_key("glocken", manual.object_id)
    heard = []
    remove = organ.add_aux_listener(heard.append)
    assert organ.aux_enabled(key) is False
    assert organ.set_aux_enabled(key, True) is True
    assert organ.set_aux_enabled(key, True) is False
    assert heard == [key] and organ.aux_enabled(key) and organ.aux_effective(key)
    organ.state.aux[key].general_enabled = True
    organ.set_aux_enabled(key, False)
    assert heard == [key] and organ.aux_effective(key)
    remove()


def test_unknown_key_is_refused(tmp_path):
    organ, _manual, _pedal = _organ(tmp_path)
    try:
        organ.set_aux_enabled("acc:glocken:nope", True)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_fixed_voices_are_voices_with_their_own_ids(tmp_path):
    organ, _manual, _pedal = _organ(tmp_path)
    voice = organ.state.voice(257)
    assert (voice.name, voice.footage, voice.voice_type.value) == ("Chamade", "8", "reed")
    assert sorted(organ.state.fixed_voices) == list(range(256, 268))
    assert 257 not in organ.state.voices and organ.state.voice(999) is None
    organ.set_voice_width(257, 40)
    organ.set_voice_synth(257, {"brightness": 0.3})
    assert voice.width == 40 and voice.synth == {"brightness": 0.3}
    # The section's stops exist without any keyboard; the rest comes with one.
    assert sorted(OrganState().aux) == ["couple:all", "floating:bass", "floating:melody"] + [
        stop_key(voice_id) for voice_id in range(256, 261)]
