"""The Floating Division and accessories as the sound engine gets them."""
import pytest

import edition
from organizer.models.aux_registers import accessory_key, couple_key, stop_key
from organizer.models.sample_ref import SampleVoiceRef
from sound.protocol import (Feed, FullSync, SectionChanged, SectionEntry,
                            UnisonNote, VoiceAdded, VoiceChanged)
from tests.test_sound_service import Setup, wait_for

FIXED = range(256, 268)


@pytest.fixture
def setup(tmp_path):
    s = Setup(tmp_path)
    s.pedal = s.organ.add_keyboard("Pedal", "Pedal", "pedal")
    yield s
    s.service.shutdown()


def _on(setup, *keys):
    for key in keys:
        setup.organ.set_aux_enabled(key, True)


def _sections(setup, count=1):
    assert wait_for(lambda: len(setup.process.messages(SectionChanged)) >= count)
    return setup.process.messages(SectionChanged)[-1].entries


def test_pedal_bells_feed_their_range_an_octave_up(setup):
    setup.run()
    _on(setup, accessory_key("bells", setup.pedal.object_id))
    assert _sections(setup) == (
        SectionEntry(267, (Feed(setup.pedal.channel, 36, 67, 12),)),)


def test_one_accessory_on_two_keyboards_has_two_feeds(setup):
    setup.run()
    _on(setup, accessory_key("bells", setup.great.object_id),
        accessory_key("bells", setup.pedal.object_id))
    assert _sections(setup, 2) == (SectionEntry(267, (
        Feed(setup.great.channel, 48, 79, 0),
        Feed(setup.pedal.channel, 36, 67, 12))),)


def test_a_stop_needs_to_be_on_and_coupled(setup):
    setup.run()
    _on(setup, stop_key(257))  # coupled to nothing
    _on(setup, couple_key(setup.great.object_id))
    assert _sections(setup) == (SectionEntry(257, (Feed(setup.great.channel, direct=True),)),)
    setup.organ.set_aux_enabled(stop_key(257), False)
    assert _sections(setup, 2) == ()


def test_a_drone_is_fed_with_no_key(setup):
    setup.run()
    _on(setup, accessory_key("orage", setup.pedal.object_id))
    assert [entry.voice_id for entry in _sections(setup)] == [262]


def test_a_crescendo_or_general_switches_the_section(setup):
    setup.run()
    key = accessory_key("glocken", setup.great.object_id)
    general = setup.organ.create_general("Full")
    setup.organ.set_general_aux_state(general.general_id, key, True)
    setup.organ.set_general_active(general.general_id, True)
    setup.service.poll()
    assert [entry.voice_id for entry in _sections(setup)] == [263]


def test_full_sync_carries_the_fixed_voices_and_the_section(setup):
    _on(setup, accessory_key("celesta", setup.great.object_id))
    setup.run()
    assert wait_for(lambda: setup.process.messages(FullSync))
    sync = setup.process.messages(FullSync)[-1]
    voices = {voice.voice_id: voice for voice in sync.voices}
    assert set(FIXED) <= set(voices)
    assert all(voices[i].synthesized for i in FIXED)
    assert (voices[257].name, voices[257].footage, voices[257].voice_type) == (
        "Chamade", "8", "reed")
    assert [entry.voice_id for entry in sync.section] == [264]
    assert not any(i in FIXED for _kb, _ch, ids in sync.keyboards.keyboards
                   for i in ids)
    assert not set(FIXED) & set(sync.drawn.drawn_voice_ids)
    setup.service.poll()
    assert not setup.process.messages(SectionChanged)  # nothing changed since


def test_in_sampler_mode_only_a_stop_is_synthesized_without_a_sample(setup):
    setup.run()
    setup.organ.set_voice_sample(256, SampleVoiceRef("lib", "a.voice"))
    setup.set_mode("sampler")
    assert wait_for(lambda: len(setup.process.messages(FullSync)) >= 2)
    voices = {v.voice_id: v for v in setup.process.messages(FullSync)[-1].voices}
    assert not voices[256].synthesized and voices[256].sample is not None
    assert voices[257].synthesized and voices[260].synthesized
    # No synthetic Zimbelstern or bells in Sampler mode.
    assert not any(voices[i].synthesized for i in range(261, 268))
    assert setup.service.voice_silence(257) is None
    assert setup.service.voice_silence(263) == "no-sample"


def test_a_changed_fixed_voice_is_sent(setup):
    setup.run()
    setup.organ.set_voice_width(260, 30)
    setup.service.poll()
    assert wait_for(lambda: any(
        m.voice_id == 260 and m.width == 30
        for m in setup.process.messages(VoiceChanged)))
    assert not setup.process.messages(VoiceAdded)


def test_unison_notes_are_forwarded_only_when_ready(setup):
    def play(on):
        for listener in list(setup.driver.unison_listeners):
            listener(1, 60, on)

    setup.service.start()
    play(True)
    setup.process.started()
    setup.service.poll()
    play(False)
    assert wait_for(lambda: setup.process.messages(UnisonNote))
    assert setup.process.messages(UnisonNote) == [UnisonNote(1, 60, False)]
    setup.service.shutdown()
    assert setup.driver.unison_listeners == []


def test_availability_follows_the_engine(setup, monkeypatch):
    key = stop_key(256)
    assert setup.organ.aux_available(key)
    setup.organ.state.engine_mode = "off"
    assert not setup.organ.aux_available(key)
    setup.organ.state.engine_mode = "synth"
    monkeypatch.setattr(edition, "SYNTH", False)
    monkeypatch.setattr(edition, "SAMPLER", False)
    assert not setup.organ.aux_available(key)
    with pytest.raises(ValueError):
        setup.organ.aux_available("acc:glocken:nope")


def test_the_floating_bass_and_melody_mark_the_stops_feeds_only(setup):
    setup.run()
    _on(setup, stop_key(257), couple_key(setup.great.object_id),
        accessory_key("bells", setup.great.object_id), "floating:bass", "floating:melody")
    expected = (
        SectionEntry(257, (Feed(setup.great.channel, direct=True, bass=True, melody=True),)),
        SectionEntry(267, (Feed(setup.great.channel, 48, 79, 0),)))
    assert wait_for(lambda: setup.process.messages(SectionChanged)[-1:]
                    and setup.process.messages(SectionChanged)[-1].entries == expected)


def test_a_switched_off_division_feeds_no_stops(setup):
    setup.run()
    _on(setup, stop_key(257), couple_key(setup.great.object_id),
        accessory_key("orage", setup.pedal.object_id))
    assert [e.voice_id for e in _sections(setup, 2)] == [257, 262]

    def sent(expected):
        setup.service.sync_section()
        return wait_for(lambda: [
            e.voice_id for e in setup.process.messages(SectionChanged)[-1].entries
        ] == expected)

    setup.organ.set_floating_enabled(False)
    assert sent([262])
    setup.organ.set_floating_enabled(True)
    assert sent([257, 262])
