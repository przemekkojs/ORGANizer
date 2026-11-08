from types import SimpleNamespace

from organizer.ui.meters import (
    FALLBACK_CORES, ResourceSampler, level_state, meter_layout, poly_reading,
)

GB = 1024 ** 3


class FakePsutil:
    def __init__(self, used=16 * GB, total=32 * GB, cpu=20.0, cores=8, raises=False):
        self._a = (used, total, cpu, cores, raises)

    def virtual_memory(self):
        if self._a[4]:
            raise OSError("boom")
        return SimpleNamespace(total=self._a[1], used=self._a[0])

    def cpu_percent(self, interval=None):
        assert interval is None
        return self._a[2]

    def cpu_count(self):
        return self._a[3]


def test_level_state_thresholds():
    assert level_state(0.59) == "ok"
    assert level_state(0.60) == "warn"
    assert level_state(0.85) == "high"
    assert level_state(-1) == "ok"
    assert level_state(9) == "high"


def test_ram_reading_from_psutil():
    r = ResourceSampler(FakePsutil()).ram()
    assert r.fraction == 0.5
    assert "16.0 / 32.0 GB" in r.text


def test_ram_falls_back_when_psutil_raises():
    r = ResourceSampler(FakePsutil(raises=True)).ram()
    assert r.fraction == 0.0
    assert "32.0 GB" in r.text


def test_cpu_reading_and_core_count():
    s = ResourceSampler(FakePsutil())
    r = s.cpu()
    assert r.fraction == 0.2
    assert "8 cores" in r.text
    assert s.cores() == 8


def test_cpu_falls_back_when_cores_none_or_zero():
    for c in (None, 0):
        s = ResourceSampler(FakePsutil(cores=c))
        assert s.cores() == FALLBACK_CORES
        assert f"{FALLBACK_CORES} cores" in s.cpu().text


def test_poly_reading():
    r = poly_reading(717, 16384)
    assert r.text == "Polyphony 717 / 16384"
    assert poly_reading(5, 0).fraction == 0
    assert poly_reading(20, 10).fraction == 1


def test_layout_centres_when_room():
    lay = meter_layout(1000, 100, 900)
    assert lay.bar_width == 90
    assert lay.x == (1000 - (3 * 90 + 2 * 10)) // 2


def test_layout_shifts_inside_limits():
    w = 3 * 90 + 2 * 10
    lay = meter_layout(1000, 400, 900)
    assert lay.x == 400
    lay = meter_layout(1000, 100, 600)
    assert lay.x == 600 - w


def test_layout_shrinks_bars():
    lay = meter_layout(1000, 100, 350)
    assert 40 <= lay.bar_width < 90
    assert 3 * lay.bar_width + 20 <= 250
    assert lay.x == 350 - (3 * lay.bar_width + 20)


def test_layout_none_when_no_room():
    assert meter_layout(1000, 100, 200) is None


# ---- widget (offscreen Qt) ------------------------------------------------

import os  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from organizer.ui.meters import Reading, ResourceMeters  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class FakeService(QObject):
    stats_changed = Signal(int, int)

    def __init__(self, status="running", max_polyphony=16384):
        super().__init__()
        self.status = status
        self.settings = SimpleNamespace(max_polyphony=max_polyphony)
        self.active_pipes = 0


class FakeSampler:
    def ram(self):
        return Reading(0.5, "RAM")

    def cpu(self):
        return Reading(0.1, "CPU")


def _meters(app, service=None):
    parent = QWidget()
    parent.resize(1000, 30)
    meters = ResourceMeters(service or FakeService(), FakeSampler(), parent)
    parent.show()
    return parent, meters


def test_meters_show_three_equal_bars(app):
    parent, meters = _meters(app)
    meters.place(1000, 100, 900)
    assert meters.isVisible()
    assert set(meters.readings) == {"RAM", "CPU", "POLY"}
    assert meters.bar_width > 0
    assert meters.width() == 3 * meters.bar_width + 2 * 10


def test_poly_bar_follows_stats(app):
    service = FakeService()
    parent, meters = _meters(app, service)
    service.stats_changed.emit(717, 0)
    assert meters.readings["POLY"].fraction == pytest.approx(717 / 16384)


def test_poly_empty_when_engine_not_running(app):
    service = FakeService(status="stopped")
    parent, meters = _meters(app, service)
    service.stats_changed.emit(717, 0)
    assert meters.readings["POLY"].fraction == 0.0


def test_meters_hidden_when_too_narrow(app):
    parent, meters = _meters(app)
    meters.place(300, 280, 290)
    assert not meters.isVisible()


def test_meters_ignore_mouse(app):
    parent, meters = _meters(app)
    assert meters.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
