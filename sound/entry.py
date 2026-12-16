"""Light spawn target for the sound engine process.

The app passes ``run`` to ``multiprocessing`` so its own process never imports
numpy or the native engine; the child imports ``sound.process`` when it
starts.
"""
from __future__ import annotations


def run(inbox, outbox, settings, backend_factory=None, engine_factory=None) -> None:
    from sound.process import run_sound_process

    run_sound_process(inbox, outbox, settings, backend_factory, engine_factory)
