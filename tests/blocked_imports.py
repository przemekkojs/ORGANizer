"""Run Python code in a child process where some modules cannot be imported, as
in an edition that does not ship them."""
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_PREAMBLE = """
import sys

class _Blocked:
    def __init__(self, names):
        self.names = names

    def find_spec(self, name, path=None, target=None):
        if any(name == blocked or name.startswith(blocked + ".") for blocked in self.names):
            raise ImportError(f"{{name}} is not in this edition")
        return None

sys.meta_path.insert(0, _Blocked({blocked!r}))
import edition
for _name, _value in {values!r}.items():
    setattr(edition, _name, _value)
"""


def run(code: str, blocked: list[str], **values) -> str:
    """Run `code` with the modules `blocked` missing and `edition` values
    replaced; returns its output, fails the test on an error."""
    script = _PREAMBLE.format(blocked=list(blocked), values=values) + textwrap.dedent(code)
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    return result.stdout
