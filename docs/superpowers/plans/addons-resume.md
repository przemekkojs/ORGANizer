# Pakiet dodatków — wznowienie

Stan na 2027-01-02 02:40 (komputer wyłącza się ok. 04:30).

## Dokumenty
- Projekt: `docs/superpowers/specs/2027-01-02-addons-design.md` (zaakceptowany; właściciel zgodził się na commit i scalanie gałęzi podsesji).
- Plan fali 1: `docs/superpowers/plans/2027-01-02-addons-wave1.md`.

## Zrobione
- Gałąź zbiorcza **`addons-wave1`** (od `main`): scalone B, C, D, E; silnik przebudowany (`python tools/build_engine.py`, API 17). `main` ma tylko projekt i plan.
- `.git/info/attributes` ma `docs/manual-todo.md merge=union` (lokalne, można usunąć po pakiecie).

## Do zrobienia
1. Sesja A (żaluzje, `local_94ee476a-32cc-44d7-afe3-b41475001399`, gałąź `claude/addons-a-swell-a60ae4`) jeszcze pracowała. Po jej końcu: `git merge --no-ff` do `addons-wave1`. Spodziewane konflikty: `profile_store.py` i `CLAUDE.md` (połączyć opisy wersji 17), `sound_service.py`, asercje wersji w testach. Jeśli skończyła tylko część, dokończyć według części A planu.
2. Testy: przeczytać pamięć (`tests-with-progress-window`, `skip-real-set-tests`), uruchomić pytest i `cargo test --manifest-path native/organ_engine/Cargo.toml`.
3. Błędy odesłać do sesji (SendMessage): B `local_51e74ff4-6bab-4611-9e0d-ed9a39daf637`, C `local_35662918-c6e2-4961-b13c-d75630e5eb57`, D `local_40ff7387-f476-42ee-8641-12897f1426a0`, E `local_914e5deb-2b98-42c6-98dd-2e9528f229d8`. Poprawiają na swoich gałęziach (najpierw scalają `addons-wave1` do siebie), bez testów; potem scalić i testować ponownie, aż do zielonego.
4. Po zielonym: scalić `addons-wave1` do `main` (przyjęte przez właściciela scalanie; bez push).
5. Plan i start fali 2 (H: dzielona klawiatura), fali 3 (F: wizualizacja i wirtualne klawiatury), fali 4 (G: instrumenty — **tylko po otrzymaniu pliku .md z dyspozycjami**). Sesje: Sonnet, effort low, bez testów.

## Do pokazania właścicielowi (decyzje wykonawców)
- D: „I M”/„I B” grają skrajną nutę także przy wyłączonym I/I; między klawiaturami na wspólnym kanale coupler B/M nie jest wysyłany; wyłączona Floating Division znika tylko z konsoli.
- B: ruszenie mastera przerywa auto-volume; na starcie `ReleaseAll`; przy dużej liczbie głosów akord może przekroczyć polifonię.
- E: opcje klawiatur są wspólne dla klawiatur na jednym kanale; nowy wiersz karty może być za szeroki.
- C: filtr 300 Hz pierwszego rzędu.

## Stan 03:17
- A scalona (`7b226d9`). `cargo test` zielone. pytest (bez dwóch plików z prawdziwymi zestawami): 4009 zaliczonych, 17 błędów; log `build/test-wave1-run1.log`.
- Błędy odesłane do sesji A, C, D, E (termin 03:40). Dalej: scalić ich gałęzie do `addons-wave1`, przebudować silnik, uruchomić testy, które padły (pełny przebieg trwa 35 min).
