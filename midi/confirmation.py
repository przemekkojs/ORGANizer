"""Pure confirmation logic: pending changes awaiting mirrored echoes.

No threads, no I/O; time comes from an injected clock. The owning engine
serialises access, so the tracker does no locking.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, Union

from .messages import ControlKey

ConfirmerId = str


@dataclass
class Pending:
    key: ControlKey
    value: int
    previous: int | None
    awaiting: set[ConfirmerId]
    confirmed: set[ConfirmerId] = field(default_factory=set)
    deadline: float = 0.0


@dataclass(frozen=True)
class Apply:
    key: ControlKey
    value: int


@dataclass(frozen=True)
class Timeout:
    key: ControlKey
    value: int
    rollback_to: dict[ConfirmerId, int]


@dataclass(frozen=True)
class External:
    key: ControlKey
    value: int
    forward_to: set[ConfirmerId]


Outcome = Union[Apply, Timeout, External]


class PendingPolicy(Protocol):
    def on_request(self, queue: deque[Pending], new: Pending) -> None: ...

    def match(self, queue: deque[Pending]) -> Pending | None:
        """Pick one pending from ``queue``.

        ``queue`` is the tracker's pre-filtered candidate list (oldest first):
        only pendings of the key whose value equals the mirrored value and
        whose ``awaiting`` contains the mirroring confirmer.
        """
        ...


class FifoPolicy:
    """Notes: keep every in-flight change, confirm the oldest matching one."""

    def on_request(self, queue: deque[Pending], new: Pending) -> None:
        queue.append(new)

    def match(self, queue: deque[Pending]) -> Pending | None:
        return queue[0] if queue else None


class LastValueWinsPolicy(FifoPolicy):
    """CC: a new request supersedes earlier ones (they produce no outcome)."""

    def on_request(self, queue: deque[Pending], new: Pending) -> None:
        # Superseded pendings produce no outcome; the tracker tombstones them
        # so their late mirrors are absorbed silently.
        queue.clear()
        queue.append(new)


class ConfirmationTracker:
    def __init__(
        self,
        policy_for: Callable[[ControlKey], PendingPolicy],
        clock: Callable[[], float],
        timeout: float = 1.0,
    ) -> None:
        self._policy_for = policy_for
        self._clock = clock
        self._timeout = timeout
        self._queues: dict[ControlKey, deque[Pending]] = {}
        # Per key: (value, confirmers whose late mirror is still expected,
        # superseded) for expired/superseded pendings and expected echoes.
        # A new request for the key clears all but superseded entries, which
        # belong to the still in-flight burst (their mirrors may lag).
        self._tombstones: dict[
            ControlKey, list[tuple[int, set[ConfirmerId], bool]]
        ] = {}
        # (deadline, key, tombstone entry) for expect_echo entries.
        self._echo_deadlines: list[
            tuple[float, ControlKey, tuple[int, set[ConfirmerId], bool]]
        ] = []

    def clear(self) -> None:
        """Forget every pending request and expected echo (panic)."""
        self._queues.clear()
        self._tombstones.clear()
        self._echo_deadlines = []

    def _prune_echoes(self) -> None:
        """Forget echo entries that were consumed or cleared meanwhile."""
        self._echo_deadlines = [
            item
            for item in self._echo_deadlines
            if item[2][1]
            and any(s is item[2] for s in self._tombstones.get(item[1], ()))
        ]

    def _expire_echoes(self, now: float) -> None:
        self._prune_echoes()
        keep = []
        for deadline, key, stone in self._echo_deadlines:
            if deadline > now:
                keep.append((deadline, key, stone))
                continue
            stones = self._tombstones.get(key, [])
            stones[:] = [s for s in stones if s is not stone]
            if not stones:
                self._tombstones.pop(key, None)
        self._echo_deadlines = keep

    def _add_tombstone(self, pending: Pending, superseded: bool = False) -> None:
        confirmers = pending.awaiting | pending.confirmed
        if confirmers:
            self._tombstones.setdefault(pending.key, []).append(
                (pending.value, set(confirmers), superseded)
            )

    def _consume_tombstone(
        self, confirmer: ConfirmerId, key: ControlKey, value: int
    ) -> bool:
        # Expired echoes never absorb a mirror, even if the timer lags.
        self._expire_echoes(self._clock())
        stones = self._tombstones.get(key)
        if not stones:
            return False
        for i, (stone_value, confirmers, _superseded) in enumerate(stones):
            if stone_value == value and confirmer in confirmers:
                confirmers.discard(confirmer)
                if not confirmers:
                    del stones[i]
                if not stones:
                    del self._tombstones[key]
                return True
        return False

    def expect_echo(
        self, key: ControlKey, value: int, confirmers: set[ConfirmerId]
    ) -> None:
        """Absorb one future mirror of ``value`` from each of ``confirmers``.

        Used for messages sent without a confirmation round (rollbacks,
        forwarded external changes) so their echoes are not reported as
        external changes. Cleared, like tombstones, by a new request.
        """
        if confirmers:
            self._tombstones.setdefault(key, []).append(
                (value, set(confirmers), False)
            )
            # Bounded lifetime: an echo that never arrives must not swallow a
            # genuine same-value change forever.
            self._echo_deadlines.append(
                (self._clock() + self._timeout, key, self._tombstones[key][-1])
            )

    def request(
        self,
        key: ControlKey,
        value: int,
        previous: int | None,
        confirmers: set[ConfirmerId],
    ) -> Pending | None:
        if not confirmers:
            return None
        pending = Pending(
            key=key,
            value=value,
            previous=previous,
            awaiting=set(confirmers),
            deadline=self._clock() + self._timeout,
        )
        queue = self._queues.setdefault(key, deque())
        before = list(queue)
        kept = [s for s in self._tombstones.pop(key, ()) if s[2]]
        if kept:
            self._tombstones[key] = kept
        self._policy_for(key).on_request(queue, pending)
        for old in before:
            if not any(item is old for item in queue):
                self._add_tombstone(old, superseded=True)
        return pending

    def confirm(
        self,
        confirmer: ConfirmerId,
        key: ControlKey,
        value: int,
        confirmers_of_key: set[ConfirmerId],
    ) -> list[Outcome]:
        queue = self._queues.get(key) or deque()
        candidates = deque(
            p for p in queue if p.value == value and confirmer in p.awaiting
        )
        pending = self._policy_for(key).match(candidates) if candidates else None
        if pending is None:
            if self._consume_tombstone(confirmer, key, value):
                return []
            return [External(key, value, set(confirmers_of_key) - {confirmer})]
        pending.awaiting.discard(confirmer)
        pending.confirmed.add(confirmer)
        return self._complete_if_done(pending)

    def drop_confirmer(self, confirmer: ConfirmerId) -> list[Outcome]:
        outcomes: list[Outcome] = []
        for queue in list(self._queues.values()):
            for pending in list(queue):
                if confirmer in pending.awaiting:
                    pending.awaiting.discard(confirmer)
                    outcomes.extend(self._complete_if_done(pending))
        return outcomes

    def expire(self) -> list[Outcome]:
        now = self._clock()
        self._expire_echoes(now)
        outcomes: list[Outcome] = []
        for queue in list(self._queues.values()):
            for pending in list(queue):
                if pending.deadline <= now:
                    self._remove(pending)
                    self._add_tombstone(pending)
                    rollback = (
                        {}
                        if pending.previous is None
                        else {c: pending.previous for c in pending.confirmed}
                    )
                    outcomes.append(Timeout(pending.key, pending.value, rollback))
        return outcomes

    def next_deadline(self) -> float | None:
        self._prune_echoes()
        deadlines = [p.deadline for q in self._queues.values() for p in q]
        deadlines.extend(item[0] for item in self._echo_deadlines)
        return min(deadlines) if deadlines else None

    def _complete_if_done(self, pending: Pending) -> list[Outcome]:
        if pending.awaiting:
            return []
        self._remove(pending)
        return [Apply(pending.key, pending.value)]

    def _remove(self, pending: Pending) -> None:
        queue = self._queues.get(pending.key)
        if queue is None:
            return
        for i, item in enumerate(queue):
            if item is pending:
                del queue[i]
                break
        if not queue:
            del self._queues[pending.key]
