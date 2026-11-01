import pytest

from midi import ConfigurationError
from midi.config import ConfigStore


def test_config_store_saves_atomically_and_loads(tmp_path):
    path = tmp_path / "settings" / "midi.json"
    store = ConfigStore(path)
    expected = {
        "version": 1,
        "midi_through": True,
        "octave_interval": 12,
        "devices": {},
        "routes": [],
    }

    store.save(expected)

    assert store.load() == expected
    assert list(path.parent.iterdir()) == [path]


def test_config_store_does_not_accept_invalid_json(tmp_path):
    path = tmp_path / "midi.json"
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        ConfigStore(path).load()


def test_invalid_config_is_not_overwritten_by_driver(tmp_path):
    from midi import MidiDevice, MidiDriver

    path = tmp_path / "midi.json"
    invalid_content = '{"version": 99}'
    path.write_text(invalid_content, encoding="utf-8")
    driver = MidiDriver(config_path=path)
    driver.register_device(MidiDevice("Keyboard", "keyboard"), channel=1)

    assert path.read_text(encoding="utf-8") == invalid_content
    assert driver.configuration_error is not None
