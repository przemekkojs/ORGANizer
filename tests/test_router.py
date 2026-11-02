import pytest

from midi import MidiDevice, MidiRouter, RoutingError


def test_unidirectional_and_bidirectional_routes():
    sent = []
    router = MidiRouter(sender=lambda device_id, message: sent.append((device_id, message)))
    device_a = MidiDevice("A", "a")
    device_b = MidiDevice("B", "b")
    route = router.add_route(device_a, device_b)
    router.set_midi_through(True)

    assert router.process_message(device_a, [0x90, 64, 100]) == 1
    assert sent == [("b", [0x90, 64, 100])]
    sent.clear()
    assert router.process_message(device_b, [0x90, 64, 100]) == 0

    router.set_route_bidirectional(route, True)
    assert router.process_message(device_b, [0x90, 64, 100]) == 1
    assert sent == [("a", [0x90, 64, 100])]


def test_routes_prevent_cycles_and_duplicate_forwarding():
    sent = []

    def record(device_id, message):
        sent.append((device_id, message))

    router = MidiRouter(sender=record)
    router.add_route("a", "b")
    router.add_route("b", "a")
    router.add_route("b", "c")
    router.add_route("a", "c")
    router.set_midi_through(True)

    assert router.process_message("a", [0xF8]) == 2
    recipients = [entry[0] for entry in sent]
    assert recipients.count("a") == 0
    assert recipients.count("b") == 1
    assert recipients.count("c") == 1


def test_router_rejects_duplicate_and_self_routes():
    router = MidiRouter()
    route = router.add_route("a", "b")

    with pytest.raises(RoutingError):
        router.add_route("a", "b")
    with pytest.raises(RoutingError):
        router.add_route("a", "a")
    router.remove_route(route)
    assert router.routes == ()


def test_router_forwards_each_octave_shift_for_note_messages_only():
    sent = []
    router = MidiRouter(
        sender=lambda device_id, message: sent.append((device_id, message))
    )
    router.add_route("keyboard-a", "keyboard-b", octave_shift=0)
    router.add_route("keyboard-a", "keyboard-b", octave_shift=-12)
    router.add_route("keyboard-a", "keyboard-b", octave_shift=12)
    router.set_midi_through(True)

    assert router.process_message("keyboard-a", [0x90, 60, 100]) == 3
    assert sent == [
        ("keyboard-b", [0x90, 60, 100]),
        ("keyboard-b", [0x90, 48, 100]),
        ("keyboard-b", [0x90, 72, 100]),
    ]
    sent.clear()

    assert router.process_message("keyboard-a", [0xB0, 7, 100]) == 1
    assert sent == [("keyboard-b", [0xB0, 7, 100])]


def test_router_tracks_mirror_settings_and_message_origin_metadata():
    sent = []
    router = MidiRouter(sender=lambda device_id, message: sent.append((device_id, message)))
    router.set_mirror_midi(False)
    assert router.mirror_midi is False
    router.set_mirror_midi(True, device_id="a")
    assert router.device_mirror_enabled("a") is True
    assert router.device_mirror_enabled("b") is False

    router.add_route("a", "b")
    router.set_midi_through(True)
    assert router.route_message("a", [0x90, 64, 100], origin="physical") == 1
    assert router.get_message_history()[-1]["origin"] == "physical"
    assert router.get_message_history()[-1]["source"] == "a"
    assert sent == [("b", [0x90, 64, 100])]
