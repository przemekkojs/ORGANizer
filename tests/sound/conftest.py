"""Sound test setup: the ``slow`` marker and the native-core fixture."""
import pytest

from sound.native import NativeEngineUnavailable, load_native


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: starts a real child process (deselect with -m 'not slow')")


def load_native_or_skip():
    """Skip without a build; a build that cannot be used fails loudly."""
    try:
        return load_native()
    except NativeEngineUnavailable as exc:
        if isinstance(exc.__cause__, ModuleNotFoundError):
            pytest.skip(str(exc))
        pytest.fail(str(exc))


@pytest.fixture
def native():
    """The built Rust core (see load_native_or_skip)."""
    return load_native_or_skip()


@pytest.fixture
def mini_library(tmp_path):
    """The generated mini organ imported into a library (every stop)."""
    from types import SimpleNamespace

    from tests.voicelib.builders import make_mini_set
    from voicelib.importer import ImportChoices, run_import
    from voicelib.library import Library
    from voicelib.preview import build_preview
    from voicelib.source import SampleSetSource

    made = make_mini_set(tmp_path / "set")
    library = Library(tmp_path / "library")
    library.root.mkdir()
    preview = build_preview(SampleSetSource.installed(made.root), made.definition)
    run_import(preview, ImportChoices(frozenset(v.stop_id for v in preview.voices if v.selected)),
               library)
    refs = {ref.name: ref for ref in library.voices()[0]}
    return SimpleNamespace(library=library, refs=refs, set=made)
