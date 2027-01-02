"""The context menu of a Floating Division or accessory switch."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMenu

import edition
from organizer.models import midi_control_id
from organizer.ui.render_scope import Panel
from sound.section import ACCESSORIES, fixed

_ASSIGN = "Assign MIDI..."
_SAMPLES = "Samples..."
_PARAMETERS = "Parameters..."
_SAMPLE_VOICE = "Sample voice..."


def _accessory(key: str):
    """The accessory a key switches, else None."""
    kind, _, rest = key.partition(":")
    if kind != "acc":
        return None
    name = rest.partition(":")[0]
    return next(item for item in ACCESSORIES if item.key == name)


def _stop_voice(window, key: str):
    """The floating stop's voice a key switches, else None."""
    kind, _, rest = key.partition(":")
    return window.organ_service.state.voice(int(rest)) if kind == "stop" else None


def _control_name(window, key: str) -> str:
    kind, _, rest = key.partition(":")
    if kind == "stop":
        item = fixed(int(rest))
        return f"{item.name} {item.footage}'"
    if kind == "floating":
        return f"Floating Division {'bass' if rest == 'bass' else 'melody'}"
    keyboard_id = key.rsplit(":", 1)[1]
    keyboard = next((k.name for k in window.organ_service.state.keyboards
                     if k.object_id == keyboard_id), "?")
    if kind == "couple":
        return f"Floating Division to {keyboard}"
    return f"{_accessory(key).name} ({keyboard})"


def aux_menu_actions(window, key: str) -> list[str]:
    actions = [_ASSIGN]
    sampler = edition.SAMPLER and window.sound_service.engine_mode == "sampler"
    if sampler and _accessory(key) is not None:
        actions.append(_SAMPLES)
    voice = _stop_voice(window, key)
    if voice is not None:
        # A stop is synthesized in Synth mode and while it has no sample.
        synthesized = not sampler or voice.sample is None
        if synthesized and edition.SYNTH and edition.VOICE_PARAMS:
            actions.append(_PARAMETERS)
        if sampler:
            actions.append(_SAMPLE_VOICE)
    return actions


def _choose_samples(window, key: str) -> None:
    from organizer.ui.dialogs.aux_sample_dialog import AuxSampleDialog

    item = _accessory(key)
    voice = window.organ_service.state.voice(item.voice_id)
    root, _limit = window._sampler_preferences()
    dialog = AuxSampleDialog(root, item.voice_id, voice.percussion or voice.sample, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        ref = dialog.result_ref()
    finally:
        dialog.deleteLater()
    if window._perform(lambda: window.organ_service.set_accessory_sample(item.key, ref)):
        window._refresh(Panel.VOICES, Panel.GENERALS, Panel.CRESCENDO)


def _show_menu(window, key: str, position) -> None:
    menu = QMenu(window)
    menu.setObjectName("aux-menu")
    for text in aux_menu_actions(window, key):
        action = menu.addAction(text)
        action.setEnabled(
            text == _ASSIGN or not window.organ_service.state.locked)
    chosen = menu.exec(position)
    if chosen is None:
        return
    if chosen.text() == _ASSIGN:
        window._open_midi_assignment(midi_control_id("aux", key), _control_name(window, key))
    elif chosen.text() == _SAMPLES:
        _choose_samples(window, key)
    elif chosen.text() == _PARAMETERS:
        window._open_synth_params(_stop_voice(window, key))
    else:
        window._choose_sample_voice(_stop_voice(window, key))


def attach_aux_menu(window, widget, key: str) -> None:
    """Give ``widget`` the menu of the switch ``key``."""
    widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    widget.customContextMenuRequested.connect(
        lambda position: _show_menu(window, key, widget.mapToGlobal(position)))
