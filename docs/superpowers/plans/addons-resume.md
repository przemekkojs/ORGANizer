# Pakiet dodatków — wznowienie

## Stan 2027-01-02 03:51
**Fala 1 skończona i scalona do `main`** (`22bf361`, bez push): punkty 1, 2, 3, 5, 7–10, 12–15. pytest 4026 zaliczonych, 8 pominiętych (bez `test_real_sets.py` i `test_sampler_real_sets.py`), `cargo test` zielone.

## Zostało
1. Fala 2 — H: dzielona klawiatura (punkt 16). Najpierw plan (writing-plans) na podstawie kodu w `main`.
2. Fala 3 — F: wizualizacja i wirtualne klawiatury (punkty 4, 6).
3. Fala 4 — G: instrumenty (punkt 11), **tylko po otrzymaniu od właściciela pliku .md z dyspozycjami**; potem przydział instrumentów do wydań.

Projekt: `docs/superpowers/specs/2027-01-02-addons-design.md`. Sesje: Sonnet, effort low, nie uruchamiają testów; sesja główna scala i testuje. Właściciel zgodził się na commity i scalanie.

## Porządki
- Gałęzie `claude/addons-*` i `addons-wave1` oraz ich worktree można usunąć.
- `.git/info/attributes` ma `docs/manual-todo.md merge=union` (lokalne, usunąć po pakiecie).

## Do pokazania właścicielowi (decyzje wykonawców)
- Blok couplerów w konsoli przy kilku klawiaturach zawija się w więcej wierszy (test układu dostał szersze okno).
- „I M”/„I B” grają skrajną nutę także przy wyłączonym I/I; między klawiaturami na wspólnym kanale coupler B/M nie jest wysyłany; wyłączona Floating Division znika tylko z konsoli.
- Ruszenie mastera przerywa auto-volume; przy dużej liczbie głosów akord może przekroczyć polifonię.
- Opcje klawiatur są wspólne dla klawiatur na jednym kanale; nowy wiersz karty może być za szeroki.
- Dwuklik na suwaku głębokości żaluzji ustawia 0 (brak tłumienia), nie 12 dB.
- Nic z fali 1 nie zostało sprawdzone na słuch ani na oko.

## Stan po fali 2 (2027-01-02)
Fala 2 (H dzielona klawiatura, K zablokowane profile) jest w `main` (bez push), profil w wersji 19, testy zielone. Zostały: fala 3 (F), fala 4 (G, instrumenty z `D:\Downloads\Disp`, przydział w projekcie).

## Stan po fali 3 (2027-01-02)
Fala 3 (F1 wirtualne klawiatury, F2 fasada) jest w `main` (`ba22da7`, bez push); pytest 4144 zaliczonych, 8 pominiętych. Wyglądu nikt nie oglądał. Została fala 4 (G: instrumenty).

## Stan po fali 4 (2027-01-02) — pakiet skończony
Fala 4 (instrumenty) jest w `main` (`8e7424d`, bez push); pytest 4157 zaliczonych, 8 pominiętych. Zostają: obejrzenie i odsłuch przez właściciela, przydział instrumentów do wydań, porządki (gałęzie, worktree, `.git/info/attributes`).
