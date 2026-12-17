"""Spawn target of the import worker process (kept light: imports lazily)."""


def run(inbox, outbox) -> None:
    from voicelib.compass.extend import worker_hook
    from voicelib.worker_session import WorkerSession

    WorkerSession(inbox, outbox, compass_hook=worker_hook).serve()
