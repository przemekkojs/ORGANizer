# Pakiet dodatków, fala 1 — plan

> **Wykonanie:** pięć równoległych sesji (A–E), Sonnet z niskim wysiłkiem, każda we własnym worktree. Każda czyta ten plik (nagłówek i swoją część), projekt i `CLAUDE.md`.

**Cel:** punkty 1, 2, 3, 5, 7–10, 12–15 projektu.
**Projekt:** `docs/superpowers/specs/2027-01-02-addons-design.md`
**Technologie:** Python 3.11, PySide6, Rust (PyO3).

## Zasady dla każdej sesji
- **Nie uruchamiaj testów** (ani `pytest`, ani `cargo test`). Pisz testy, sprawdzenie zrobi sesja główna. Dozwolone jest `cargo check`.
- Rób tylko swoją część. Równolegle pracują inne sesje w tych samych plikach: zmieniaj miejscowo, bez przeformatowań i refaktoryzacji.
- Commituj po każdym zadaniu, dodając pliki po nazwie (bez `git add -A`, bez `-a`). Nie pushuj, nie przełączaj gałęzi.
- Profile: `ProfileStore.VERSION = 17`, `SUPPORTED_VERSIONS` 1–17, w komentarzu dopisz tylko swoją część. Nowe pola zapisuj tylko, gdy różne od domyślnych; błędne wartości przy odczycie = domyślne.
- Zmiana granicy Rust: `API_VERSION` i `REQUIRED_API_VERSION` = 17.
- Nigdy `QMessageBox`; surowe `QComboBox`/`QSpinBox`/`QSlider` → `Safe*`; kolory tylko z motywu; `midi/` i `sound/` bez Qt; `organizer` nie importuje numpy.
- Nowe pliki opcjonalne dla edycji dopisz do list w `tools/stage.py`.
- Zaktualizuj w `CLAUDE.md` tylko zdania, które Twoja zmiana unieważnia lub wymaga (krótko). Nowe rzeczy do instrukcji dopisz do `docs/manual-todo.md`.
- Na końcu podaj: nazwę gałęzi, listę commitów, co zrobione, czego nie zrobiono lub co niepewne.

## Review Focus
1. Stary profil (v16) po wczytaniu gra jak dotąd poza celowymi zmianami (głębokość żaluzji 12 dB, Width 140) — test w A i C.
2. Włączenie opcji klawiatury lub "I M" przy trzymanych klawiszach nie zostawia wiszących nut — testy w D i E.
3. Auto-volume przerwany, przy zmianie profilu lub zamknięciu okna przywraca rejestrację i żaluzje — test w B.
4. Auto-volume przy braku sygnału (pusty instrument, strumień zamknięty) nie zmienia mastera — test w B.
5. Min wyższy niż max, ustawiony listą lub skanem, nie wycisza klawiatury — test w E.

---

## A. Żaluzje (punkt 1)

**Pliki:** `sound/expression.py`, `sound/protocol.py` (`KeyboardModulation`), `sound/native_mixer.py`, `sound/core.py` (`_apply_modulation`), `organizer/models/organ_objects.py` (`ControllerObject`), `organizer/models/serialization.py`, `organizer/services/organ_components/controllers.py`, `organizer/services/organ_service.py`, `organizer/services/sound_service.py` (`_modulation`), `organizer/ui/panels/controllers_panel.py`, nowy `organizer/ui/widgets/swell_curve_view.py`.

### A1. Krzywe
- `SWELL_SHAPES = ("quadratic", "linear", "sqrt", "log", "scurve")`, `DEFAULT_SWELL_SHAPE = "quadratic"`, `DEFAULT_SWELL_DEPTH_DB = 12.0`, `MAX_SWELL_DEPTH_DB = 48.0`.
- `swell_curve(shape: str, p: float) -> float` (0→0, 1→1): `1-(1-p)**2`, `p`, `sqrt(p)`, `log10(1+9p)`, `p*p*(3-2p)`.
- `swell_params(value, depth_db=DEFAULT_SWELL_DEPTH_DB, shape=DEFAULT_SWELL_SHAPE)`: `gain_db = -depth*(1-f(p))`; cutoff przy zamknięciu `closed = max(800, 20000*(1500/20000)**(depth/24))`, cutoff `closed*(20000/closed)**p`.
- `KeyboardModulation` i `NativeMixer.set_modulation` dostają `swell_depth_db: float | None = None`, `swell_shape: str | None = None` (None = domyślne).
- Testy `tests/sound/test_expression.py` (popraw istniejące pod 12 dB):
  - `swell_params(0).gain == approx(10**(-12/20))`; `swell_params(0, 24).cutoff_hz == approx(1500)`; `swell_params(0, 0).gain == 1`.
  - dla każdego kształtu `swell_curve(s, 0) == 0`, `swell_curve(s, 1) == approx(1)`, rosnąca.

### A2. Model i przesył
- `ControllerObject.swell_depth_db: float = 12.0`, `swell_shape: str = "quadratic"` (klucze JSON o tych nazwach).
- `OrganService.set_swell_shape(object_id: str, *, depth_db: float | None = None, shape: str | None = None) -> None` — tylko `state.swells`, przycina 0..48, nieznany kształt = `ValueError`, zapis odroczony jak `set_voice_synth`.
- `SoundService._modulation` przekazuje wartości z żaluzji klawiatury.
- Testy: zapis/odczyt profilu (pole pominięte gdy domyślne, v16 → 12.0/"quadratic"); `tests/test_sound_service.py`: po `set_swell_shape` wysłany `KeyboardModulation` ma te wartości.

### A3. UI
- Karty **Swell** (nie General Swell, które nie działa na silnik): dotychczasowe kontrolki po lewej (2/3), po prawej (1/3) `SwellCurveView`. Po lewej nowe: suwak `swell-depth` (0..48 dB, etykieta "-12 dB"), combo `swell-shape` ("Quadratic", "Linear", "Square root", "Logarithmic", "S-curve").
- `SwellCurveView(QWidget)`, objectName `swell-curve`: `set_curve(depth_db: float, shape: str)`, `set_value(value: int | None)`. Oś X CC 0..127, oś Y 0..-48 dB, wypełniona krzywa, kropka w bieżącej pozycji (None = 127), przerysowanie na `theme_changed`. Kropka nadąża za pedałem (ta sama ścieżka co `_sync_controller_values`).
- Test UI (wzór: istniejące testy okna): karta ma `swell-curve`; zmiana combo zmienia model; ruch pedału zmienia `view.value()`.

---

## B. Engine (punkty 2, 3)

**Pliki:** `organizer/ui/widgets/spectrum_view.py`, nowy `organizer/services/auto_volume.py` (bez Qt), `organizer/services/sound_service.py`, `organizer/ui/panels/engine_panel.py`. Protokół bez zmian.

### B1. Wykres
- Krzywe gładkie (`QPainterPath`, cubic Catmull-Rom po punktach pasm, przycięte do pola wykresu), wypełnienie od dołu z alfą ok. 70, obrys 2 px. Dry = rola `accent`, wet = rola `success`; filtr (`warning`, przerywana) bez wypełnienia. Legenda "Dry"/"Reverb" w rogu.
- Publiczne API widoku bez zmian. Test: `paintEvent` przez `grab()` z danymi dry i wet nie rzuca.

### B2. Logika auto-volume
- `TARGET_PEAK = 10 ** (-1.5 / 20)`, `MEASURE_MS = 5000`, `PEDAL_NOTES = (36, 48)`, `MANUAL_NOTES = (48, 52, 55, 60, 64, 67, 72, 76, 79, 84)`.
- `new_master(master: float, peak: float) -> float | None`: `None`, gdy `peak <= 0.001` lub `master <= 0`; inaczej `min(1.0, master * TARGET_PEAK / peak)`.
- `chord(keyboards) -> list[tuple[int, int]]` (kanał, nuta): pedał → `PEDAL_NOTES`, **każdy manuał** → `MANUAL_NOTES` (odpowiednik tutti ze wszystkimi sprzęgami; decyzja planu).
- Testy: `new_master(0.8, TARGET_PEAK) == approx(0.8)`; `new_master(0.5, 2*TARGET_PEAK) == approx(0.25)`; `new_master(0.8, 0.01) == 1.0`; `new_master(0.8, 0) is None`.

### B3. Przebieg
- `SoundService.start_auto_volume() -> bool` (False, gdy silnik nie RUNNING lub pomiar trwa), `cancel_auto_volume() -> None`, sygnał `auto_volume_finished(object)` (nowy master float lub None).
- Przebieg: wyślij `DrawnState` ze wszystkimi głosami użytkownika bez `noise_role` i bez stałych głosów, `ModulationChanged` z otwartymi żaluzjami i bez tremolo, potem `NoteEvent` akordu; zbieraj maksimum `Stats.peak` (pomiń pierwszy `Stats`); po `MEASURE_MS` Note Off, przywróć stan, policz, zapisz `master_volume` przez `apply_settings`.
- W trakcie `sync()`/`sync_drawn()` nie nadpisują stanu, a nuty z urządzeń nie idą do silnika. `ReleaseAll`, `sync_registry`, `stop`, `shutdown` przerywają pomiar (bez zmiany mastera).
- UI: przycisk `engine-auto-volume` przy suwaku master, w trakcie tekst "Stop measuring"; suwak i etykieta dB odświeżone po zakończeniu; wynik w pasku statusu.
- Testy (fałszywy proces jak w `tests/test_sound_service.py`): kolejność wiadomości; `Stats(peak=...)` → zapisany master; `cancel` przywraca `DrawnState` i master bez zmian; brak sygnału → `None`; `sync_registry` w trakcie przerywa.

---

## C. Przestrzeń (punkty 12, 13)

**Pliki:** `sound/spatial.py`, `sound/protocol.py` (`ReverbChanged`), `sound/core.py` (`_apply_reverb`), `sound/native_mixer.py`, `sound/reverb/generate.py`, `sound/native.py`, `native/organ_engine/src/{engine,command,py}.rs`, `organizer/models/organ_objects.py`, `organizer/models/engine_options.py`, `organizer/services/organ_components/sound_options.py`, `organizer/services/organ_service.py`, `organizer/services/sound_service.py` (`_reverb`), `organizer/ui/panels/engine_panel.py` (tylko sekcja reverb), `organizer/ui/panels/keyboards_panel.py` (tylko `_position_row` i `_change_keyboard_position`).

### C1. Positiv
- `DEPTHS = ("near", "middle", "far", "positiv")`. W `bus_cues` dla `positiv`: gain 2.0 dB, high 3.0 dB, low 0, delay 0, send 0.45, pan offset 0; `height` i `lr` ignorowane; dodatki pedału zostają.
- UI: przy `positiv` combo lr i height są disabled i pokazują "Center"/"Bottom", model zachowuje zapisane wartości; zmiana depth odświeża oba combo bez renderu całego panelu.
- Testy: `bus_cues(Placement("left","top","positiv")) == bus_cues(Placement("right","bottom","positiv"))`, `.delay_ms == 0`, `.send == 0.45`, `.high_db == 3.0`; UI: disabled i powrót wartości.

### C2. Width
- `DEFAULT_REVERB_WIDTH = 140`, zakres 0..200; `OrganState.reverb_width`; `ReverbChanged.width: int = 140`; `OrganService.set_reverb(reverb_id, dry, room, width: int | None = None)`.
- Rust `Engine::set_reverb_width(width: f32)` (0.0..2.0, wygładzane, bez alokacji w renderze), na wet po `room`: `M=(l+r)/2`, `S=(l-r)/2`; `w<=1`: `S*=w`; `w>1`: `S += (w-1)*highpass(S, 300 Hz)`; `l=M+S`, `r=M-S`. PyO3 `set_reverb_width`.
- Suwak `engine-reverb-width` (0..200, "%") obok dry/room, zachowuje się jak one.
- Testy Rust w module reverb/engine: `w=0` → l==r; `w=1` → bez zmian. Python: zapis/odczyt (140 pomijane), przesyłana wartość.

### C3. Wczesne odbicia
- W `generate.py` przed normalizacją energii dodaj do każdego kanału impulsy szumu przefiltrowanego pasmem środkowym: opóźnienia L `(11, 23, 37, 53, 71)` ms, R `(17, 29, 43, 61, 79)` ms, amplitudy `(0.5, 0.4, 0.3, 0.22, 0.15)` względem szczytu ogona; po `pre_delay`. Deterministyczne.
- Testy: impuls deterministyczny, energia 1 na kanał, L≠R, energia pierwszych 80 ms po pre-delay większa niż bez odbić.

---

## D. Couplery i Floating Division (punkty 5, 14, 15)

**Pliki:** `midi/couplers.py`, `organizer/services/organ_components/keyboards.py` (`_regenerate_couplers`), `organizer/models/organ_objects.py`, `organizer/models/aux_registers.py`, `organizer/services/profile_validation.py`, `sound/protocol.py` (`Feed`), `sound/section_core.py`, `organizer/services/sound_service.py` (`_section`), `organizer/ui/{aux_labels,coupler_order,console_split}.py`, `organizer/ui/widgets/console_view.py`, `organizer/ui/panels/keyboards_panel.py` (checkbox i etykiety couplerów).

### D1. "I M" / "I B"
- `_regenerate_couplers` i uzupełnianie brakujących przy odczycie tworzą `mode` bass/melody także dla `source == destination` (domyślnie wyłączone).
- Routing: trasa krawędziowa z `output == input` **zawęża**: własne wyjście `(channel, note)` klawisza istnieje tylko, gdy nuta jest najniższa (bass) lub najwyższa (melody) z trzymanych na kanale (przy obu: jedna z nich), niezależnie od własnego unisono. Pozostałe trasy, także oktawowe na tę samą klawiaturę i sprzęgi z innych klawiatur, bez zmian. `_edge_outputs` pomija trasy własne. `_unison_targets` jest zgodne z zawężeniem; `direct_notes` dla kanału z trasą własną zwraca wszystkie trzymane nuty źródłowe.
- Testy (`tests/test_couplers*.py` lub obok istniejących testów bass/melody): unisono I + "I M", klawisze 60,64,67 → na kanale I brzmi tylko 67; puszczenie 67 przełącza na 64; z I sprzęgniętym do II na II idą wszystkie trzy; B+M → 60 i 67; włączenie "I M" przy trzymanych daje Note Off dla 60 i 64, wyłączenie daje Note On, po puszczeniu wszystkiego nic nie wisi.
- UI: etykiety jak istniejące bass/melody (np. "I M"); w konsoli w bloku couplerów danej klawiatury; test, że kontrolka istnieje i Generale ją zapamiętują. Przełącznik C ich nie wyłącza (`switch_kind` jest `None` — sprawdź testem).

### D2. B/M w Floating Division
- `aux_registers`: `FLOATING_BASS = "floating:bass"`, `FLOATING_MELODY = "floating:melody"`, dodane w `keys_for`; etykiety "B", "M" w grupie Floating (konsola, Registers, obie matryce).
- `Feed` dostaje `bass: bool = False`, `melody: bool = False`. `SoundService._section` ustawia je tylko na feedach stopów (nie Accessoires). `Section` dla takiego feedu bierze z trzymanych nut kanału min (bass) i/lub max (melody) — osobno dla każdego kanału.
- Testy `tests/sound`: feed z `melody=True`, nuty 60,64,67 → tylko 67; dwa kanały → skrajna z każdego; `tests/test_sound_service.py`: flagi przy włączonym przełączniku.

### D3. Wyłączanie Floating Division
- `OrganState.floating_enabled: bool = True`; `OrganService.set_floating_enabled(enabled: bool)`; `QCheckBox#keyboards-floating-enabled` "Enable Floating Division" w zakładce Keyboards.
- Wyłączone: `_section` pomija stopy (Accessoires bez zmian), konsola (oba okna) nie buduje `console-floating`; stan przełączników zostaje. Zmiana przebudowuje konsolę (dodaj do fingerprintu).
- Testy: brak `console-floating` po wyłączeniu, brak wpisów stopów w sekcji, po włączeniu wracają; zapis/odczyt.

---

## E. Opcje klawiatur (punkty 7–10)

**Pliki:** nowy `midi/keyboard_options.py`, `midi/driver.py`, `midi/couplers.py` (`_key_notes`), `organizer/models/organ_objects.py` (`OrganKeyboard`), `organizer/services/organ_components/keyboards.py`, `organizer/services/organ_service.py`, `organizer/services/midi_components/organ_output.py`, `organizer/ui/panels/keyboards_panel.py` (nowy wiersz karty i skan).

### E1. Mapowanie
- `@dataclass(frozen=True) class KeyOptions: low: int | None = None; high: int | None = None; short_octave: bool = False; no_cis: bool = False; inverted: bool = False`.
- `map_key(options: KeyOptions, note: int) -> int | None`. Kolejność: zakres (poza → None), inwersja `low+high-note`, krótka oktawa / bez Cis.
- `SHORT_OCTAVE = {40: 36, 41: 41, 42: 38, 43: 43, 44: 40}`; przy `short_octave` każda nuta `< 40` → None, nuty `>= 45` bez zmian. `no_cis`: 37 → None.
- Testy: powyższa tabela; `KeyOptions(low=36, high=96, inverted=True)`: 36→96, 96→36, 35→None; domyślne: tożsamość dla 0..127.

### E2. Driver
- `MidiDriver.set_key_options(options: Mapping[int, KeyOptions])` (kanał logiczny → opcje, pełny zestaw); jak `set_transpose` przenosi trzymane nuty. Stosowane w `_key_notes` do nuty trafiającej na kanał (po strefach, przed transpozytorem i couplerami), bez nut sostenuto (`HELD`). Także ścieżka bez couplerów.
- Testy: krótka oktawa przez driver (40 → wychodzi 36, 37 → nic); zmiana opcji przy trzymanym klawiszu i puszczenie nie zostawia nuty.

### E3. Model, serwis, UI
- `OrganKeyboard.key_low/key_high: int | None`, `short_octave/no_cis/inverted: bool` (klucze JSON o tych nazwach).
- `OrganService.set_keyboard_options(object_id: str, **changes) -> None`: `short_octave` wyłącza `no_cis` i odwrotnie (ostatni wygrywa) i każde z nich wyłącza `inverted`; `inverted` wymaga `low` i `high` oraz wyłączonych obu (`ValueError`); `low > high` → zamiana miejscami; wyczyszczenie zakresu wyłącza `inverted`. Klawiatury na wspólnym kanale zmieniają się razem (jak sostenuto).
- `OrganOutput._apply_couplers` wywołuje `set_key_options`.
- Karta: combo `keyboard-key-low`, `keyboard-key-high` ("Any" + nazwy nut, C wielkie = 36), przycisk `keyboard-range-scan` (dwa kolejne `scan_for_note`, kolejność dowolna, komunikat w pasku statusu), checkboxy `keyboard-short-octave`, `keyboard-no-cis`, `keyboard-invert` (disabled, gdy niedozwolone).
- Testy: reguły wykluczeń i zamiana min/max (także po skanie w odwrotnej kolejności); zapis/odczyt; UI disabled.
