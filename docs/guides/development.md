# Development

## Run

Python 3.11 or newer is required.

```powershell
python -m pip install -r requirements-dev.txt
python tools/build_engine.py
python -m organizer.main
```

`tools/build_engine.py` builds the built-in sound engine (a Rust extension) into
this checkout and needs a [Rust toolchain](https://rustup.rs) (1.80 or newer).
Run it again after the engine sources change. Without a build the app runs, but
the engine reports an error and makes no sound.

## Build the package

```powershell
python -m pip install -r requirements-dev.txt
python tools/build_engine.py
python tools/build_app.py
```

The result is the folder `dist/ORGANizer/` and `dist/ORGANizer-<version>-win64.zip`
(the version is `__version__` in `organizer/__init__.py`). The script refuses to
package a missing or outdated sound engine, and asks you to close ORGANizer if
the previous build is running.

On macOS and Linux the same command writes
`dist/ORGANizer-<version>-macos-arm64.tar.gz` (with `ORGANizer.app`) or
`...-linux-x86_64.tar.gz`. Linux needs the `libportaudio2` package to build; the
result carries its own copy.

### Editions

`packaging/editions.toml` defines the editions (`lite`, `standard`, `full`):
which of `synth`, `sampler`, `voice_params` and `fit` are in, and the limits on
voices and polyphony. The repository itself is "full" (`edition/__init__.py`).

```powershell
python tools/build_app.py --edition lite
python tools/build_app.py --edition full --no-fit --max-voices 64
```

`--nuitka` (experimental, `python -m pip install nuitka`, MSVC build tools)
compiles the sources to machine code without docstrings instead of freezing them
with PyInstaller. The result goes to `dist/nuitka/`; `release.ps1` does not use it.
Names and interface texts stay readable in the binary.

With `--edition` or an override, the package is built from a copy of the sources
in `build/stage` that does not contain the excluded code (`tools/stage.py`), with
its own engine build (compiled limits and Cargo features; no prior
`build_engine.py` needed). The ZIP is named `ORGANizer-<version>-<edition>-win64.zip`,
or `...-<edition>-custom-win64.zip` with any of `--no-synth`, `--no-sampler`,
`--no-voice-params`, `--no-fit`, `--max-voices`, `--max-polyphony`. Without
`--edition` and overrides the package is built from the sources as they are.

New optional code must be imported inside a function or under an
`if edition....:` condition, and added to the lists in `tools/stage.py`;
`tests/test_stage.py` and `tests/test_stage_import.py` check every edition.

The engine counts voices by the numbers the app passes with each source, so its
voice limit does not stop someone who changes the Python code.

### Code signing

Signing is off unless a certificate is named. Install the Windows SDK (its
"Signing Tools" provide `signtool.exe`), make the certificate available in the
Windows certificate store (for a Certum cloud certificate: log in to SimplySign
Desktop), and set its SHA-1 thumbprint:

```powershell
$env:ORGANIZER_SIGN_THUMBPRINT = "<thumbprint>"
python tools/build_app.py
```

`--sign <thumbprint>` does the same for one build. `ORGANizer.exe` and the sound
engine are signed, timestamped and verified before the ZIP is written; if that
fails, no ZIP is written. The variable also covers `tools/release.ps1`.
The thumbprints of installed certificates:

```powershell
Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Format-List Subject, Thumbprint, NotAfter
```

To use the package, unpack the ZIP anywhere and run `ORGANizer.exe`; Python and
Rust are not needed. loopMIDI and Hauptwerk are installed separately. Settings,
profiles and the voice library stay in `~/.organizer`, so an update is replacing
the program folder.

To check a package (sound engine, sample-set import and that the window builds)
without opening it,
run this in PowerShell (`ORGANizer.exe` has no console, so the shell has to be
told to wait for it):

```powershell
$check = Start-Process .\dist\ORGANizer\ORGANizer.exe -Wait -PassThru -ArgumentList '--self-test', 'report.json', '"C:\path\to\small set"', '"C:\path\to\empty library"'
$check.ExitCode
```

The exit code is 0 when every check passes; `report.json` has the details,
including the edition, its limits and that the excluded modules are absent. The sample set
folder contains `OrganDefinitions` and `OrganInstallationPackages`. The first
organ in it is imported in full into the library folder, so use a small set.

### Release

```powershell
.\tools\release.ps1 -Version 0.2.0
```

Run it on a clean `main`. It sets the version, builds the engine, runs all tests
(about 30 minutes), builds and checks a package of every edition, then commits,
tags and pushes to GitHub. It stops at the first failure. `-Edition <name>`
builds one edition. `-NoPush` rehearses everything without a commit, tag or push,
from any branch. `-NoSynth`, `-NoSampler`, `-NoVoiceParams`, `-NoFit`,
`-MaxVoices` and `-MaxPolyphony` need `-NoPush`: a custom package is never
published. `--no-test` skips the tests and also publishes nothing;
add `--force-push` to publish an untested release anyway. 

The pushed tag starts `.github/workflows/release.yml`, which builds the `full`
edition for Windows (x64, ARM64), macOS (Apple Silicon) and Linux (x86_64,
aarch64), checks each package (the Linux ones also in Debian 12) and
attaches them to a **draft** GitHub release. Check it and press "Publish". The
Windows ZIP made there is not signed: to release a signed one, replace it in the
draft with the ZIP from `dist/`. A run fails when the tag is not
`v<__version__>`.

To try the packages without a release: GitHub > Actions > release > "Run
workflow", pick a branch, and download the artifacts from the finished run. The
button appears once the workflow is on `main`. The check on those machines runs
without an audio device (`ORGANIZER_SELF_TEST_NO_AUDIO=1`), so sound and MIDI on
macOS and Linux are only proven by a tester.

LuaLaTeX is also needed for a release: the script rebuilds the
[user manual](documentation.md) when the version changes.
