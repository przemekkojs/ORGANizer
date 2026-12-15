# Organ Engine Plan 9: Import from Archives (.rar, .zip) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import Hauptwerk sample sets straight from their downloaded archives (`*.CompPkg.Hauptwerk.rar`, multi-volume `.rar` + `.r00`.. or `.partN.rar`, `.zip`) without installing them in Hauptwerk. Only the files the chosen perspective needs are extracted, into a fresh temporary folder, with protection against hostile archive contents, and the folder is removed afterwards.

**Architecture:** A bundled 7-Zip command-line program (`7z.exe` + `7z.dll`, the full build, because the standalone `7za.exe` cannot read RAR) is driven by `voicelib/archives/` in plan 5's import worker process. `sevenzip.py` runs 7-Zip safely and parses its technical listing. `safety.py` validates every entry name and the volume set (Qt-free, pure). `extract.py` extracts an explicit, validated list of entries into a fresh empty directory, watches disk space while it runs, and checks the result with `lstat`. `source.py` turns a set of archives into plan 3's `SampleSetSource`. It extracts definitions, temperaments and package descriptions first, then, once a definition and perspective are known, exactly the sample files that `build_preview` will read. Plan 5's worker gains the `"archives"` source kind; its picker gains the archive entry.

**Tech Stack:** Python 3.11+ (`subprocess`, `zipfile` for test fixtures), 7-Zip 24.09 or later (x64 command line, bundled), plan 3 `voicelib`, plan 5 worker and dialogs, pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-organ-engine-design.md` (Polish), section 5 ("Źródła": the installed folder first, archives in a later plan; one import = one perspective; unreadable files skipped and reported; disk space checked; a cancel leaves no garbage), section 11, section 12 (plan 9 depends on 3 and 5). Builds on plan 3 (`SampleSetSource`, `scan_installation`, `read_definition`, `build_structure`, `OrganStructure.filtered_keys`, `build_preview`, `run_import`) and plan 5 (`ImportSourceSpec(kind="archives", archives=...)`, `WorkerSession`, `ImportSourceDialog`, `voicelib.features.ARCHIVES`, progress phases `"list"`/`"extract"`, the temp sweep). Plans 3 and 5 must be merged first.

## Global Constraints

- **Qt tests without pytest-qt:** a `qtbot` parameter below is shorthand for the repo's pattern (`tests.fakes.qt_app()`, `tests.fakes.wait_until`); do not add pytest-qt (see plan 5's Global Constraints).
- **Archives are untrusted data.** Extraction goes only into a fresh, empty directory created for that source. Nothing from an archive is executed or imported as code; definitions are parsed by plan 3's reader, which refuses DTDs and entities. 7-Zip runs with its absolute path, `cwd` set to an empty neutral folder (never the extraction folder), stdin closed, no shell, no window.
- Entry names are validated before extraction (Task 2); 7-Zip receives an explicit UTF-8 list file of validated names, with wildcard matching off (`-spd`). Links, absolute paths, drive or UNC prefixes, `..` parts, alternate data streams, reserved device names and encrypted entries are never extracted. After extraction an `lstat` walk removes any reparse point, symlink or unexpected file, and checks every expected file's size.
- Disk: the declared unpacked size of the selection plus a 1 GiB margin must be free before starting; a watchdog stops 7-Zip when free space falls below the margin. Entry and size caps stop size bombs.
- Read-only on the user's archive folder (for example `D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents`). Tests never write there; real-archive tests are optional, list only, and extract only into a temp folder.
- The temp root is short (`%LOCALAPPDATA%\ORGANizer\x\<8 hex>`), because Hauptwerk paths are long and Python on Windows without long-path support fails above 260 characters; an entry whose final path would exceed 250 characters is reported and skipped.
- Every extraction folder is removed when the source is closed (next `OpenSource`, `Shutdown`, EOF), and the worker removes every leftover folder under `%LOCALAPPDATA%\ORGANizer\x\` when it starts (one import dialog at a time; plan 5 guarantees one session).
- 7-Zip is not in the repository: `vendor/7zip/` is git-ignored and filled by `tools/vendor_7zip.py` from an official installer the user provides, checked against the SHA-256 in `vendor/7zip.lock.json` (committed). Tests that need the real program skip when it is absent; all others use a fake runner.
- Known failures on the base commit: `tests/test_engine_benchmark.py::test_no_loss_at_1000_msgs_per_second_mixed`, `tests/test_engine_benchmark.py::test_keyboard_path_p99_under_2ms`, `tests/test_theme_integration.py::test_full_window_builds_with_stylesheet_applied`. Gate: no failures except these three.

## Review Focus

1. **A hostile name escapes the extraction folder** (`..\..\x.dll`, `C:\x`, `\\server\x`, `a\b:stream`, `CON.wav`, a trailing dot, a symlink entry pointing outside). Pinned by Task 2 `test_hostile_names_are_rejected` (parametrised) and Task 3 `test_post_walk_removes_links_and_unexpected_files`.
2. **A size bomb or full disk** (declared sizes lie, or the disk fills during extraction). Pinned by Task 3 `test_watchdog_stops_on_low_disk` and `test_size_mismatch_is_reported_and_file_removed`, and Task 2 `test_caps_reject_huge_listings`.
3. **Cancel or a crash in the middle of a 10 GB extraction.** 7-Zip must be killed, the folder removed, and the next worker start must sweep leftovers. Pinned by Task 3 `test_cancel_kills_7zip_and_removes_the_folder` and Task 4 `test_worker_start_sweeps_leftovers`.
4. **Multi-volume and multi-archive sets** (St. Maximin `.rar` + `.r00`..`.r02`; Caen's definition in one archive and its packages in four others; the user picks the second volume; a volume is missing). Pinned by Task 2 `test_volume_sets` and Task 4 `test_definition_and_packages_in_different_archives`.
5. **The extracted subset is not what `build_preview` reads** (a missed release file shows up as a missing-file problem; extra files waste disk). Pinned by Task 4 `test_needed_files_equal_the_preview_reads`.

---

## Decisions this plan makes

- **7-Zip, not a Python RAR library.** The user's archives are RAR4 (`Rar!\x1a\x07\x00`, verified on all eight); Python has no maintained pure RAR decoder, and `rarfile` needs an external `unrar` anyway. 7-Zip reads RAR4, RAR5 and ZIP with one program (`.7z` archives are deliberately not offered). The full `7z.exe` + `7z.dll` is needed: the standalone `7za.exe` has no RAR support.
- **Version and source:** the newest 7-Zip x64 release available at Task 0 (24.09 or later; older versions had RAR-related security fixes), taken from the official MSI (`7z<ver>-x64.msi` from 7-zip.org) by an administrative extract (`msiexec /a <msi> /qn TARGETDIR=<abs folder>`), which unpacks files without installing anything. Files kept: `7z.exe`, `7z.dll`, `License.txt`, `readme.txt`. The user downloads the MSI, or explicitly allows the controller to download it.
- **Listing:** `7z l -slt -ba -sccUTF-8 -p<dummy> -- <archive>`. The dummy password (`-pORGANIZER-NO-PASSWORD`) prevents an interactive prompt on encrypted archives; an archive with encrypted headers then fails to list with exit code 2 and is reported as encrypted.
- **Extraction:** `7z x -y -bso0 -bse1 -bsp1 -sccUTF-8 -scsUTF-8 -spd -p<dummy> -o<dest> -- <archive> @<listfile>`. Never `-spf` (absolute paths), `-snl` (links as links) or `-sns` (alternate streams). Progress comes from `-bsp1` percentages on stdout.
- **Exit codes:** 0 OK; 1 warning (some files failed: verified by the post-walk); 2 fatal error; 7 command line error; 8 not enough memory; 255 user stopped. Anything but 0 or 1 raises `ArchiveError` with the code and the last stderr lines.
- **Two-stage extraction:** stage 1 extracts every `OrganDefinitions\*.Organ_Hauptwerk_xml`, `Temperaments\*.Temperament_Hauptwerk_xml` and `OrganInstallationPackages\<id>\*.InstallationPackageDefinition_Hauptwerk_xml` entry (small). Stage 2, after the definition and perspective are chosen, extracts exactly `needed_files(structure, perspective)`, mapped to entry names case-insensitively (`OrganInstallationPackages\<id 6 digits>\<path with backslashes>`). A perspective change extracts only what is still missing. The installed Hauptwerk folder, when known, is added as a fallback package root (plan 3 hint).
- **Caps:** at most 500 000 entries per archive set; declared unpacked total at most 2 TiB; an entry whose packed size is at most 1/1000 of its declared size and above 256 MiB is refused as a likely bomb.
- **Junk** such as `.DS_Store` and `__MACOSX\` entries (Lipiny has `.DS_Store`) is never extracted (it is never needed).
- **Licence:** 7-Zip is GNU LGPL 2.1+, with the unRAR licence restriction for the RAR code (the unRAR code may not be used to re-create the RAR compression algorithm) and BSD 3-clause/2-clause parts. ORGANizer runs `7z.exe` as a separate program and changes nothing in it. Ship `License.txt` unchanged next to the binaries, name 7-Zip with its licence in the third-party notices (plan 8), and state where its source code is available (7-zip.org). This is not legal advice; the user decides (questions list).

---

## File Structure

| File | Change |
|---|---|
| `vendor/7zip.lock.json` | Create: version, file names, SHA-256 (committed) |
| `.gitignore` | `vendor/7zip/` |
| `tools/vendor_7zip.py` | Create: administrative extract of the MSI, hash check, copy into `vendor/7zip/` |
| `voicelib/archives/__init__.py` | Create (numpy-free) |
| `voicelib/archives/sevenzip.py` | Create: locate, run, list, parse, errors |
| `voicelib/archives/safety.py` | Create: name validation, caps, volume sets |
| `voicelib/archives/extract.py` | Create: `extract_entries`, watchdog, post-walk, temp roots, sweep |
| `voicelib/archives/source.py` | Create: `ArchiveSource`, `needed_files` |
| `voicelib/features.py` | `ARCHIVES = True` |
| `voicelib/worker_session.py`, `voicelib/worker.py` | archives kind, extraction before preview, cleanup, sweep |
| `organizer/ui/dialogs/import_source_dialog.py` | archive picker |
| `tests/voicelib/archive_fixtures.py` | Create: zip builders and a fake 7-Zip runner |
| `CLAUDE.md`, `README.md`, `voicelib/README.md` | Modify |

---

### Task 0: Obtain 7-Zip with the user

**Model:** the controller session itself, with the user (it needs consent to download and the user's choice of version).

**Files:**
- Create: `tools/vendor_7zip.py`, `vendor/7zip.lock.json`
- Modify: `.gitignore`

- [ ] **Step 1:** Ask the user: "Archive import needs 7-Zip's command-line program (LGPL, with the unRAR restriction). May I download the official x64 MSI of the latest 7-Zip release from https://www.7-zip.org/download.html, or will you download it yourself?" Do not download anything without a clear yes. If the user downloads it, ask for the file path.
- [ ] **Step 2:** Write `tools/vendor_7zip.py <msi path>`: runs `msiexec /a "<msi>" /qn TARGETDIR="<abs temp folder>"` (a fresh empty folder in `%TEMP%`), finds `Files\7-Zip\{7z.exe,7z.dll,License.txt,readme.txt}`, computes SHA-256 of each, compares with `vendor/7zip.lock.json` when it exists (mismatch: stop with an error), copies them into `vendor/7zip/`, and with `--record` writes the lock file instead (`{"version": "...", "files": {"7z.exe": "<sha256>", ...}}`). `--verify` (no MSI) only checks `vendor/7zip/` against the lock file and exits non-zero on a mismatch or a missing file (plan 8 runs it at build time). Run it with `--record` on the user's MSI, then run `vendor\7zip\7z.exe i` and check that the format list contains `Rar` and `Rar5`.
- [ ] **Step 3:** Add `vendor/7zip/` to `.gitignore`. Commit:

```bash
git add tools/vendor_7zip.py vendor/7zip.lock.json .gitignore
git commit -m "build: pinned 7-Zip vendoring tool"
```

---

### Task 1: Running 7-Zip and parsing its listing

**Model:** implementer Sonnet 5.5; reviewer Opus 5.5. Subprocess handling and a text parser; the reviewer checks the process flags and the cancel path.

**Files:**
- Create: `voicelib/archives/__init__.py`, `voicelib/archives/sevenzip.py`, `tests/voicelib/archive_fixtures.py`
- Test: `tests/voicelib/test_sevenzip.py`

**Interfaces:**
- Produces:

```python
SEVENZIP_ENV = "ORGANIZER_7Z"
DUMMY_PASSWORD = "ORGANIZER-NO-PASSWORD"
class ArchiveError(Exception):       # .code: int | None, .detail: str
class SevenZipMissing(ArchiveError)
class ArchiveEncrypted(ArchiveError)
@dataclass(frozen=True)
class ArchiveEntry:
    path: str            # as listed, original separators
    size: int            # declared unpacked bytes (0 for folders)
    packed: int | None
    is_dir: bool
    encrypted: bool
    is_link: bool        # "Symbolic Link"/"Hard Link" fields present, reparse attribute, or a unix mode starting with "l"
    attributes: str
def find_7zip(extra_dirs: Iterable[Path] = ()) -> Path
    # order: env ORGANIZER_7Z; extra_dirs; <repo>/vendor/7zip/7z.exe; next to sys.executable (frozen, plan 8) under "7zip/7z.exe".
    # No "%ProgramFiles%/7-Zip" fallback: an installed copy has an unpinned, possibly old version with known parser CVEs, and
    # the security review covers only the pinned build (user decision; add it back only if the user asks).
    # The file must be named 7z.exe and have 7z.dll beside it, else it is skipped. None -> SevenZipMissing.
def parse_slt(text: str) -> list[ArchiveEntry]       # blocks separated by blank lines, "Key = Value" lines
class SevenZip:
    def __init__(self, exe: Path, *, neutral_cwd: Path) -> None
    def list(self, archive: Path, cancel: CancelToken | None = None) -> list[ArchiveEntry]
    def extract(self, archive: Path, dest: Path, listfile: Path, *,
                on_percent: Callable[[int], None] | None = None,
                cancel: CancelToken | None = None,
                watchdog: Callable[[], str | None] | None = None) -> int   # returns the exit code (0 or 1); raises otherwise
```
Process rules: `subprocess.Popen([...], cwd=neutral_cwd, stdin=DEVNULL, stdout=PIPE, stderr=PIPE, creationflags=CREATE_NO_WINDOW)`, never `shell=True`; output decoded as UTF-8 with `errors="replace"`. A reader thread per pipe. Every 0.2 s the caller's `cancel` is checked and the `watchdog` called (it returns a reason to stop or `None`); on cancel or a stop reason the process is terminated, waited for up to 5 s and killed, and `ImportCancelled` or `ArchiveError(reason)` is raised. `-bsp1` progress lines (`" 42% 13 - name"`, carriage-return separated) give `on_percent`. Listing exit code 2 with "Wrong password" or "Can not open encrypted archive" in stderr -> `ArchiveEncrypted`.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_slt_files_dirs_and_flags()           # synthetic -slt text: file, folder (Folder = +), Encrypted = +, Symbolic Link = x, Attributes "A_ -lrwxrwxrwx"
def test_parse_slt_backslash_paths_and_unicode()    # "OrganDefinitions\\Szczecinek.Organ_Hauptwerk_xml", "Pédale\\036.wav"
def test_find_7zip_order_and_dll_requirement(tmp_path, monkeypatch)
def test_missing_7zip_raises(tmp_path, monkeypatch)
def test_list_command_line_is_safe(fake_popen)      # args contain -slt -ba -sccUTF-8 -pORGANIZER-NO-PASSWORD "--"; cwd is the neutral folder; no shell
def test_extract_command_line_is_safe(fake_popen)   # -spd -scsUTF-8 -o<dest> @listfile; never -spf, -snl, -sns
def test_exit_codes_map_to_errors(fake_popen)       # 2, 7, 8, 255 -> ArchiveError(code); 1 -> returned
def test_encrypted_listing_raises(fake_popen)
def test_cancel_terminates_the_process(fake_popen)
def test_watchdog_reason_stops_the_process(fake_popen)
def test_percent_callback(fake_popen)
@pytest.mark.skipif(not has_7zip(), reason="7-Zip not vendored")
def test_real_list_of_a_zip(tmp_path)               # zip built with zipfile -> entries and sizes match
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_sevenzip.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**, with `fake_popen` (a scripted Popen stand-in) in `archive_fixtures.py`.

- [ ] **Step 4: Run** `python -m pytest tests/voicelib/test_sevenzip.py -v`. Expected: PASS (the real test skips without the vendored program).

- [ ] **Step 5: Commit**

```bash
git add voicelib/archives tests/voicelib
git commit -m "feat(voicelib): safe 7-Zip runner and listing parser"
```

---

### Task 2: Entry validation, caps and volume sets

**Model:** implementer Opus 5.5; reviewer Fable 5.2. Security-relevant validation: one missed case writes outside the folder.

**Files:**
- Create: `voicelib/archives/safety.py`
- Test: `tests/voicelib/test_archive_safety.py`

**Interfaces:**
- Produces:

```python
MAX_ENTRIES = 500_000
MAX_TOTAL_BYTES = 2 * 1024**4
BOMB_RATIO = 1000
BOMB_MIN_BYTES = 256 * 1024**2
MAX_FINAL_PATH = 250
RESERVED = {"CON", "PRN", "AUX", "NUL", "COM1".."COM9", "LPT1".."LPT9", "CONIN$", "CONOUT$"}
def safe_relative(name: str) -> PurePosixPath | None
    # None when: empty; starts with "/" or "\\"; has a drive ("C:") or any ":"; UNC/"\\?\" prefix; a part that is "", ".", ".."
    # (after splitting on both separators); a part with a control char (< 0x20) or one of <>"|?*; a part ending in "." or " ";
    # a part whose stem (before the first ".") is in RESERVED (case-insensitive)
def junk(name: PurePosixPath) -> bool             # .DS_Store, Thumbs.db, desktop.ini, __MACOSX/ parts
@dataclass(frozen=True)
class Rejected: path: str; reason: str            # "unsafe-name", "link", "encrypted", "bomb", "too-long", "duplicate"
@dataclass(frozen=True)
class CheckedListing: files: dict[str, tuple[PurePosixPath, ArchiveEntry]]   # key = casefolded posix path
                      rejected: tuple[Rejected, ...]; total_bytes: int
def check_listing(entries: list[ArchiveEntry], dest_len: int) -> CheckedListing
    # raises ArchiveError for > MAX_ENTRIES or > MAX_TOTAL_BYTES; folders are dropped (created implicitly);
    # two entries equal when casefolded -> the second is "duplicate"; dest_len + len(path) + 1 > MAX_FINAL_PATH -> "too-long"
@dataclass(frozen=True)
class VolumeSet: first: Path; volumes: tuple[Path, ...]
def volume_sets(paths: Iterable[Path]) -> tuple[list[VolumeSet], list[str]]
    # groups chosen files: "X.rar" + "X.r00".."X.rNN"; "X.part1.rar".."X.partN.rar" (any digit count); single .rar/.zip;
    # choosing any volume selects its set; a gap or a missing first volume -> an error string per set ("St.Maximin.2.21.CompPkg.Hauptwerk.r01 is missing")
```

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name", ["..\\..\\x.dll", "a/../../b", "C:\\x.wav", "C:x.wav", "\\\\server\\s\\x", "\\\\?\\C:\\x",
                                  "/etc/x", "\\x", "a\\b:stream", "CON.wav", "dir\\nul", "a\\b. ", "a\\b.", "a\x01b", "a|b", ""])
def test_hostile_names_are_rejected(name)
def test_normal_hauptwerk_names_pass()             # "OrganInstallationPackages\\001694\\Caen\\GO\\Montre 8\\036-c.wav", "Pédale\\x.wav"
def test_links_encrypted_and_bombs_are_rejected()
def test_case_duplicates_are_rejected()
def test_too_long_paths_are_rejected()
def test_caps_reject_huge_listings()
def test_junk_is_recognised()
def test_volume_sets(tmp_path):
    # files X.rar, X.r00, X.r01, X.r02 -> one set (first X.rar, 4 volumes) whichever is chosen; X.r01 missing -> error;
    # Y.part1.rar..Y.part3.rar; Z.zip alone; mixed choice of two sets -> two sets
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_archive_safety.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/voicelib/test_archive_safety.py -v`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib/archives/safety.py tests/voicelib
git commit -m "feat(voicelib): archive entry validation, caps and volume sets"
```

---

### Task 3: Extraction with watchdog, verification and cleanup

**Model:** implementer Opus 5.5; reviewer Fable 5.2. Disk-filling, killing and post-verification; errors here leave gigabytes behind or let a planted link through.

**Files:**
- Create: `voicelib/archives/extract.py`
- Test: `tests/voicelib/test_archive_extract.py`

**Interfaces:**
- Consumes: Tasks 1-2; plan 3 `CancelToken`, `ProgressFn`, `Progress`.
- Produces:

```python
DISK_MARGIN = 1024**3
def temp_base() -> Path                               # %LOCALAPPDATA%\ORGANizer\x (created)
def new_extraction_root() -> Path                     # temp_base() / 8 hex chars; created empty; never reused; writes "<root>.owner" (beside it, never inside) with the creating process id
# sweep skips a root whose "<root>.owner" names a process that is still alive (psutil.pid_exists), so a second ORGANizer
# instance's worker never deletes an extraction in progress; test_sweep_keeps_roots_of_live_processes pins it.
def sweep_extraction_roots() -> list[str]             # removes every folder and every leftover "*.lst" list file under temp_base(); errors are returned, not raised
def remove_tree(path: Path) -> None                   # rmtree that clears read-only flags and never follows links (os.lstat/os.unlink on reparse points)
@dataclass(frozen=True)
class ExtractResult: extracted: tuple[str, ...]; problems: tuple[Rejected, ...]
def extract_entries(zip7: SevenZip, archive: Path, listing: CheckedListing, wanted: Iterable[str], dest: Path, *,
                    progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> ExtractResult
```
Rules for `extract_entries`:
1. `wanted` are casefolded posix keys of `listing.files`; unknown keys become `Rejected(key, "missing")`. Keys already present in `dest` with the declared size are skipped (a perspective change).
2. Free space of `dest`'s volume must be at least the declared size of the rest plus `DISK_MARGIN`, else `ArchiveError("not enough disk space: ...")` before anything is written.
3. The list file (UTF-8, one original entry path per line, `\r\n`) is written to `dest.parent / (dest.name + ".lst")`, outside `dest`, and deleted afterwards.
4. Watchdog (every 0.2 s): stop when free space < `DISK_MARGIN`, or when free space has dropped by more than declared size + 64 MiB since the start.
5. Progress: phase `"extract"`, `bytes_total` = declared bytes, `bytes_done` from the percentage, `current` = archive name.
6. Post-walk over `dest` with `os.scandir` and `lstat` (never following links): a symlink, junction or other reparse point (`st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`) is removed and reported as `"link"`; a file that is not an expected key is removed (`"unexpected"`); an expected file whose size differs from the declared one is removed (`"size-mismatch"`).
7. On cancel or any exception: `remove_tree(dest)` and re-raise. The caller owns `dest` otherwise.

- [ ] **Step 1: Write the failing tests** (zip archives from `zipfile`; the fake runner for edge cases)

```python
def test_extracts_only_the_wanted_files(tmp_path)                   # real 7-Zip (skip if absent): zip with 5 files, want 2 -> exactly 2
def test_second_call_skips_existing_files(tmp_path)
def test_not_enough_space_fails_before_writing(tmp_path, monkeypatch)   # disk_usage patched
def test_watchdog_stops_on_low_disk(tmp_path, monkeypatch)          # fake runner keeps running; free space drops -> ArchiveError, dest removed
def test_post_walk_removes_links_and_unexpected_files(tmp_path)     # fake runner creates a symlink/junction (skip if not permitted) and an extra file
def test_size_mismatch_is_reported_and_file_removed(tmp_path)
def test_cancel_kills_7zip_and_removes_the_folder(tmp_path)
def test_listfile_lives_outside_dest_and_is_deleted(tmp_path)
def test_sweep_removes_leftovers(tmp_path, monkeypatch)             # LOCALAPPDATA patched to tmp_path; a leftover folder, its "<name>.lst" and "<name>.owner" all go
def test_sweep_keeps_roots_of_live_processes(tmp_path, monkeypatch) # owner file with os.getpid() -> root kept; with a dead pid -> removed
def test_remove_tree_does_not_follow_junctions(tmp_path)            # a junction to an outside folder: outside content survives
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_archive_extract.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement.** Junctions in tests: `subprocess.run(["cmd", "/c", "mklink", "/J", link, target])` (no admin rights needed); symlinks skip when not permitted.

- [ ] **Step 4: Run** `python -m pytest tests/voicelib/test_archive_extract.py -v`. Expected: PASS (real-7-Zip tests skip when it is absent).

- [ ] **Step 5: Commit**

```bash
git add voicelib/archives/extract.py tests/voicelib
git commit -m "feat(voicelib): guarded archive extraction with disk watchdog and post-walk"
```

---

### Task 4: Archive source and worker integration

**Model:** implementer Opus 5.5; reviewer Opus 5.5. It joins plan 3's structure to archive entries and changes the worker's request flow.

**Files:**
- Create: `voicelib/archives/source.py`
- Modify: `voicelib/features.py`, `voicelib/worker_session.py`, `voicelib/worker.py`
- Test: `tests/voicelib/test_archive_source.py`, `tests/voicelib/test_worker_session.py`

**Interfaces:**
- Consumes: Tasks 1-3; plan 3 `read_definition`, `build_structure` (with the Task 5 walker), `OrganStructure.filtered_keys`, `SampleSetSource`, `scan_installation`, `build_preview`; plan 5 `ImportSourceSpec`, `WorkerSession`.
- Produces:

```python
def needed_files(structure: OrganStructure, perspective: str | None) -> set[tuple[int, str]]
    # (package_id, path) of every attack and release sample of every stop's filtered_keys(stop, perspective),
    # i.e. exactly the files build_preview reads headers for
def entry_key(package_id: int, path: str) -> str        # "organinstallationpackages/<id:06d>/<path with / >" casefolded
class ArchiveSource:
    def __init__(self, archives: Sequence[Path], *, installed_root: Path | None, zip7: SevenZip) -> None
    def open(self, progress, cancel) -> list[DefinitionEntry]
        # volume_sets -> errors raise ArchiveError; list every set (phase "list"); check_listing per set;
        # stage 1 extraction of definitions, temperaments and package definition files into one new_extraction_root();
        # returns scan_installation(self.sample_set_source())
    def sample_set_source(self) -> SampleSetSource
        # definition_dirs/temperament_dirs/package_roots of the extraction root, plus the installed root's package folder as a fallback
    def prepare(self, definition: Path, perspective: str | None, progress, cancel) -> list[Problem]
        # needed_files -> entry keys -> per archive set extract_entries; keys in no archive and not in the installed fallback
        # are left for build_preview to report as missing-file; Rejected entries become Problems ("archive-<reason>")
    def close(self) -> None                               # remove_tree(root); idempotent
```
Worker changes: `WorkerSession` sweeps `sweep_extraction_roots()` once at start (before reading requests). `OpenSource` with kind `"archives"` closes the previous `ArchiveSource`, builds a new one (`installed_root` = the remembered installed root if the spec carries one in `root`), calls `open`, and replies `SourceOpened`. `BuildPreview` on an archive source first calls `prepare(definition, perspective)` (phase `"extract"`), adds its problems to the preview's, then `build_preview(source.sample_set_source(), ...)`. `RunImport` is unchanged (it copies from the extraction root). `Shutdown`, EOF and the next `OpenSource` call `close()`. `ArchiveError` becomes `Failed(rid, "source", message)`; `SevenZipMissing` becomes `Failed(rid, "source", "7-Zip is missing from this installation.")`. `features.ARCHIVES = True`.

- [ ] **Step 1: Write the failing tests** (`make_mini_set` from plan 3 packed into zips with `zipfile`; most tests need the real 7-Zip and skip without it, the needed-files test does not)

```python
def test_needed_files_equal_the_preview_reads(mini_set)          # == set(build_preview(...).wav_info) for "front" and "rear"
def test_open_lists_definitions_from_a_zip(tmp_path)
def test_definition_and_packages_in_different_archives(tmp_path)  # definition zip + two package zips
def test_prepare_extracts_only_the_perspective(tmp_path)          # rear package files absent after "front"
def test_perspective_change_extracts_only_the_rest(tmp_path)
def test_full_import_from_archives_then_close_removes_the_root(tmp_path)
def test_missing_volume_fails_open(tmp_path)
# tests/voicelib/test_worker_session.py
def test_worker_start_sweeps_leftovers(tmp_path, monkeypatch)
def test_archive_source_round_trip_through_the_worker(tmp_path)
def test_eof_closes_the_archive_source(tmp_path)
def test_missing_7zip_is_a_source_failure(tmp_path, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/voicelib/test_archive_source.py tests/voicelib/test_worker_session.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run** `python -m pytest tests/voicelib -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add voicelib tests/voicelib
git commit -m "feat(voicelib): archive sample-set source in the import worker"
```

---

### Task 5: Picker UI, docs and the optional real-archive check

**Model:** implementer Sonnet 5.5; reviewer Sonnet 5.5. Dialog wiring and docs. Step 4 is the controller with the user.

**Files:**
- Modify: `organizer/ui/dialogs/import_source_dialog.py`, `organizer/ui/theming/settings.py` (`import_archive_dir`, `save_import_archive_dir`), `CLAUDE.md`, `README.md`, `voicelib/README.md`
- Create: `tests/voicelib/test_real_archives.py`
- Test: `tests/test_import_sources.py`

**Interfaces:**
- Produces: the picker item "Hauptwerk archives (.rar, .zip)..." opens a themed file dialog (`QFileDialog.getOpenFileNames` with `DontUseNativeDialog` off, filter `Archives (*.rar *.r?? *.zip)`), groups the choice with `volume_sets`, shows the sets in `QListWidget#import-source-archives` (name, volume count, total size) and the errors in `QLabel#dialog-error`, and sends `OpenSource(ImportSourceSpec("archives", root=<remembered installed root or None>, archives=<first volumes>))`. The last archive folder is remembered in `UiSettings.import_source_root`'s sibling key `import_archive_dir`. While `"list"`/`"extract"` run, plan 5's progress dialog shows them.
- Produces: `tests/voicelib/test_real_archives.py` (skipped unless `ORGANIZER_ARCHIVE_DIR` is set and 7-Zip is vendored): lists every `*.rar` set in that folder, checks `check_listing` rejects nothing but junk, and stage-1 extracts the definitions of the smallest set into a temp root, then removes it. It never writes into the archive folder.

- [ ] **Step 1: Write the failing tests**

```python
def test_archive_item_groups_volumes_and_opens(qtbot, tmp_path, monkeypatch)   # file dialog stubbed with X.r01 -> one set, OpenSource sent with X.rar
def test_volume_error_is_shown(qtbot, tmp_path, monkeypatch)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m pytest tests/test_import_sources.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**, then the docs. `CLAUDE.md`: `voicelib/archives` (7-Zip bundled under `vendor/7zip`, `tools/vendor_7zip.py`, the lock file, the safety rules, two-stage extraction, temp roots and the sweep). `README.md`: importing from archives, disk space needed (the extraction plus the library copy), and the 7-Zip licence note. `voicelib/README.md`: the archive API.

- [ ] **Step 4 (optional, controller with the user):** with the user's permission, run `$env:ORGANIZER_ARCHIVE_DIR="D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents"; python -m pytest tests/voicelib/test_real_archives.py -v -rs` (read-only on that folder; the extraction goes to `%LOCALAPPDATA%`). Then, if the user wants, import Szczecinek (one archive, 3.4 GB) through the app, and St. Maximin by choosing its `.r01` volume (checks volume grouping). Write the timings and disk use in the task report.

- [ ] **Step 5: Run** `python -m pytest -q` (only the three known failures) and commit:

```bash
git add organizer tests CLAUDE.md README.md voicelib/README.md
git commit -m "feat(ui): import from Hauptwerk archives; docs"
```

---

## Execution models

- **Controller session:** Opus 5.5. It runs Task 0 and Task 5 Step 4 with the user.
- **Per task:** see each task's **Model:** line. Tasks 2 and 3 get Fable 5.2 reviews because they are the security boundary for untrusted archives.
- **Final whole-branch review:** Fable 5.2, as a security review: names reaching 7-Zip unvalidated, a 7-Zip switch that enables paths/links/streams, a code path that writes outside the extraction root, cleanup that follows a junction, a temp root that survives a cancel or crash.
- **Fallback when Fable 5.2 is unavailable:** Opus 5.5 for the Task 2 and Task 3 reviews and the final security review; for the security review, run it twice with two independent Opus 5.5 reviewers and merge the findings.

---

## Interfaces for later plans

- **Plan 8 (distribution):** ship `vendor/7zip/{7z.exe,7z.dll,License.txt,readme.txt}` as `<app>/7zip/` (`find_7zip` looks next to `sys.executable`); list 7-Zip in the third-party notices; check the hashes at build time with `tools/vendor_7zip.py --verify`.
- **Library:** `voicelib.archives.ArchiveSource`, `needed_files`, `sweep_extraction_roots`.
