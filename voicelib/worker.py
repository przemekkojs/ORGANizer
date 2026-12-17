"""Spawn target of the import worker process (kept light: imports lazily)."""


def run(inbox, outbox) -> None:
    from voicelib.worker_session import WorkerSession

    WorkerSession(inbox, outbox).serve()
