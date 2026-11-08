"""Output device naming: ``"<name>, <host API>"`` with a fake ``sounddevice``."""
import sys
import types

import pytest

from sound import devices

HOSTAPIS = ({"name": "MME"}, {"name": "Windows DirectSound"}, {"name": "Windows WASAPI"})
FOUND = [
    {"name": "Mic", "hostapi": 0, "max_output_channels": 0},
    {"name": "Speakers", "hostapi": 0, "max_output_channels": 2},
    {"name": "Speakers", "hostapi": 1, "max_output_channels": 2},
    {"name": "Speakers", "hostapi": 2, "max_output_channels": 2},
    {"name": "Headphones", "hostapi": 2, "max_output_channels": 2},
]


def fake_sd(found=FOUND, hostapis=HOSTAPIS):
    def query_hostapis(index=None):
        return hostapis if index is None else hostapis[index]

    return types.SimpleNamespace(query_devices=lambda: list(found),
                                 query_hostapis=query_hostapis)


@pytest.fixture
def sd(monkeypatch):
    monkeypatch.delenv(devices.DISABLE_ENV, raising=False)
    fake = fake_sd()
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    return fake


def test_duplicates_across_host_apis_are_all_listed_and_distinct(sd):
    names = devices.list_output_devices()
    assert names == [
        "Speakers, MME", "Speakers, Windows DirectSound",
        "Speakers, Windows WASAPI", "Headphones, Windows WASAPI"]
    assert len(set(names)) == len(names)


def test_exact_duplicate_entries_are_listed_once(monkeypatch):
    monkeypatch.delenv(devices.DISABLE_ENV, raising=False)
    found = FOUND[1:2] * 2
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd(found))
    assert devices.list_output_devices() == ["Speakers, MME"]


def test_resolve_qualified_name_to_its_index(sd):
    assert devices.resolve_output_device("Speakers, Windows WASAPI", sd) == 3
    assert devices.resolve_output_device("Headphones, Windows WASAPI", sd) == 4


def test_resolve_bare_saved_name_to_first_output_match(sd):
    assert devices.resolve_output_device("Speakers", sd) == 1
    assert devices.resolve_output_device("Mic", sd) == "Mic"  # input only


def test_resolve_default_and_unknown(sd):
    assert devices.resolve_output_device(None, sd) is None
    assert devices.resolve_output_device("", sd) is None
    # Unknown names pass through: sounddevice raises as before.
    assert devices.resolve_output_device("Gone", sd) == "Gone"


def test_resolve_tolerates_enumeration_failure():
    def broken():
        raise OSError("PortAudio")

    sd = types.SimpleNamespace(query_devices=broken, query_hostapis=lambda i=None: ())
    assert devices.resolve_output_device("Speakers", sd) == "Speakers"


def test_migrate_saved_name_for_display():
    listed = ["Speakers, MME", "Speakers, Windows WASAPI"]
    assert devices.migrate_device_name("Speakers", listed) == "Speakers, MME"
    assert devices.migrate_device_name(
        "Speakers, Windows WASAPI", listed) == "Speakers, Windows WASAPI"
    assert devices.migrate_device_name("Gone", listed) == "Gone"
    assert devices.migrate_device_name(None, listed) is None


def test_backend_opens_resolved_index(monkeypatch):
    from sound.process import SoundDeviceBackend

    monkeypatch.delenv(devices.DISABLE_ENV, raising=False)
    opened = {}

    class Stream:
        def __init__(self, **kwargs):
            opened.update(kwargs)

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    fake = fake_sd()
    fake.query_devices = lambda *args: (
        list(FOUND) if not args else {"max_output_channels": 2, "index": args[0]})
    fake.OutputStream = Stream
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    backend = SoundDeviceBackend()
    backend.open("Speakers", 48000, 256, lambda frames: None)
    assert opened["device"] == 1
    backend.open("Speakers, Windows WASAPI", 48000, 256, lambda frames: None)
    assert opened["device"] == 3
    backend.open(None, 48000, 256, lambda frames: None)
    assert opened["device"] is None
    assert backend.list_devices() == devices.list_output_devices()


from sound.settings import DRIVER_SHARED, DRIVER_WASAPI_EXCLUSIVE

LISTED = ["Speakers, MME", "Speakers, Windows WASAPI", "Headphones, Windows WASAPI"]


def test_filter_devices_shared_keeps_all():
    assert devices.filter_devices(LISTED, DRIVER_SHARED) == LISTED


def test_filter_devices_exclusive_keeps_only_wasapi():
    assert devices.filter_devices(LISTED, DRIVER_WASAPI_EXCLUSIVE) == [
        "Speakers, Windows WASAPI", "Headphones, Windows WASAPI"]


def test_device_for_driver_keeps_default_under_both_drivers():
    assert devices.device_for_driver(None, LISTED, DRIVER_WASAPI_EXCLUSIVE) is None
    assert devices.device_for_driver(None, LISTED, "shared") is None


def test_device_for_driver_keeps_current_when_valid():
    assert devices.device_for_driver(
        "Headphones, Windows WASAPI", LISTED, DRIVER_WASAPI_EXCLUSIVE
    ) == "Headphones, Windows WASAPI"


def test_device_for_driver_picks_first_wasapi_when_current_is_mme():
    assert devices.device_for_driver(
        "Speakers, MME", LISTED, DRIVER_WASAPI_EXCLUSIVE) == "Speakers, Windows WASAPI"


def test_device_for_driver_none_when_no_wasapi_devices():
    assert devices.device_for_driver(
        "Speakers, MME", ["Speakers, MME"], DRIVER_WASAPI_EXCLUSIVE) is None


def test_resolve_bare_name_prefers_wasapi_under_exclusive(sd):
    assert devices.resolve_output_device("Speakers", sd) == 1
    assert devices.resolve_output_device(
        "Speakers", sd, DRIVER_WASAPI_EXCLUSIVE) == 3


def test_wasapi_default_output_none_without_wasapi():
    plain = fake_sd(FOUND[:2], ({"name": "MME"},))
    assert devices.wasapi_default_output(plain) is None
    with_api = fake_sd(FOUND, HOSTAPIS[:2] + ({"name": "Windows WASAPI",
                                               "default_output_device": 4},))
    assert devices.wasapi_default_output(with_api) == 4
