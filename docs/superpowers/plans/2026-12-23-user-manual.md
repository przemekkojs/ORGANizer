# User Manual Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the long README with a styled LaTeX user manual exported to one PDF.

**Architecture:** LaTeX sources in `docs/manual/` (shared style, English text, images), built by `tools/build_docs.py` with `latexmk -lualatex`. Screenshots come from a script that runs the real app on a demo profile. `release.ps1` rebuilds the PDF with the new version.

**Tech Stack:** LuaLaTeX (MiKTeX), KOMA-Script, Python 3.13, PySide6, PowerShell.

**Spec:** `docs/superpowers/specs/2026-12-23-user-manual-design.md`

## Global Constraints

- Work on a branch (`docs/user-manual`), not on `main`.
- Only installed LaTeX packages and fonts; no new runtime dependency of the app. `fancyhdr` is not installed (use `scrlayer-scrpage`).
- The only exported file is `docs/manual/ORGANizer-Manual.pdf`; it is committed.
- Spelling `ORGANizer`; cover: `#111419`, logo and name centred, `© Przemysław Kojs 2026` bottom centre, `Version X.Y.Z` top right.
- Neutral instruction-manual English. Nothing promised that the app lacks; write from the code and the running app, not from the old README.
- Credit, verbatim: `Designed and developed by Przemysław Kojs, with the assistance of Claude Code, ChatGPT and Google Gemini.`
- Hosts: Hauptwerk and GrandOrgue are tested; other MIDI hosts "should work".
- loopMIDI: link to `https://www.tobias-erichsen.de/software/loopmidi.html` only, never bundled.
- Start condition for Task 1: the owner has picked a theme from `docs/manual/prototypes/`.

## Review Focus

- The screenshot script runs on the owner's machine: it must not read or write the real `~/.organizer`, open a real MIDI port or start audio (test in Task 2).
- The PDF is open in a viewer while building: clear error, old PDF left intact (test in Task 1).
- LaTeX missing or a compile error: non-zero exit with the log's first error, no stale PDF reported as new (test in Task 1).
- A release rehearsal (`-NoPush`) or a failed release must leave the tree clean, PDF included (test in Task 4).
- The checkout path contains spaces (the release test checkout does): every subprocess gets argument lists, not strings (tests in Tasks 1 and 4).

---

### Task 1: Build script and style skeleton

**Files:**
- Create: `tools/build_docs.py`, `docs/manual/style/organizer-manual.sty`, `docs/manual/style/cover.tex`, `docs/manual/en/main.tex`, `docs/manual/images/logo.png` (1024 px, from `organizer/ui/favicon.ico`)
- Modify: `.gitignore` (add `docs/manual/en/version.tex`; intermediates go to `build/manual/`, already ignored)
- Test: `tests/test_build_docs.py`

**Interfaces:**
- Produces: `read_version(root: Path) -> str`; `build(root: Path, run=subprocess.run) -> Path` (returns the PDF path, raises `BuildError(str)`); `main() -> int`. `version.tex` defines `\manualversion`. The style provides the chosen prototype's cover, headings, `note`/`warning` boxes, a UI-name macro `\ui{}`, a key macro `\key{}`, and an annotated-figure environment used by Task 3.

- [ ] **Step 1: Write the failing tests** (fake `run`; temporary root with a space in its name)

```python
def test_version_comes_from_the_package(root):
    assert read_version(root) == "0.1.0"

def test_build_writes_version_and_exports_one_pdf(root, fake_latex):
    pdf = build(root, run=fake_latex)
    assert pdf == root / "docs/manual/ORGANizer-Manual.pdf"
    assert r"\newcommand{\manualversion}{0.1.0}" in (root / "docs/manual/en/version.tex").read_text()
    assert isinstance(fake_latex.args, list) and "-lualatex" in fake_latex.args

def test_failed_compile_keeps_the_old_pdf_and_reports_the_error(root, failing_latex):
    old = root / "docs/manual/ORGANizer-Manual.pdf"; old.write_bytes(b"old")
    with pytest.raises(BuildError, match="! Undefined control sequence"):
        build(root, run=failing_latex)
    assert old.read_bytes() == b"old"

def test_missing_latex_and_locked_pdf_raise_build_error(root, monkeypatch, fake_latex): ...
    # run raising FileNotFoundError -> "latexmk not found"; replace raising PermissionError -> "close the PDF"
```

- [ ] **Step 2: Run** `python -m pytest tests/test_build_docs.py -q` — FAIL (no module)
- [ ] **Step 3: Implement** `tools/build_docs.py`: compile into `build/manual/`, then move to the final path with `os.replace` from a temporary copy; subprocess timeout 600 s.
- [ ] **Step 4: Run the tests** — PASS
- [ ] **Step 5: Move the chosen prototype's styling into `style/`**, `main.tex` with cover, table of contents and empty chapters; run `python tools/build_docs.py`, render page 1-2 to PNG and check the cover constraints.
- [ ] **Step 6: Commit** `docs: manual build script and theme`

### Task 2: Screenshot script

**Files:**
- Create: `tools/dev/docs_screenshots.py`, `docs/manual/images/*.png`
- Test: `tests/test_docs_screenshots.py`

**Interfaces:**
- Consumes: `OrganService()`, `MidiService(organ_service, rtmidi_module=FakeRtMidi(...))` from `tests/fakes.py`, `MainWindow(...)`, `UiSettings`.
- Produces: `isolate_home(folder: Path)` (sets `USERPROFILE`, `HOME`, `ORGANIZER_DISABLE_SOUND=1`); `build_demo(organ_service)`; `capture(window, out: Path) -> list[Path]`; files `images/<tab title, lower case>.png` for every tab plus `concert.png`.

- [ ] **Step 1: Write the failing test**

```python
def test_screenshots_cover_every_tab_and_leave_the_user_home_alone(tmp_path):
    before = snapshot(Path.home() / ".organizer")   # names and mtimes
    run_script("--out", tmp_path / "out dir")        # subprocess, QT_QPA_PLATFORM=offscreen
    names = {p.name for p in (tmp_path / "out dir").glob("*.png")}
    assert {"instrument.png", "keyboards.png", "registers.png", "swells.png", "crescendo.png",
            "generals.png", "combinations.png", "engine.png", "console.png", "about.png"} <= names
    assert snapshot(Path.home() / ".organizer") == before
```

- [ ] **Step 2: Run** `python -m pytest tests/test_docs_screenshots.py -q` — FAIL
- [ ] **Step 3: Implement.** `isolate_home` runs before any `organizer` import. Midnight theme, fixed window 1280×860, `QWidget.grab()`. Demo profile: Pedal and two manuals with fictional device names, about 20 voices of all types, couplers, two Generals, a few Crescendo stages, one Swell.
- [ ] **Step 4: Run the test** — PASS
- [ ] **Step 5: Run without offscreen** (`python tools/dev/docs_screenshots.py`), look at every PNG (fonts present, nothing clipped, no personal data).
- [ ] **Step 6: Commit** `docs: manual screenshots`

### Task 3: Manual text

**Files:**
- Create: `docs/manual/en/chapters/NN-<name>.tex`, one per item 1-17 of the spec's Contents
- Modify: `docs/manual/en/main.tex`, `docs/manual/ORGANizer-Manual.pdf`

**Interfaces:**
- Consumes: the macros from Task 1, the images from Task 2.

Sources of truth: `organizer/ui/` (labels exactly as shown), `organizer/services/`, `voicelib/README.md`, `sound/README.md`, `midi/README.md`, the v0.1.0 release notes (`gh release view v0.1.0`: requirements and platform tables, limitations).

- [ ] **Step 1: Chapters 1-6** (introduction, installation with the unsigned-executable note, quick start, hosts, overview, tabs with numbered screenshot annotations). Verify each described control exists under that name.
- [ ] **Step 2: Chapter 7**, voice library and composite instruments: import from folders and ZIPs, reuse of library voices across sample sets in one profile, compass extension, reverbs, licence duty.
- [ ] **Step 3: Chapters 8-17.** Future plans list and Acknowledgements (`Testers`: `Jan Kowalski`) as in the spec.
- [ ] **Step 4: Build**, then check the log has no undefined references and no `Overfull \hbox` above 5 pt; render all pages and look at each.
- [ ] **Step 5: Commit** `docs: user manual text`

### Task 4: Release rebuilds the manual

**Files:**
- Modify: `tools/release.ps1`
- Test: `tests/test_release_script.py`

**Interfaces:**
- Consumes: `py -3.13 tools/build_docs.py` (Task 1).

- [ ] **Step 1: Extend the tests.** The fake `py` writes `docs/manual/ORGANizer-Manual.pdf` on `build_docs`; `Checkout` commits an initial PDF. Expected step order: `["build_docs", "build_engine", "-m pytest", "build_app", "make_mini_set"]`. Add `"build_docs"` to the failing-step cases; assert the release commit contains both the version file and the PDF; assert `-NoPush` leaves `git status --porcelain` empty and the PDF unchanged.
- [ ] **Step 2: Run** `python -m pytest tests/test_release_script.py -q` — FAIL
- [ ] **Step 3: Implement:** "Build the manual" step right after the version is set; commit version file and PDF together; `finally` restores both when nothing was committed.
- [ ] **Step 4: Run the tests** — PASS
- [ ] **Step 5: Commit** `build: release rebuilds the manual`

### Task 5: README, credit, guides

**Files:**
- Modify: `README.md`, `CLAUDE.md`, `organizer/ui/about_page.py`
- Create: `docs/guides/documentation.md`, `docs/guides/development.md`
- Delete: `docs/manual/prototypes/`
- Test: `tests/test_version.py`

**Interfaces:**
- Produces: `AboutPage().credit_label` (`QLabel#about-credit`).

- [ ] **Step 1: Write the failing test**

```python
def test_about_credits_the_assistants():
    qt_app()
    assert AboutPage().credit_label.text() == (
        "Designed and developed by Przemysław Kojs, with the assistance of "
        "Claude Code, ChatGPT and Google Gemini.")
```

- [ ] **Step 2: Run** `python -m pytest tests/test_version.py -q` — FAIL; implement; PASS
- [ ] **Step 3: Move** the README's Run, Build and Release sections to `development.md`.
- [ ] **Step 4: Rewrite README:** marketing description with composites first, `images/console.png`, link `docs/manual/ORGANizer-Manual.pdf`, credit, licence. No language note yet.
- [ ] **Step 5: Write `documentation.md`** (the "Zaktualizuj dokumentację" procedure: changes since the last commit touching `docs/manual/`, text, What's new, screenshots, build, visual check) and add the `CLAUDE.md` rule: the manual changes only when the owner asks; fix CLAUDE.md's references to the README.
- [ ] **Step 6: Run** `python -m pytest tests/test_version.py tests/test_build_docs.py tests/test_release_script.py -q` — PASS
- [ ] **Step 7: Commit** `docs: short README, credit and documentation guides`
