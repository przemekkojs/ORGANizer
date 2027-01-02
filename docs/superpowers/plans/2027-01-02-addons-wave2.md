# Pakiet dodatków, fala 2 — plan

> **Wykonanie:** dwie równoległe sesje (H, K), Sonnet z niskim wysiłkiem, każda we własnym worktree.

**Cel:** dzielona klawiatura (punkt 16) i zablokowany typ profilu.
**Projekt:** `docs/superpowers/specs/2027-01-02-addons-design.md`.

## Zasady
Jak w nagłówku `2027-01-02-addons-wave1.md` ("Zasady dla każdej sesji"), z jedną zmianą: **profil ma teraz `ProfileStore.VERSION = 19`**, `SUPPORTED_VERSIONS` 1–19. Testy piszesz, ale ich nie uruchamiasz.

## Review Focus
1. Zmiana podziału lub A/B/D przy trzymanych klawiszach nie zostawia wiszących nut (test w H).
2. Profil bez nowych pól gra jak dotąd (testy w H i K).
3. W zablokowanym profilu da się nadal przypisać urządzenia, grać, zapisać Generale i kombinacje (test w K).
4. Zablokowanie nie przecieka na następny wczytany profil (test w K).
5. Klawisz podziału poza zakresem klawiatury jest przycinany do zakresu (test w H).

---

## H. Dzielona klawiatura

**Model** (`organ_objects.py`, `OrganKeyboard`): `split_enabled: bool = False`, `split_key: int | None = None` (pierwsza nuta dyszkantu), `voice_ranges: dict[int, str]` — tylko `"bass"` / `"discant"`; brak wpisu = cały. Zapisywane tylko, gdy niedomyślne.

**Serwis:**
- `OrganService.set_keyboard_split(object_id: str, *, enabled: bool | None = None, key: int | None = None) -> None`. Włączenie bez klawisza daje 61 (cis1). Klawisz przycinany do `key_low`..`key_high` (brak = 0..127), także po zmianie zakresu.
- `OrganService.set_voice_range(keyboard_id: str, voice_id: int, value: str) -> None` — `"all"` / `"bass"` / `"discant"`, inne = `ValueError`. Usunięcie głosu z klawiatury usuwa wpis.

**Silnik:** w `sound/protocol.py` `KeyboardsChanged` dostaje drugie pole `splits: tuple[tuple[str, int, tuple[tuple[int, str], ...]], ...] = ()` (klawiatura, klawisz, (głos, zakres)); tylko klawiatury z włączonym podziałem. Kształt `keyboards` bez zmian. `sound/core.py`: jeden test "czy głos gra tę nutę" (bass: `note < key`, discant: `note >= key`) używany w `_note_event` i `_desired`; zmiana wpisu klawiatury restartuje jej klawisze. Liczy się nuta docierająca na klawiaturę (po couplerach). Głosy-szumy i stałe głosy bez zmian. Tylko wbudowany silnik.

**UI:**
- Karta w Keyboards: checkbox `keyboard-split`, lista `keyboard-split-key` (nazwy nut jak w listach zakresu, tylko z zakresu), przycisk `keyboard-split-scan` (pierwszy naciśnięty klawisz; poza zakresem = komunikat w pasku statusu, bez zmiany).
- Registers, wiersz głosu: lista `voice-range-<keyboard_id>-<voice_id>` z "A", "B", "D". Na niedzielonej klawiaturze wyłączona i pokazuje "A"; zapisany wybór zostaje.

**Testy:** `tests/sound`: podział 61, głos bass gra 60 a nie 61, discant odwrotnie; zmiana podziału przy trzymanej nucie włącza/wyłącza głos bez wiszących nut. Serwis: przycinanie, zapis/odczyt, usunięcie głosu. UI: lista wyłączona bez podziału i wraca po włączeniu.

---

## K. Zablokowany typ profilu

**Model:** `OrganState.locked: bool = False` (zapis tylko gdy `True`). `InstrumentPlan.locked: bool = False`; `Template` czyta `"locked"` z JSON (domyślnie `False`), a `create_profile_from_plan` przenosi je do stanu. Istniejące Small/Medium/Large zostają bez blokady (instrumenty przyjdą w następnej fali).

**Serwis:** `class ProfileLockedError(ValueError)` z komunikatem "This instrument is locked and cannot be changed." Na fasadzie `OrganService` dekorator dla metod zmieniających definicję; przy `state.locked` rzucają ten błąd i nic nie zmieniają:
`add_keyboard, remove_keyboard, rename_keyboard, set_keyboard_position, set_keyboard_options, set_manual_rank, set_keyboard_swell, set_swell_shape, set_reverb, set_floating_enabled, add_voice, assign_voice, remove_voice, remove_voices, update_voice, set_voice_synth, apply_voice_fit, remove_voice_fit, set_voice_width, auto_width, set_voice_sample, set_voice_noise_role, set_voice_synthesized, set_accessory_sample, set_tremolo_rate, set_tremolo_depth, import_configuration`, oraz `add_controller` / `remove_controller` / zmiana nazwy dla rodzaju "Swell", oraz `set_keyboard_split` i `set_voice_range` (powstają w sesji H; dodaj je, jeśli już są, inaczej zgłoś w raporcie).

**Dozwolone jak dotąd:** urządzenia i wejścia (`assign_keyboard`, `set_keyboard_inputs`, `clear_keyboard_channel`), pedały (urządzenie, CC, zakres CC), przypisania MIDI, Generale, kombinacje, Crescendo, rejestracje, granie, master, strojenie i temperacja, tryb silnika, kolejność w konsoli, zmiana nazwy i usunięcie profilu.

**UI:** kontrolki zablokowanych operacji są wyłączone (nie ukryte) w Keyboards, Registers, Swells, Engine (pogłos) i w menu kontekstowych głosów; na zakładce Instrument etykieta `profile-locked` "Locked instrument". Wewnętrzne wywołania przy wczytywaniu profilu nie mogą trafiać w dekorator.

**Testy:** każda metoda z listy rzuca `ProfileLockedError` na zablokowanym stanie (parametryzowane); dozwolone działają (przypisanie urządzenia, Generał, kombinacja); po wczytaniu zwykłego profilu blokady nie ma; zapis/odczyt; `create_profile_from_plan(locked=True)`; UI: wybrane kontrolki `isEnabled() is False`.
