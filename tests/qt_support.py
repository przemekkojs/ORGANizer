"""Shared Qt test helpers."""
from PySide6.QtCore import QCoreApplication, QEvent


def dispose_window(window, midi=None) -> None:
    """Close a MainWindow and really delete it.

    Stops the MIDI poll timer, closes the window (which shuts the MIDI
    service down), shuts ``midi`` down again if given (idempotent) and
    deletes the window now, so no leaked window keeps timers or engine
    threads alive for later tests."""
    if window is not None:
        window._message_timer.stop()
        window.close()
    if midi is not None:
        midi.shutdown()
    if window is not None:
        # Flush only this window's DeferredDelete: flushing every receiver
        # would also delete other tests' leftovers and can abort Qt.
        window.deleteLater()
        QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
