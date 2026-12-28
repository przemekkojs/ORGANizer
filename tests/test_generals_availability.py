"""Generals matrix: which registers/couplers are marked "(Unavailable)".

Registers and couplers reach Hauptwerk through the virtual host port, so a
keyboard device without a physical MIDI OUT must not make them unavailable.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from organizer.services.organ_service import OrganService
from organizer.ui.panels.crescendo_panel import CrescendoPanel
from organizer.ui.panels.generals_panel import (
    GeneralsPanel,
    unavailable_register_ids,
)
from organizer.ui.widgets.generals_matrix import GeneralsMatrix


def _qt_app():
    return QApplication.instance() or QApplication([])


def _organ(tmp_path):
    service = OrganService(tmp_path / "organizer.json")
    great = service.add_keyboard("Great", "Manual", "great-device")
    pedal = service.add_keyboard("Pedal", "Pedal", "pedal-device")
    principal = service.add_voice(great.object_id, "Principal")
    bourdon = service.add_voice(pedal.object_id, "Bourdon")
    return service, great, pedal, principal, bourdon


class _FakeMidiService:
    """Keyboard devices are input-only (no OUT); the host port is up."""

    def __init__(self, host_up: bool = True) -> None:
        self._host_up = host_up

    def is_output_connected(self, device_id: str) -> bool:
        return False

    def host_available(self) -> bool:
        return self._host_up


class _Window(GeneralsPanel, CrescendoPanel):
    def __init__(self, organ_service, midi_service) -> None:
        self.organ_service = organ_service
        self.midi_service = midi_service
        self.generals_section = QWidget()
        self.generals_body = QVBoxLayout(self.generals_section)

    def _make_midi_assignable(self, *args) -> None:
        pass

    def _open_midi_assignment(self, *args) -> None:
        pass


def _route_labels(window) -> list[str]:
    return [
        label.text()
        for label in window.generals_matrix.findChildren(QLabel)
    ]


def test_input_only_keyboards_with_host_up_mark_nothing_unavailable(tmp_path):
    # Reproduces the bug through the real panel code path.
    _qt_app()
    service, *_ = _organ(tmp_path)
    service.create_general("Full")
    window = _Window(service, _FakeMidiService(host_up=True))

    window._render_generals()

    assert not any("(Unavailable)" in text for text in _route_labels(window))


def test_helper_ignores_keyboard_device_output(tmp_path):
    service, *_ = _organ(tmp_path)
    voices, couplers = unavailable_register_ids(
        service.state, host_available=True
    )
    assert voices == set()
    assert couplers == set()


def test_voice_assigned_to_no_keyboard_is_unavailable(tmp_path):
    service, great, _, principal, bourdon = _organ(tmp_path)
    for keyboard in service.state.keyboards:
        if bourdon.voice_id in (keyboard.voice_ids or []):
            keyboard.voice_ids.remove(bourdon.voice_id)
    voices, couplers = unavailable_register_ids(
        service.state, host_available=True
    )
    assert voices == {bourdon.voice_id}
    assert couplers == set()


def test_coupler_with_missing_keyboard_is_unavailable(tmp_path):
    service, great, pedal, *_ = _organ(tmp_path)
    pedal_couplers = {
        coupler.key
        for coupler in service.state.couplers
        if pedal.object_id in (coupler.source_id, coupler.destination_id)
    }
    assert pedal_couplers
    service.state.keyboards = [
        keyboard
        for keyboard in service.state.keyboards
        if keyboard.object_id != pedal.object_id
    ]
    _, couplers = unavailable_register_ids(service.state, host_available=True)
    assert pedal_couplers <= couplers
    assert all(pedal.object_id in key[:2] for key in couplers)


def test_host_down_marks_everything_unavailable(tmp_path):
    service, *_ = _organ(tmp_path)
    voices, couplers = unavailable_register_ids(
        service.state, host_available=False
    )
    assert voices == set(service.state.voices)
    assert couplers == {coupler.key for coupler in service.state.couplers}


def test_panel_marks_registers_unavailable_when_host_is_down(tmp_path):
    _qt_app()
    service, *_ = _organ(tmp_path)
    service.create_general("Full")
    window = _Window(service, _FakeMidiService(host_up=False))

    window._render_generals()

    assert any("Principal" in text and "(Unavailable)" in text
               for text in _route_labels(window))


class _EngineMidiService(_FakeMidiService):
    """The host port is down but the built-in sound engine plays."""

    def __init__(self) -> None:
        super().__init__(host_up=False)

    def registers_available(self) -> bool:
        return True


def test_engine_on_makes_registers_available_without_host(tmp_path):
    _qt_app()
    service, *_ = _organ(tmp_path)
    service.create_general("Full")
    window = _Window(service, _EngineMidiService())

    window._render_generals()

    texts = _route_labels(window)
    assert any(text.startswith("Principal") for text in texts)
    assert not any("(Unavailable)" in text for text in texts)


def test_matrix_labels_have_no_suffix_when_nothing_unavailable(tmp_path):
    _qt_app()
    service, _, _, principal, _ = _organ(tmp_path)
    general = service.create_general("Full")
    matrix = GeneralsMatrix()
    matrix.render([("Great", [principal])], [], [], [general], set(), set(), None)

    texts = [label.text() for label in matrix.findChildren(QLabel)]
    assert any(text.startswith("Principal") for text in texts)
    assert not any("(Unavailable)" in text for text in texts)
