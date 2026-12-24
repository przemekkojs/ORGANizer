# Etap 3 (releasy wg czasu klawisza): plik wznowienia

Stan na 2026-12-24. Wstrzymane na prośbę właściciela.

- Gałąź: `claude/relaxed-moser-a6f01e`
- Worktree: `D:\Programming\Repos\ORGANizer\.claude\worktrees\relaxed-moser-a6f01e`
- Baza: `478ce76` (main). Praca jest w commicie `wip:` z tym plikiem. Bez merge i push.
- Plan: `2026-12-24-stage-3-releases.md`; projekt: `../specs/2026-12-24-stage-3-releases-design.md`
- Projekt zaakceptowany przez właściciela ("Akceptuję, wdrażaj").

## Ustalenia (odstępstwa od planu)

- Maksymalnie 4 releasy łącznie (`release` + 3 krótkie), jak w projekcie, a nie 4 dodatkowe jak w planie.
- W `.voice` wpis to obiekt `{"max_hold_ms", "release"}` (klasa `HoldRelease`), nie krotka.
- Gdy długi release jest nieczytelny, jego miejsce zajmuje najdłuższy krótki (importer i `plan_voice`).
- `voicelib/library.py` (`missing_audio`) też wymienia pliki krótkich releasów (plan to pomijał).
- Silnik pomija krótki release, którego nie da się odczytać.

## Zrobione

1. **Import (zadanie 1)**: `voicelib` (model, structure, voicefile, importer, preview, archives/source,
   library, compass/render, README) z testami.
   Pełny `pytest tests/voicelib` po zmianie: 523 passed, 8 failed (798 s; wcześniej 200 s, biegł
   równolegle z innymi testami). Błąd w `test_compass_render` był w nowym teście i jest poprawiony
   (plik: 10 passed). 7 pozostałych to `test_real_sets.py::test_real_set_preview`, patrz niżej.
2. **Spec próbek (zadanie 2)**: `sound/samples.py` (`ShortRelease`, `short_releases`,
   `plan_voice(..., short_releases=True)`). `test_samples.py` + `test_sample_loader.py`: 27 passed.
3. **Silnik (zadanie 3)**: `sample.rs` (`ShortPart`, wybór wg czasu trzymania), `py.rs`,
   `API_VERSION` 11 i `REQUIRED_API_VERSION` 11. `cargo test`: same "ok".
   **Silnik nieprzebudowany**, test Pythona w `test_native_sampler.py`
   (`test_a_short_key_takes_the_short_release`) jeszcze nie uruchomiony.

## Zostało

1. **Do decyzji właściciela:** `test_real_set_preview` (7 setów) sprawdza szacowany RAM, który
   rośnie z krótkimi releasami. Potwierdzone dla Szczecinka: 2,79 -> 4,45 GiB (+59 %, 16 bit,
   przełącznik włączony). Dla pozostałych 6 nie odczytałem komunikatu (zapewne ta sama przyczyna).
   Uruchomić `python -m pytest tests/voicelib/test_real_sets.py -q`, sprawdzić liczby i przed
   zmianą oczekiwanych wartości powiedzieć właścicielowi o koszcie RAM (czy domyślnie włączone).
2. `python tools/build_engine.py`, potem `python -m pytest tests/sound -q`.
3. **Przełącznik (zadanie 4)**, najpierw testy (`tests/test_sound_service.py`,
   `tests/sound/test_sample_loader.py`):
   - `UiSettings` (`organizer/ui/theming/settings.py`): trwałe "Load short releases", domyślnie włączone;
   - `SamplerConfig.short_releases: bool = True` (`sound/protocol.py`);
   - `sample_loader._resolve`: przekazać do `plan_voice(..., short_releases=config.short_releases)`;
   - `SoundService.sync_sampler_config` i `sampler_preferences` (dziś `(library, percent)`,
     także `MainWindow` ok. linii 405);
   - checkbox `engine-short-releases` w `ui/panels/engine_panel.py`.
4. Opisy: `sound/README.md` (`API_VERSION` 10 -> 11, ok. linii 59, i opis releasów), `CLAUDE.md`.
5. `cargo test` i pełny `python -m pytest`, przegląd całej zmiany.
6. W raporcie: czego nie sprawdzono słuchem (brzmienie staccato, przejście do krótkiego releasu,
   dopasowanie fazy na prawdziwym secie). Przypomnieć o ponownym imporcie w trybie "zastąp"
   (i ponownym zaznaczeniu rozszerzenia kompasu).

## Ledger

`.superpowers/sdd/2026-12-24-stage-3-releases/progress.md` (ignorowany przez git).

## Jak wznowić

W tej sesji (lub nowej w tym worktree) napisać: "Wznów etap 3 z pliku
docs/superpowers/plans/2026-12-24-stage-3-releases-resume.md".
