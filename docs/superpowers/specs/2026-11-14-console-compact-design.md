# Console: rozmiar przycisków, nagłówek manuału, układ kombinacji

Data: 2026-11-14. Status: do zatwierdzenia.

## Intencja
Konsola ma zajmować mniej miejsca i dawać więcej ustawień. Użytkownik chce
wybrać rozmiar przycisków rejestrów, mieć suwak żaluzji w nagłówku manuału
i zwarty panel kombinacji.

## Cele
1. Settings > Preferences: lista "Register button size" obok motywu.
   - Compact 45x45, Medium 90x60 (jak dziś), Large 90x90.
   - W każdym rozmiarze nazwy "Lieblich gedackt 16'" i "Trompette harmonique 8'"
     oraz lampki General/Crescendo mieszczą się w kafelku.
2. Nagłówek grupy manuału: `[<] Man1 SLIDER [>]`. Suwak żaluzji tylko gdy
   przypisana. Przyciski kolejności dostają strzałki (`<`, `>` lub ikony).
3. Panel kombinacji: `[kwadraty 0-9 / T0-T9] [numer] [siatka +/-, +-10..,
   obcinanie ___0..0xxx]`. Cancel/Reset/Trigger zostają pod spodem, o szerokości
   paska z numerem. Kwadraty wypełniają równomiernie lewą część.

## Poza zakresem
- Zmiana protokołu MIDI, modelu organów, zapisów profili.
- Własne rozmiary inne niż trzy presety.

## Ograniczenia
- Brak zakodowanych kolorów (motywy), dialogi tylko przez `ui/dialogs/messages.py`.
- Logika układu Qt-free w `ui/console_layout.py` (testowalna bez Qt).
- Konsola przebudowuje się przy zmianie struktury/fingerprintu; zmiana rozmiaru
  ma tę samą ścieżkę.

## Podejścia (czcionka)
- A. Jedna czcionka na rozmiar, liczona raz z dwóch nazw wzorcowych
  (`QFontMetrics`, zawijanie, miejsce na lampki). Równa konsola, tani koszt.
  Wada: krótkie nazwy też małe. **Wybrane przez użytkownika.**
- B. Czcionka per kafelek: nierówny wygląd, koszt przy 160 głosach. Odrzucone.
- C. A + skróty nazw w Compact: skróty bywają brzydkie. Odrzucone.

## Decyzje
Użytkownika: podejście A; kwadraty cyfr po lewej od numeru.
Moje (do sprawdzenia):
- Rozmiar zapisany w `UiSettings` obok motywu; zmiana od razu przebudowuje Console.
- W Compact lampki General/Crescendo jako małe kropki w rogach kafelka, żeby
  `indicator_min_width` nie poszerzał kafelka (45 px nie ma miejsca na pasek).
- Cyfry: rząd 0-9 i rząd T0-T9 (po 10 kwadratów); cały lewy panel ma wysokość
  połowy prawego bloku (numer + siatka), kwadraty rozciągnięte równomiernie na
  szerokość lewej części. Zatwierdzone przez użytkownika 2026-11-14.
- Wartości progów czcionki wyliczane z metryk, nie na sztywno.

## Przypisanie żaluzji do manuału (decyzja użytkownika 2026-11-14)
Model nie wiązał żaluzji (`ControllerObject`) z manuałem. Dodajemy opcjonalne
`OrganKeyboard.swell_id: str | None` (zapisywane w profilu jako `"swell_id"`,
brak = bez żaluzji), wybierane na karcie manuału w zakładce Keyboards.
Przypisana żaluzja przenosi się z dolnego paska Console do nagłówka manuału
(`[<] Man1 SLIDER [>]`); nieprzypisane zostają na dole, Crescendo i General
Swell też. Usunięcie żaluzji zeruje przypisanie. Mój wybór: jedna żaluzja
na manuał, a przypisanie jest wyłączne (przypisanie tej samej żaluzji do
drugiego manuału zabiera ją pierwszemu).

## Rozmiary (moje decyzje do sprawdzenia)
Medium zachowuje dzisiejsze skalowanie (3:2, 90 do 150 px). Compact (45x45)
i Large (90x90) mają stały rozmiar kafelka, bez rozciągania.

## Zostawione wykonawcy
- Dokładne punkty czcionki, układ kropek, szerokości kolumn.
- Strzałki: ikony z `IconProvider` albo znaki `<` `>` (wybrać zgodnie z motywem).
- Aktualizacja `tests/` (layout Qt-free: rozmiary, dopasowanie czcionki,
  kolejność) oraz `CLAUDE.md`/`README.md`.
- `MIN_TOGGLE_W/H`, `toggle_height`, `fit()` i `CANCELER_TILES` zależą dziś od
  stałych 90x60; trzeba je uzależnić od wybranego presetu.
