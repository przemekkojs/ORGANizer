"""A locked instrument: its definition (keyboards, stops, sound, room) is fixed."""
from functools import wraps


class ProfileLockedError(ValueError):
    def __init__(self) -> None:
        super().__init__("This instrument is locked and cannot be changed.")


def require_unlocked(service) -> None:
    if service.state.locked:
        raise ProfileLockedError()


def definition(method):
    """An ``OrganService`` method that changes the instrument's definition."""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        require_unlocked(self)
        return method(self, *args, **kwargs)
    return wrapper


def swell_definition(method):
    """Like ``definition``, only for the ``"Swell"`` kind (the first argument)."""
    @wraps(method)
    def wrapper(self, kind, *args, **kwargs):
        if kind == "Swell":
            require_unlocked(self)
        return method(self, kind, *args, **kwargs)
    return wrapper
