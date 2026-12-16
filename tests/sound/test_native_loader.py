"""Loader and build tool of the Rust sound core (no Qt, no numpy)."""
import sys
from types import SimpleNamespace

import pytest

from sound import native
from sound.native import (REQUIRED_API_VERSION, NativeEngineUnavailable,
                          source_hash)
from tests.sound.conftest import load_native_or_skip
from tools import build_engine


def make_crate(root):
    (root / "src" / "sub").mkdir(parents=True)
    (root / "Cargo.toml").write_bytes(b"[package]")
    (root / "build.rs").write_bytes(b"fn main() {}")
    (root / "src" / "a.rs").write_bytes(b"a")
    (root / "src" / "sub" / "b.rs").write_bytes(b"b")


def test_source_hash_is_stable_and_order_independent(tmp_path):
    make_crate(tmp_path)
    first = source_hash(tmp_path)
    assert first == source_hash(tmp_path)
    assert len(first) == 16 and int(first, 16) >= 0
    (tmp_path / "src" / "a.rs").write_bytes(b"changed")
    assert source_hash(tmp_path) != first


def test_source_hash_ignores_files_outside_the_inputs(tmp_path):
    make_crate(tmp_path)
    first = source_hash(tmp_path)
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "x.rs").write_bytes(b"generated")
    (tmp_path / "README.md").write_bytes(b"readme")
    assert source_hash(tmp_path) == first


def test_missing_module_error_names_the_build_command(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "NATIVE_SITE", tmp_path / "absent")
    monkeypatch.setitem(sys.modules, "organ_engine", None)  # import fails
    with pytest.raises(NativeEngineUnavailable, match="tools/build_engine.py"):
        native.load_native()


def test_api_version_mismatch_asks_for_a_rebuild(monkeypatch):
    monkeypatch.setitem(sys.modules, "organ_engine",
                        SimpleNamespace(API_VERSION=999, SOURCE_HASH="0"))
    with pytest.raises(NativeEngineUnavailable, match="rebuild"):
        native.load_native()


def test_build_check_reports_missing_build(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(native, "NATIVE_SITE", tmp_path / "absent")
    monkeypatch.setitem(sys.modules, "organ_engine", None)
    assert build_engine.main(["--check"]) == 1
    assert "not built" in capsys.readouterr().out


def test_installed_build_matches_sources(native):  # skipped without a build
    assert native.API_VERSION == REQUIRED_API_VERSION
    assert native.SOURCE_HASH == source_hash(), \
        "stale build: run python tools/build_engine.py"


def test_fixture_skips_only_when_the_module_is_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "NATIVE_SITE", tmp_path / "absent")
    monkeypatch.setitem(sys.modules, "organ_engine", None)
    with pytest.raises(pytest.skip.Exception):
        load_native_or_skip()
    monkeypatch.setitem(sys.modules, "organ_engine",
                        SimpleNamespace(API_VERSION=999, SOURCE_HASH="0"))
    with pytest.raises(pytest.fail.Exception, match="rebuild"):
        load_native_or_skip()
