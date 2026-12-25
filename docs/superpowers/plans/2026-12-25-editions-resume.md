# Editions - stan prac

Plan: `2026-12-25-editions.md`, projekt: `../specs/2026-12-24-editions-design.md`.
Gałąź `claude/cool-engelbart-559102` (worktree `cool-engelbart-559102`), nic nie jest
zmergowane ani wypchnięte. Wykonanie: skill `superpowers:executing-plans`, na końcu jeden
niezależny przegląd całej gałęzi.

Wznowienie: przeczytać ten plik i plan, wziąć pierwsze niezrobione zadanie.

## Zadania

- [x] 1. Definicje edycji (`edition/`, `packaging/editions.toml`, `tools/editions.py`)
- [x] 2. Limity głosów i polifonii w aplikacji
- [x] 3. Cargo features i limity w silniku
- [ ] 4. Rozplątanie silnika dźwięku
- [ ] 5. Dane i tryby silnika
- [ ] 6. Parametry głosów, Fit, głosy syntetyzowane
- [ ] 7. Sampler, biblioteka, sam kontroler
- [ ] 8. Budowanie z kopii roboczej
- [ ] 9. Import i self-test każdej edycji
- [ ] 10. Skrypt wydania i dokumentacja
- [ ] Przegląd gałęzi i poprawki

## Decyzje odbiegające od planu

- Zadanie 10: `release.ps1` wymaga gałęzi `main`, więc próbne budowanie z worktree nie
  zadziała; gałąź będzie wymagana tylko przy publikowaniu.
- Zadanie 2: głosy ponad limit nie są też wysyłane do silnika dźwięku (silnik odmówiłby ich), a Set
  kombinacji/divisionalu zachowuje ich wcześniej zapisany stan.
- Zadanie 3: próbka współdzielona przez kilka głosów liczy się dla jednego z nich; po jego
  usunięciu loader przepisuje ją na inny (`Engine.set_source_voices`), inaczej silnik mógłby
  fałszywie odmówić. Silnik trzeba po zmianach zbudować: `python tools/build_engine.py`.
