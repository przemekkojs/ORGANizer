"""tools/build_docs.py: the manual build, with a stand-in for lualatex."""
import subprocess
from pathlib import Path

import pytest

from tools import build_docs
from tools.build_docs import BuildError, build, read_version


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "work tree"
    (root / "organizer").mkdir(parents=True)
    (root / "organizer" / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    (root / "docs" / "manual" / "en").mkdir(parents=True)
    (root / "docs" / "manual" / "en" / "main.tex").write_text("x", encoding="utf-8")
    return root


class FakeLatex:
    def __init__(self, root: Path, returncode: int = 0) -> None:
        self.output = root / "build" / "manual"
        self.returncode = returncode
        self.calls: list[list[str]] = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        self.output.mkdir(parents=True, exist_ok=True)
        (self.output / "main.pdf").write_bytes(b"new")
        (self.output / "main.log").write_text(
            "noise\n! Undefined control sequence.\nl.3 \\nope\n", encoding="utf-8")
        return subprocess.CompletedProcess(args, self.returncode, "", "")


def test_version_comes_from_the_package(root):
    assert read_version(root) == "0.1.0"


def test_build_writes_version_and_exports_one_pdf(root):
    latex = FakeLatex(root)
    pdf = build(root, run=latex)
    assert pdf == root / "docs" / "manual" / "ORGANizer-Manual.pdf"
    assert pdf.read_bytes() == b"new"
    version = (root / "docs/manual/en/version.tex").read_text(encoding="utf-8")
    assert r"\newcommand{\manualversion}{0.1.0}" in version
    assert len(latex.calls) == 3
    assert all(isinstance(call, list) and call[0] == "lualatex" for call in latex.calls)


def test_failed_compile_keeps_the_old_pdf_and_reports_the_error(root):
    old = root / "docs/manual/ORGANizer-Manual.pdf"
    old.write_bytes(b"old")
    with pytest.raises(BuildError, match="! Undefined control sequence"):
        build(root, run=FakeLatex(root, returncode=1))
    assert old.read_bytes() == b"old"


def test_missing_latex_is_reported(root):
    def missing(*args, **kwargs):
        raise FileNotFoundError("lualatex")

    with pytest.raises(BuildError, match="lualatex not found"):
        build(root, run=missing)


def test_locked_pdf_is_reported(root, monkeypatch):
    def locked(source, target):
        raise PermissionError(target)

    monkeypatch.setattr(build_docs.os, "replace", locked)
    with pytest.raises(BuildError, match="close the PDF"):
        build(root, run=FakeLatex(root))
