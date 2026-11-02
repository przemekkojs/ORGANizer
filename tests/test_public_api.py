"""Pins the public surface of the facade classes so refactors cannot drop it."""
from midi.driver import MidiDriver
from organizer.services.midi_service import MidiService
from organizer.services.organ_service import OrganService
from organizer.ui.main_window import MainWindow
from tests.fakes import FakeRtMidi

MIDI_SERVICE_SIGNALS = [
    "scan_state_changed", "devices_changed", "device_detected",
    "message_received", "assignment_message_received",
    "assignment_scan_result", "coupler_state_received",
    "voice_state_received", "scan_result", "error_occurred",
    "virtual_midi_unavailable", "status_changed",
]

MIDI_SERVICE = [
    "add_device_profile", "assign_channel", "assignment_message_received",
    "assignment_scan_result", "cancel_automatic_scan",
    "configure_device_endpoints", "coupler_state_received", "device_detected",
    "device_infos", "device_status", "devices_changed", "disconnect_endpoint",
    "endpoint_status", "ensure_assigned_devices", "error_occurred",
    "import_configuration", "input_endpoints", "is_available", "is_connected",
    "is_input_connected", "is_output_connected", "is_registered",
    "message_received", "mirror_input_message", "output_endpoints",
    "poll_messages", "pulse_control_output", "reconnect_endpoint",
    "reload_profile_devices", "rescan", "scan_automatically", "scan_for_cc",
    "scan_for_control_assignment", "scan_result", "scan_state_changed",
    "scanning", "send_cc", "send_coupler_state_and_wait", "send_voice_state",
    "send_voice_state_and_wait", "set_midi_through", "shutdown", "start",
    "status", "status_changed", "suggested_channel", "sync_control_outputs",
    "sync_couplers", "sync_couplers_and_wait", "sync_effective_state",
    "validate_channel_assignment", "virtual_midi_unavailable",
    "voice_state_received",
    "_rescan", "_apply_couplers",
]

ORGAN_SERVICE = [
    "add_controller", "add_crescendo_stage", "add_general_swell",
    "add_keyboard", "add_voice", "assign_general_swell", "assign_keyboard",
    "assign_voice", "combination_configurations", "combination_states",
    "config_path", "create_combination_config", "create_crescendo_config",
    "create_empty_profile", "create_general", "create_profile",
    "crescendo_configurations", "delete_combination_config",
    "delete_crescendo_config", "delete_general", "delete_profile",
    "effective_state_snapshot", "enable_voices", "export_configuration",
    "has_midi_control", "import_configuration", "list_profiles",
    "load_combination_config", "load_crescendo_config", "load_profile",
    "midi_control_ids", "midi_control_states", "profile_storage_errors",
    "remove_controller", "remove_crescendo_stage", "remove_keyboard",
    "remove_voice", "remove_voices", "rename_combination_config",
    "rename_crescendo_config", "rename_general", "rename_keyboard",
    "rename_profile", "save", "save_combination", "save_combination_config",
    "save_crescendo_config", "save_profile", "set_combination_states",
    "set_coupler", "set_coupler_by_midi_note", "set_crescendo_route",
    "set_device_infos", "set_general_active", "set_general_coupler_state",
    "set_general_voice_state", "set_midi_assignment", "set_midi_control_state",
    "set_selected_combination", "set_value", "set_voice_enabled",
    "suggested_channel", "trigger_general", "update_controller",
    "update_from_midi", "update_voice", "voices_for_keyboard",
]

MAIN_WINDOW = ["closeEvent", "_apply_combination_states"]

MIDI_DRIVER = [
    "add_external_message_listener", "assign_channel", "assignments",
    "available_devices", "clear_channel_reservation", "devices",
    "octave_interval", "process_device_message", "process_external_message",
    "register_device", "reserved_channels", "running",
    "save_device_endpoint_assignment", "send_virtual_message",
    "set_channel_couplers", "set_couple_down", "set_couple_up",
    "set_midi_through", "set_octave_interval", "start", "stop",
    "swap_channels", "unregister_device", "virtual_input_available",
    "virtual_midi_error", "virtual_midi_status", "virtual_output_available",
]


def _missing(cls, names):
    return [name for name in names if not hasattr(cls, name)]


def test_midi_service_public_api():
    assert _missing(MidiService, MIDI_SERVICE) == []


def test_midi_service_signals():
    assert _missing(MidiService, MIDI_SERVICE_SIGNALS) == []


def test_midi_service_devices_instance_attribute(tmp_path):
    service = MidiService(
        OrganService(tmp_path / "organizer.json"),
        rtmidi_module=FakeRtMidi(["Device"]),
    )
    try:
        assert hasattr(service, "_devices")
    finally:
        service.shutdown()


def test_organ_service_public_api():
    assert _missing(OrganService, ORGAN_SERVICE) == []


def test_main_window_public_api():
    assert _missing(MainWindow, MAIN_WINDOW) == []


def test_midi_driver_public_api():
    assert _missing(MidiDriver, MIDI_DRIVER) == []
