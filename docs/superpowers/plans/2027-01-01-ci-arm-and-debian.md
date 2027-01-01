# Debian, Raspberry Pi and Windows ARM64 Builds Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (chosen by the owner).

**Spec:** [the addition of 2027-01-01](../specs/2026-12-31-ci-release-builds-design.md)

## Global Constraints
- Names `...-win64.zip` unchanged; new `...-win-arm64.zip`, `...-linux-aarch64.tar.gz`.
- A failed `windows-11-arm` build does not block the draft release; all else does.
- Push only `ci/arm-and-debian`; merging to `main` is asked separately.

## Review Focus
- x64 and ARM64 Windows archives never overwrite each other in a release.
- A Raspberry Pi tester on Bookworm: the libraries named in the README suffice.
- A failed ARM64 Windows build: the release is still drafted.
- A failed Debian check: no release.
- `gh release` receives only archives.

### Task 1: Windows ARM64 archive name
- `tools/build_app.py`: `platform_tag("win32", "ARM64") == "win-arm64"`, `("win32", "AMD64") == "win64"`; any `win*` tag is a ZIP. Test in `tests/test_build_app.py` first.

### Task 2: Workflow
- Matrix adds `windows-11-arm`, `ubuntu-22.04-arm`; `continue-on-error` only for `windows-11-arm`.
- Job `debian` (both Linux packages): run the unpacked package's `--self-test` in `docker run debian:12` with only the desktop libraries installed.
- `release: needs: [build, debian]`. Text checks in `tests/test_release_workflow.py` first.
- README and `docs/guides/development.md`: the new packages and the Debian libraries.

### Task 3: Runs
- Temporary branch trigger, push, fix until green, remove the trigger. If `python-rtmidi` cannot be compiled on ARM64 Windows after a reasonable attempt, drop that target and report.
