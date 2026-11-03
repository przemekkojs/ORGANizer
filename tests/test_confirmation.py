from __future__ import annotations

from collections import deque

from midi.confirmation import (
    Apply,
    ConfirmationTracker,
    External,
    FifoPolicy,
    LastValueWinsPolicy,
    Pending,
    Timeout,
)
from midi.messages import ControlKey

NOTE = ControlKey("note", 14, 40)
CC = ControlKey("cc", 1, 7)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def default_policy(key: ControlKey):
    return FifoPolicy() if key.kind == "note" else LastValueWinsPolicy()


def make(policy_for=default_policy):
    clock = FakeClock()
    return ConfirmationTracker(policy_for, clock, timeout=1.0), clock


def test_single_confirmer_applies() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"host"})
    assert t.confirm("host", NOTE, 1, {"host"}) == [Apply(NOTE, 1)]


def test_all_confirmers_required() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"host", "dev"})
    assert t.confirm("dev", NOTE, 1, {"host", "dev"}) == []
    assert t.confirm("host", NOTE, 1, {"host", "dev"}) == [Apply(NOTE, 1)]


def test_wrong_value_is_not_confirmation() -> None:
    t, _ = make()
    t.request(CC, 10, 0, {"host"})
    assert t.confirm("host", CC, 11, {"host"}) == [External(CC, 11, set())]
    assert t.confirm("host", CC, 10, {"host"}) == [Apply(CC, 10)]


def test_note_off_does_not_confirm_note_on() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"host"})
    assert t.confirm("host", NOTE, 0, {"host"}) == [External(NOTE, 0, set())]
    assert t.next_deadline() is not None


def test_timeout_reports_rollback_only_to_confirmed() -> None:
    t, clock = make()
    t.request(NOTE, 1, 0, {"host", "dev"})
    t.confirm("dev", NOTE, 1, {"host", "dev"})
    clock.now = 1.0
    assert t.expire() == [Timeout(NOTE, 1, {"dev": 0})]
    assert t.next_deadline() is None


def test_fifo_per_key_two_in_flight_confirm_in_order() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"host"})
    t.request(NOTE, 0, 1, {"host"})
    assert t.confirm("host", NOTE, 1, {"host"}) == [Apply(NOTE, 1)]
    assert t.confirm("host", NOTE, 0, {"host"}) == [Apply(NOTE, 0)]
    assert t.next_deadline() is None


def test_cc_last_value_wins_supersedes_earlier() -> None:
    t, _ = make()
    t.request(CC, 10, 0, {"host"})
    t.request(CC, 20, 10, {"host"})
    assert t.confirm("host", CC, 10, {"host"}) == []
    assert t.confirm("host", CC, 20, {"host"}) == [Apply(CC, 20)]


class PerValuePolicy:
    def on_request(self, queue: deque[Pending], new: Pending) -> None:
        queue.append(new)

    def match(self, queue: deque[Pending]) -> Pending | None:
        return queue[-1] if queue else None


def test_policy_is_swappable() -> None:
    t, _ = make(lambda key: PerValuePolicy())
    t.request(CC, 10, 0, {"host"})
    t.request(CC, 20, 10, {"host"})
    assert t.confirm("host", CC, 10, {"host"}) == [Apply(CC, 10)]
    assert t.confirm("host", CC, 20, {"host"}) == [Apply(CC, 20)]


def test_unavailable_confirmer_drops_out() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"dev"})
    assert t.drop_confirmer("dev") == [Apply(NOTE, 1)]
    assert t.next_deadline() is None


def test_external_change_reports_forward_to_remaining() -> None:
    t, _ = make()
    assert t.confirm("dev", NOTE, 1, {"host", "dev"}) == [
        External(NOTE, 1, {"host"})
    ]


def test_late_confirmation_after_expire_does_not_apply() -> None:
    t, clock = make()
    t.request(NOTE, 1, 0, {"host"})
    clock.now = 2.0
    assert len(t.expire()) == 1
    assert t.confirm("host", NOTE, 1, {"host"}) == []


def test_second_late_mirror_after_tombstone_consumed_is_external() -> None:
    t, clock = make()
    t.request(NOTE, 1, 0, {"host"})
    clock.now = 2.0
    t.expire()
    assert t.confirm("host", NOTE, 1, {"host"}) == []
    assert t.confirm("host", NOTE, 1, {"host"}) == [External(NOTE, 1, set())]


def test_new_request_clears_tombstone() -> None:
    t, clock = make()
    t.request(NOTE, 1, 0, {"host", "dev"})
    clock.now = 2.0
    t.expire()
    t.request(NOTE, 0, 1, {"host"})
    assert t.confirm("dev", NOTE, 1, {"host", "dev"}) == [
        External(NOTE, 1, {"host"})
    ]


def test_cc_burst_keeps_tombstones_of_all_superseded_values() -> None:
    t, clock = make()
    t.request(CC, 10, 0, {"host"})
    t.request(CC, 20, 10, {"host"})
    t.request(CC, 30, 20, {"host"})
    assert t.confirm("host", CC, 10, {"host"}) == []
    assert t.confirm("host", CC, 20, {"host"}) == []
    assert t.confirm("host", CC, 30, {"host"}) == [Apply(CC, 30)]


def test_expect_echo_absorbs_one_mirror_per_confirmer() -> None:
    t, clock = make()
    t.expect_echo(NOTE, 0, {"host"})
    assert t.confirm("host", NOTE, 0, {"host"}) == []
    assert t.confirm("host", NOTE, 0, {"host"}) == [External(NOTE, 0, set())]


def test_expected_echo_expires_after_timeout() -> None:
    t, clock = make()
    t.expect_echo(NOTE, 0, {"host"})
    assert t.next_deadline() == clock.now + 1.0
    clock.now += 1.0
    assert t.expire() == []
    assert t.next_deadline() is None
    assert t.confirm("host", NOTE, 0, {"host"}) == [External(NOTE, 0, set())]


def test_wrong_value_mirror_with_pending_is_external() -> None:
    t, clock = make()
    t.request(NOTE, 1, 0, {"host", "dev"})
    assert t.confirm("dev", NOTE, 0, {"host", "dev"}) == [
        External(NOTE, 0, {"host"})
    ]
    clock.now = 1.0
    assert t.expire() == [Timeout(NOTE, 1, {})]


def test_mirror_from_confirmer_not_awaiting_is_external() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"host"})
    assert t.confirm("dev", NOTE, 1, {"host", "dev"}) == [
        External(NOTE, 1, {"host"})
    ]
    assert t.next_deadline() is not None


def test_drop_confirmer_with_several_pendings_keeps_others_awaiting() -> None:
    t, _ = make()
    t.request(NOTE, 1, 0, {"dev"})
    t.request(NOTE, 0, 1, {"dev", "host"})
    assert t.drop_confirmer("dev") == [Apply(NOTE, 1)]
    assert t.confirm("host", NOTE, 0, {"host"}) == [Apply(NOTE, 0)]


def test_no_confirmers_returns_none() -> None:
    t, _ = make()
    assert t.request(NOTE, 1, 0, set()) is None
    assert t.next_deadline() is None
