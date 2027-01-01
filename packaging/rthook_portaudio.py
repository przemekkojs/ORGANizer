# Linux package only: `sounddevice` looks PortAudio up by name, which searches
# the system and not the package, so point it at the bundled copy.
import ctypes.util
import os
import sys

_find_library = ctypes.util.find_library


def _find(name):
    if name == "portaudio":
        return os.path.join(sys._MEIPASS, "libportaudio.so.2")
    return _find_library(name)


ctypes.util.find_library = _find
