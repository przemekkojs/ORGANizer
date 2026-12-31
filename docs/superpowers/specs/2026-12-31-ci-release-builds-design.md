# Release builds for Windows, macOS and Linux in GitHub Actions

## Intent
More people can test ORGANizer. On macOS and Linux a tester downloads a package,
runs it, plugs in a MIDI keyboard and plays the built-in sound engine.

## Goals
- Pushing a `v*` tag (as `tools/release.ps1` does) builds all three packages and
  attaches them to a **draft** GitHub release; the owner publishes it.
- A manual "test build" button (`workflow_dispatch`) builds the same packages from
  any branch and keeps them as workflow artifacts, without a release.

## Not now
- Hauptwerk or other external programs on macOS/Linux (virtual ports).
- Intel Macs, ARM Linux, installers, Apple notarization, signing in CI.
- Editions other than `full`.

## Approaches
- **A. CI builds all three.** One command, one place. The Windows ZIP is unsigned.
- **B. CI builds only macOS and Linux.** Windows signing stays, but the packages
  come from two places.
- **C. A plus a manual test build.** Portability can be fixed without new tags.
  **Chosen by the owner.** A signed Windows ZIP can still replace the CI one in
  the draft.

## Design
`.github/workflows/release.yml`: one matrix job on `windows-latest`,
`macos-latest` (Apple Silicon) and the oldest supported x86_64 Ubuntu runner (so
the binary runs on older distributions). Each: Python, Rust, requirements,
`python tools/build_app.py --edition full`, package self-test, upload. A second job
creates the draft release once all three succeeded.

Needed changes:
- `tools/build_app.py`: per-system archive names (`win64`, `macos-arm64`,
  `linux-x86_64`). macOS and Linux archives must keep execute permissions and
  symlinks, which the current `zipfile` code does not (use `.tar.gz`, or `ditto`
  for a macOS `.app` ZIP).
- `packaging/organizer.spec`: a `.app` bundle and icon on macOS.
- Linux: PortAudio and the Qt system libraries installed on the runner, PortAudio
  included in the package.
- `organizer/selftest.py` fails without an open audio stream, and CI runners may
  have no audio device. CI gets an explicit switch that accepts a failed stream
  and still requires the engine to load; local releases keep the strict check.
- Whatever the first runs show to be Windows-only. Windows behaviour and
  `tools/release.ps1` stay unchanged.
- `README.md` / `docs/guides/development.md`: how a tester starts the package
  (macOS "unidentified developer" override, Linux unpack and run) and how to
  trigger a test build. The user manual is not touched.

## Tests
The package self-test on each system is required. The full test suite is not part
of the release workflow: it has only run on Windows and takes about 30 minutes.

## Constraints and risks
- Nothing has been run on macOS or Linux yet. Neither the workflow nor CI can
  prove audible sound or MIDI input there; only a tester can.
- The manual button appears on GitHub only once the workflow is on `main`.

## Left to the builder
Action versions, caching, exact archive commands, release notes text.
