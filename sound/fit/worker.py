"""Light spawn target of the fit process.

The app passes ``run`` to ``multiprocessing`` so its own process never imports numpy
or the native engine; the child imports the fitter when it starts. One request per
process; it writes no files, so the app may terminate it at any time.
"""
from __future__ import annotations

from sound.fit.protocol import FitFailed, FitProgress, FitRequest


def run(outbox, request: FitRequest) -> None:
    """`FitProgress`..., then exactly one `FitResult` or `FitFailed`."""
    try:
        from sound.fit import fitter

        result = fitter.fit(request, progress=lambda done, total: outbox.send(FitProgress(done, total)))
    except ValueError as error:
        outbox.send(FitFailed(str(error)))
    except Exception as error:  # the app must get an answer, whatever broke
        outbox.send(FitFailed(f"Fit failed: {error}"))
    else:
        outbox.send(result)
    finally:
        outbox.close()
