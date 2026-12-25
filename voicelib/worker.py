"""Spawn target of the import worker process (kept light: imports lazily)."""


def run(inbox, outbox) -> None:
    import edition
    from voicelib.worker_session import WorkerSession

    hook = None
    if edition.SAMPLER:  # only a sampler plays generated pipes
        from voicelib.compass.extend import worker_hook as hook

    WorkerSession(inbox, outbox, compass_hook=hook).serve()
