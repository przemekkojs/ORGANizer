"""The harmonizer at work: the Solo keyboard's keys in, chords and bass out.

The driver calls `_Player` on its input thread; everything it needs is bound
when it is installed, so it never reads the organ state there.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

import edition

logger = logging.getLogger(__name__)

NO_KEYBOARDS = "Choose three keyboards"
SAME_CHANNEL = "The keyboards must be on different channels"


class _Player:
    def __init__(self, session: Any, lock: threading.Lock,
                 chords: int, bass: int) -> None:
        self._session, self._lock = session, lock
        self._chords, self._bass = chords, bass

    def __call__(self, note: int | None, on: bool):
        try:
            with self._lock:
                if note is None:
                    self._session.reset()
                    return None
                if not on:
                    return set() if self._session.release(note) else None
                chord = self._session.press(note)
        except Exception:  # noqa: BLE001 - the melody sounds without it
            logger.exception("The harmonizer could not answer a key")
            return None
        wanted = {(self._chords, value) for value in chord.inner}
        if chord.bass is not None:
            wanted.add((self._bass, chord.bass))
        return wanted


class Accompaniment:
    """Runtime switch over the profile's `HarmonizerSettings`."""

    def __init__(self, organ_service: Any, midi_service: Any) -> None:
        self._organ, self._midi = organ_service, midi_service
        self._lock = threading.Lock()   # the session, shared with the input thread
        self._session: Any = None
        self._installed: tuple | None = None    # what the driver plays with
        self._state: Any = None                 # the state it was switched on in

    @property
    def enabled(self) -> bool:
        return self._installed is not None

    def problem(self) -> str | None:
        """Why it cannot be switched on, or None."""
        settings = self._organ.state.harmonizer
        by_id = {k.object_id: k for k in self._organ.state.keyboards}
        chosen = (settings.solo, settings.chords, settings.bass)
        if len(set(chosen)) != 3 or not all(item in by_id for item in chosen):
            return NO_KEYBOARDS
        if len({by_id[item].channel for item in chosen}) != 3:
            return SAME_CHANNEL
        return None

    def _wanted(self) -> tuple:
        settings = self._organ.state.harmonizer
        by_id = {k.object_id: k for k in self._organ.state.keyboards}
        return (by_id[settings.solo].channel, by_id[settings.chords].channel,
                by_id[settings.bass].channel, settings.tonic, settings.mode)

    def set_enabled(self, on: bool) -> bool:
        """Switch it; returns whether it is now on."""
        if not on:
            self._off()
        elif edition.HARMONIZER and self.problem() is None:
            self._state = self._organ.state
            # The Chords and Bass keyboards may have no device of their own.
            self._midi.sync_couplers_and_wait()
            self._install(self._wanted())
        return self.enabled

    def _install(self, wanted: tuple) -> None:
        from harmonizer.session import Harmonizer
        from harmonizer.types import Key

        solo, chords, bass, tonic, mode = wanted
        with self._lock:
            self._session = Harmonizer(Key(tonic, mode))
        self._installed = wanted
        self._midi.driver.set_accompanist(
            solo, _Player(self._session, self._lock, chords, bass))

    def _off(self) -> None:
        if self._installed is None:
            return
        self._installed = self._session = self._state = None
        self._midi.driver.set_accompanist(None, None)

    def end_phrase(self) -> None:
        with self._lock:
            if self._session is not None:
                self._session.end_phrase()

    def sync(self) -> None:
        """Follow the settings and keyboards; off when they no longer allow it."""
        if self._installed is None:
            return
        if self._organ.state is not self._state or self.problem() is not None:
            self._off()
        elif self._wanted() != self._installed:
            # A newly chosen keyboard without a device has no couplers yet.
            self._midi.sync_couplers_and_wait()
            self._install(self._wanted())

    def reset(self) -> None:
        """Release the notes and forget the chords; stays switched as it is."""
        if self._installed is None:
            return
        if self._organ.state is not self._state:
            self._off()
            return
        self._install(self._installed)
