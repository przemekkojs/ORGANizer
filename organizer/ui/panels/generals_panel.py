"""Generals tab: register generals matrix and actions.

Mixed into MainWindow; methods operate on the window's state and
widgets so they stay callable as ``MainWindow.<method>``."""

import json

from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from organizer.models import piston_id, playing_aid_controls, sostenuto_controls

from organizer.ui.render_scope import Panel
from organizer.ui.dialogs.messages import ask_text
from organizer.ui.dialogs.confirm_delete_dialog import confirm_delete
from organizer.ui.widgets.generals_matrix import GeneralsMatrix


def unavailable_register_ids(
    state, host_available: bool
) -> tuple[set[int], set[tuple[str, str, int]]]:
    """Voice IDs and coupler keys a General cannot drive.

    Registers and couplers are played by the host (Hauptwerk) through the
    virtual port, so a keyboard device's physical MIDI OUT is irrelevant.
    A voice is unavailable when no keyboard carries it, a coupler when
    either of its keyboards is missing, and everything when the host
    port is down."""
    if not host_available:
        return (
            set(state.voices),
            {coupler.key for coupler in state.couplers},
        )
    assigned = {
        voice_id
        for keyboard in state.keyboards
        for voice_id in keyboard.voice_ids or []
    }
    keyboard_ids = {keyboard.object_id for keyboard in state.keyboards}
    return (
        {voice_id for voice_id, voice in state.voices.items()
         if voice_id not in assigned or voice.locked},
        {
            coupler.key
            for coupler in state.couplers
            if coupler.source_id not in keyboard_ids
            or coupler.destination_id not in keyboard_ids
        },
    )


class GeneralsPanel:
    def _render_generals(self) -> None:
        state = self.organ_service.state
        guidance = QLabel(
            "Activating a General temporarily overrides the instrument state; "
            "manual register and coupler controls remain unchanged."
        )
        guidance.setWordWrap(True)
        self.generals_body.addWidget(guidance)
        self.generals_body.addWidget(self._pistons_card())
        # The built-in sound engine makes registers available without the
        # host port (``registers_available``); older services only know the host.
        registers_available = getattr(
            self.midi_service,
            "registers_available",
            self.midi_service.host_available,
        )
        unavailable_voice_ids, unavailable_coupler_keys = (
            unavailable_register_ids(state, registers_available())
        )
        couplers = self._crescendo_couplers()

        matrix = GeneralsMatrix(self.generals_section)
        matrix.trigger_requested.connect(self._trigger_general)
        matrix.assignment_requested.connect(self._open_midi_assignment)
        matrix.delete_requested.connect(self._delete_general)
        matrix.name_changed.connect(self._rename_general)
        matrix.route_state_changed.connect(self._set_general_route_state)
        matrix.render(
            self._crescendo_voice_sections(),
            self._crescendo_unassigned_voices(),
            couplers,
            state.generals,
            unavailable_voice_ids,
            unavailable_coupler_keys,
            self.organ_service.active_general_id,
            tremolos=self._crescendo_tremolo_rows(),
            **self._matrix_aux_rows(),
        )
        self.generals_matrix = matrix
        self.generals_body.addWidget(matrix)

    def _pistons_card(self) -> QGroupBox:
        """The fixed pistons, GC and RV: press them and assign MIDI to them."""
        organ = self.organ_service
        card = QGroupBox("Pistons")
        card.setObjectName("pistons")
        rows = QVBoxLayout(card)
        row = QHBoxLayout()
        rows.addLayout(row)
        for control_id, label in playing_aid_controls().items():
            kind, _, rest = control_id.partition(":")
            name = (json.loads(rest)[0] if kind == "piston"
                    else "gc" if kind == "general-coupler" else "rv")
            button = QPushButton(name.upper())
            button.setObjectName(f"piston-assign-{name}")
            button.setToolTip(label)
            if kind == "piston":
                button.setCheckable(True)
                button.setChecked(organ.active_piston == name)
                button.clicked.connect(
                    lambda _checked=False, piston=name: self._trigger_piston(piston))
            elif kind == "general-coupler":
                button.setCheckable(True)
                button.setChecked(organ.general_coupler_on)
                button.clicked.connect(
                    lambda _checked=False: self._toggle_general_coupler())
            else:
                button.clicked.connect(
                    lambda _checked=False, cid=control_id: (
                        self._random_voices(),
                        self.midi_service.pulse_control_output(cid),
                    ))
            self._make_midi_assignable(button, control_id, label)
            row.addWidget(button)
        row.addStretch(1)
        row = QHBoxLayout()
        rows.addLayout(row)
        by_id = {k.object_id: k for k in organ.state.keyboards}
        for control_id, label in sostenuto_controls(organ.state).items():
            keyboard_id = json.loads(control_id.partition(":")[2])[0]
            keyboard = by_id[keyboard_id]
            button = QPushButton(f"Sost. {keyboard.name}")
            button.setObjectName(f"piston-assign-sostenuto-{keyboard_id}")
            button.setToolTip(label)
            button.setCheckable(True)
            button.setChecked(keyboard.sostenuto_on)
            button.clicked.connect(
                lambda _checked=False, kid=keyboard_id: self._toggle_sostenuto(kid))
            self._make_midi_assignable(button, control_id, label)
            row.addWidget(button)
        row.addStretch(1)
        return card

    def _toggle_sostenuto(self, keyboard_id: str) -> None:
        keyboard = next(
            k for k in self.organ_service.state.keyboards
            if k.object_id == keyboard_id)
        self._perform(lambda: self.organ_service.set_sostenuto(
            keyboard_id, not keyboard.sostenuto_on))
        self.midi_service.sync_couplers()
        self._refresh(Panel.GENERALS)

    def _trigger_piston(self, name: str) -> None:
        organ = self.organ_service
        self._trigger_general(piston_id(name), organ.active_piston != name)
        self.midi_service.sync_couplers()

    def _toggle_general_coupler(self) -> None:
        organ = self.organ_service
        self._perform(
            lambda: organ.set_general_coupler(not organ.general_coupler_on))
        self.midi_service.sync_couplers()
        self._refresh(Panel.GENERALS)

    def _add_general(self) -> None:
        name, accepted = ask_text(
            self,
            "Add General",
            "General name:",
            text=f"General {len(self.organ_service.state.generals) + 1}",
        )
        if accepted and self._perform(
            lambda: self.organ_service.create_general(name)
        ):
            self._refresh(Panel.GENERALS)

    def _rename_general(self, general_id: str, name: str) -> None:
        self._perform(
            lambda: self.organ_service.rename_general(general_id, name)
        )
        self._refresh(Panel.GENERALS)

    def _set_general_route_state(
        self,
        general_id: str,
        route_kind: str,
        route_id: object,
        enabled: bool,
    ) -> None:
        if route_kind == "voice" and isinstance(route_id, int):
            operation = lambda: self.organ_service.set_general_voice_state(
                general_id, route_id, enabled
            )
        elif (
            route_kind == "coupler"
            and isinstance(route_id, tuple)
            and len(route_id) in (3, 4)
            and isinstance(route_id[0], str)
            and isinstance(route_id[1], str)
            and isinstance(route_id[2], int)
            and not isinstance(route_id[2], bool)
        ):
            key = (route_id[0], route_id[1], route_id[2])
            operation = lambda: self.organ_service.set_general_coupler_state(
                general_id, key, enabled
            )
        elif route_kind == "tremolo" and isinstance(route_id, str):
            operation = lambda: self.organ_service.set_general_tremolo_state(
                general_id, route_id, enabled
            )
        elif route_kind == "aux" and isinstance(route_id, str):
            operation = lambda: self.organ_service.set_general_aux_state(
                general_id, route_id, enabled
            )
        else:
            self._show_error("Invalid General register or coupler.")
            self._refresh(Panel.GENERALS)
            return
        if not self._perform(operation):
            # Reset the matrix checkbox to the unchanged route.
            self._refresh(Panel.GENERALS)

    def _trigger_general(self, general_id: str, enabled: bool) -> None:
        previous = self._crescendo_state_snapshot()
        if not self._perform(
            lambda: self.organ_service.set_general_active(general_id, enabled)
        ):
            self._refresh(Panel.GENERALS)
            return
        self._sync_crescendo_outputs(previous)
        # The active General in the matrix; Registers coupler 'General' boxes.
        self._refresh(Panel.GENERALS, Panel.VOICES)

    def _delete_general(self, general_id: str) -> None:
        general = next(
            (
                item
                for item in self.organ_service.state.generals
                if item.general_id == general_id
            ),
            None,
        )
        if general is None or not confirm_delete(
            self, general.name, "General"
        ):
            return
        previous = self.organ_service.effective_state_snapshot()
        if self._perform(
            lambda: self.organ_service.delete_general(general_id)
        ):
            self._perform(
                lambda: self.organ_service.flush_effective_changes(previous)
            )
            # Matrix column; an active General's Registers coupler boxes.
            self._refresh(Panel.GENERALS, Panel.VOICES)
