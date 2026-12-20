# Refactor: podział dużych klas na mniejsze jednostki

## Cel i powód

Pliki `main_window.py` (2458 linii), `organ_service.py` (1989), `midi_service.py` (1713), `driver.py` (1125), `organ_objects.py` (831) i `profile_store.py` (771) są trudne w utrzymaniu: dużo metod, dużo funkcji pomocniczych, każda zmiana wymaga przeczytania ogromnego pliku. Cel: rozbić je na małe, spójne klasy/moduły sterowane przez jedną klasę główną (fasadę), w całym projekcie.

## Cele

- Każda duża klasa zostaje fasadą, która tworzy wyspecjalizowane komponenty i deleguje do nich.
- Każdy komponent ma jedną odpowiedzialność i da się go zrozumieć bez czytania reszty.
- Funkcje pomocnicze trafiają do modułu najbliżej komponentu, który z nich korzysta (wspólne: osobny moduł).
- Zero zmian zachowania: żadnych poprawek błędów ani nowych funkcji w trakcie.

## Nie-cele

- Zmiana formatu plików profilu, protokołu MIDI, kanałów zarezerwowanych, UI.
- Zmiana publicznego API `MidiService`, `OrganService`, `MainWindow`, `MidiDriver` (nazwy klas, publiczne metody, sygnały Qt, argumenty).
- Przepisywanie testów (poza minimalnymi poprawkami opisanymi niżej).

## Anty-cele (porażka, nawet gdy testy przechodzą)

- Fasada zamieniona w puste przekaźniki bez realnego podziału odpowiedzialności.
- Cykliczne zależności między komponentami albo komponenty sięgające do prywatnych pól fasady.
- Zmiana zależności między pakietami: `organizer` zależy od `midi`, nigdy odwrotnie; `midi` nadal bez Qt.

## Ograniczenia

- Python 3.11+, PySide6; wątki: driver i skany działają poza wątkiem UI, blokady (`_lock`, `_endpoint_config_lock`) i kolejka wysyłki muszą zachować semantykę.
- Testy używają fałszywek (`tests/fakes.py`), nie potrzeba sprzętu MIDI. Suita musi przechodzić po każdym kroku (`python -m pytest`).
- Testy sięgają do kilku prywatnych elementów `MidiService`: `_devices`, `_rescan()`, `_apply_couplers()`. Fasada ma je nadal udostępniać (np. jako delegujące metody/właściwości), żeby testy działały bez zmian.

## Ustalone przez użytkownika

- Podział w całym projekcie, wzorzec: klasa główna + klasy pomocnicze.
- Publiczne API czterech klas głównych zostaje bez zmian.
- Praca plik po pliku, z uruchomieniem testów po każdym kroku.

## Proponowany podział (propozycja Claude'a, do dopracowania przez wykonawcę)

Nazwy modułów/klas są orientacyjne.

### `MidiService` (`organizer/services/midi_service.py`) → pakiet `organizer/services/midi/`
- Zadania w tle: `_Task`, `_TaskSignals`, `_begin_job`, `_run_job`, `_job_completed`, `_run_auxiliary`.
- Skanowanie i wykrywanie urządzeń: `_rescan`, `scan_*`, `_matches_scan`, `_effective_info`, `_owning_profile_id`.
- Połączenia i rejestracja endpointów: `_configure_device_endpoints`, `_set_endpoint_connection`, `_resolve_endpoint`, `_register_assigned_devices`.
- Przypisania kontrolerów, feedback i echo: `_emit_assignment_message`, `sync_control_outputs`, `pulse_control_output`, `mirror_input_message`, `_record_echo` i pokrewne.
- Wysyłanie stanu organów: głosy, sprzęgła, `_send_messages`, kolejka, `_wait_for_message`, echa oczekujące.
- Wybór kanałów: `suggested_channel`, `validate_channel_assignment`, `_preferred_channel`.

### `OrganService` (`organizer/services/organ_service.py`)
- Profile (tworzenie, wczytywanie, zapis, usuwanie, zmiana nazwy).
- Zestawy kombinacji i same kombinacje.
- Konfiguracje Crescendo.
- Generale.
- Klawiatury i sprzęgła.
- Głosy i kontrolery (w tym generalny swell).
- Przypisania MIDI i `midi_control_ids`/`midi_control_states`.
- Wspólne funkcje pomocnicze (`_new_id`, `_required_name`, `_string`, ...) w osobnym module.

### `MainWindow` (`organizer/ui/main_window.py`)
- Panele w osobnych plikach (`ui/panels/`): klawiatury i sprzęgła, kontrolery, generale, kombinacje, Crescendo, głosy, profile i status urządzeń.
- Okno główne składa panele i przekazuje sygnały/serwisy.

### Pozostałe
- `midi/driver.py`: sprzęgła kanałowe, mapowanie kanałów i zapis/odczyt konfiguracji jako osobne klasy.
- `profile_store.py`: odczyt/zapis plików i walidacja osobno.
- `organ_objects.py`: modele osobno od serializacji (`to_dict`/`from_dict` i `_read_*`).

## Kolejność prac (propozycja Claude'a)

1. `MidiService`  → 2. `OrganService` → 3. `MainWindow` → 4. `driver.py` → 5. `profile_store.py` i `organ_objects.py`. Po każdym kroku pełna suita testów; każdy krok osobnym commitem.

## Zostawione wykonawcy

Dokładne nazwy i granice komponentów, sposób przekazywania zależności (konstruktor vs. callbacki), czy dzielić na pakiet czy pojedyncze pliki, aktualizacja `CLAUDE.md` i README o nowy układ.

## Kryterium ukończenia

Wszystkie testy przechodzą bez zmian (poza ewentualnymi importami), aplikacja uruchamia się, żaden z wymienionych plików nie przekracza około 600 linii, a `CLAUDE.md` opisuje nowy układ.

## Decyzje podjęte po przeglądzie (wybory Claude'a, do sprawdzenia przez użytkownika)

- **Ścieżki importu:** `organizer.services.midi_service`, `organizer.services.organ_service`, `organizer.ui.main_window`, `midi.driver`, `organizer.models.organ_objects` zostają i nadal eksportują dotychczasowe nazwy (re-eksporty tam, gdzie kod się przenosi). Testy importują `MidiService` z `organizer.services.midi_service` i wywołują `MainWindow._apply_combination_states` bezpośrednio na klasie; oba muszą działać bez zmian.
- **Nazwy pakietów:** żeby nie kolidować z biblioteką `midi`, komponenty `MidiService` trafiają do `organizer/services/midi_components/` (nie `services/midi/`); analogicznie `organ_components/` i `ui/panels/`.
- **Weryfikacja zachowania:** czysta ekstrakcja bez zmiany kolejności operacji, blokad i logiki wątków. Poza testami użytkownik robi na końcu ręczny test w aplikacji (z loopMIDI) i może porównać log `midi.traffic`.
- **Limit ~600 linii:** dotyczy też nowych plików, ale to wartość orientacyjna; `main_window.py` może go nieznacznie przekroczyć, jeśli układ interfejsu tego wymaga.
- **Panele UI:** mogą być podklasami `QWidget` z własnymi sygnałami; `MainWindow` je składa i przekazuje dalej. `_poll_midi` i metody dotykające wielu paneli zostają w `MainWindow`.
- **Pozostałe pliki:** `driver.py`, `profile_store.py`, `organ_objects.py` zachowują dotychczasowy interfejs importów; mogą stać się pakietami z re-eksportami.
- **Git:** osobna gałąź `refactor/split-large-classes`, jeden commit na krok, bez zatrzymywania się między krokami, chyba że testy padną.
