"""Render one note from a candidate voicing through the real core and engine."""
from __future__ import annotations

import argparse
import contextlib
import dataclasses

import numpy as np

from sound.native import load_native
from sound.synth import mixture, pipe, voicing
from sound.tuning import MAX_A4, MIN_A4
from tools.dev import render_synth

ANALYSIS_START_S = 0.5  # past the slowest attack band
TAIL_S = 0.05


@contextlib.contextmanager
def installed(candidate: voicing.TypeVoicing, voice_type: str, clean: bool = True):
    """Make ``candidate`` the voicing of ``voice_type``; ``clean`` also removes detune, drift and harmonic jitter."""
    saved = voicing.VOICINGS[voice_type]
    saved_jitter = pipe.HARMONIC_JITTER_DB
    if clean:
        candidate = dataclasses.replace(candidate, detune_cents=0.0, drift_cents=0.0, drift_amp=0.0)
        pipe.HARMONIC_JITTER_DB = 0.0
    voicing.VOICINGS[voice_type] = candidate
    try:
        yield
    finally:
        voicing.VOICINGS[voice_type] = saved
        pipe.HARMONIC_JITTER_DB = saved_jitter


def a4_for(sample) -> float:
    """A4 that makes the note's rank sound at the sample's measured f0 (mixtures: 2' = key x 4)."""
    key = sample.f0 / (4.0 if sample.voice_type == "mixture" else 1.0)
    a4 = key / 2.0 ** ((sample.midi - 69) / 12.0)
    if not MIN_A4 <= a4 <= MAX_A4:
        raise ValueError(
            f"{sample.path.name if sample.path else sample.midi}: needs A4 = {a4:.1f} Hz, "
            f"outside {MIN_A4}..{MAX_A4}")
    return a4


def render_window(sample, candidate: voicing.TypeVoicing, hold_s: float, start_s: float,
                  mix_layout: tuple[str, int] | None = None) -> np.ndarray:
    """Mono audio of ``sample``'s note from ``start_s`` to ``hold_s`` at ``sample.rate``."""
    if not 0.0 <= start_s < hold_s:
        raise ValueError("need 0 <= start_s < hold_s")
    args = argparse.Namespace(
        rate=sample.rate, a4=a4_for(sample), temperament="equal", tail=TAIL_S, swell=None,
        tremolo=False, legacy=False, name=sample.voice_type, type=sample.voice_type)
    footage, params = ("2" if sample.voice_type == "mixture" else "8"), {}
    if mix_layout is not None and sample.voice_type == "mixture":  # lowest rank's footage, number of ranks
        footage, params = mix_layout[0], {"choruses": float(mix_layout[1])}
    events = [(0, render_synth.NoteEvent(render_synth.CHANNEL, sample.midi, True)),
              (round(hold_s * sample.rate), render_synth.NoteEvent(render_synth.CHANNEL, sample.midi, False))]
    with installed(candidate, sample.voice_type):
        audio = render_synth.render(load_native(), args, params, footage, events, hold_s)
    return audio.astype(np.float64).mean(axis=1)[round(start_s * sample.rate):round(hold_s * sample.rate)]


def render_note(sample, candidate: voicing.TypeVoicing, hold_s: float,
                mix_layout: tuple[str, int] | None = None) -> np.ndarray:
    """Mono steady part (from 0.5 s to ``hold_s``) of ``sample``'s note at ``sample.rate``."""
    if hold_s <= ANALYSIS_START_S:
        raise ValueError("hold_s must exceed the 0.5 s analysis start")
    return render_window(sample, candidate, hold_s, ANALYSIS_START_S, mix_layout)


@contextlib.contextmanager
def mixture_installed(top_hz: float, fall_db: float):
    """Override ``mixture.MIX_TOP_HZ`` and ``mixture.RANK_FALL_DB`` (read at call time) for a render.

    The ``BREAKS`` table stays active (fits score what is played); while it covers a stop's rank
    count, ``MIX_TOP_HZ`` has no effect on that stop.
    """
    saved = mixture.MIX_TOP_HZ, mixture.RANK_FALL_DB
    mixture.MIX_TOP_HZ, mixture.RANK_FALL_DB = top_hz, fall_db
    try:
        yield
    finally:
        mixture.MIX_TOP_HZ, mixture.RANK_FALL_DB = saved


@contextlib.contextmanager
def formula_only():
    """Compositions from the ``MIX_TOP_HZ`` formula, ignoring the ``BREAKS`` table."""
    saved, mixture.BREAKS = mixture.BREAKS, {}
    try:
        yield
    finally:
        mixture.BREAKS = saved


def analysis_f0(sample) -> float:
    """Fundamental the harmonics are read from: the 8' key for mixtures (their ranks are key multiples)."""
    return sample.f0 / 4.0 if sample.voice_type == "mixture" else sample.f0
