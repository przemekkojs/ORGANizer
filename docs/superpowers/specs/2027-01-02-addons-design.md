# Pakiet dodatków — projekt

## Cel
16 dodatków, które mają podnieść jakość produktu: wierniejsze zachowanie instrumentu (żaluzje, klawiatury historyczne, Rückpositiv, przestrzeń), wygodę (auto-volume, wirtualne klawiatury) i wizytówkę (wizualizacja, instrumenty domyślne). Zrealizują je równoległe podsesje (Sonnet, low effort).

Poza zakresem: aktualizacja instrukcji (`docs/manual/`) i README, konfigurowalny układ na wiele ekranów, granie z klawiatury QWERTY.

## Podejścia do wykonania
- **Równoległe sesje w falach (wybrane):** sesje pogrupowane według wspólnych plików, każda we własnym worktree. Szybko, kosztem scalania konfliktów przez sesję główną.
- Sesja na punkt: 16 sesji, dużo konfliktów w tych samych plikach.
- Jedna sesja po drugiej: bez konfliktów, najwolniej.

## Wymagania

### 1. Żaluzje
- CC=127 = 0 dB. Tłumienie przy CC=0 ustawiane suwakiem 0…-48 dB, domyślnie -12 dB (dziś -24).
- Dolnoprzepustowy filtr (dziś 1500 Hz przy zamkniętej) skaluje się z głębokością: przy -24 dB jak dziś, przy -12 dB w połowie drogi w skali logarytmicznej, przy 0 dB otwarty (mój dobór).
- Kształt (dropdown), `gain_db = -depth * (1 - f(p))`, p = CC/127: "Quadratic" f = 1-(1-p)^2 (dzisiejszy, domyślny), "Linear" p, "Square root" √p, "Logarithmic" log10(1+9p), "S-curve" p²(3-2p) (dobór kształtów mój).
- Osobno dla każdej żaluzji (także General Swell, jeśli działa tą samą drogą), zapis w profilu.
- Karta żaluzji: ustawienia po lewej, po prawej ok. 1/3 szerokości wykres kształtu z kropką bieżącej pozycji, na żywo, w kolorach motywu.

### 2. Wykres w Engine
Tylko wygląd: gładsze (interpolowane) krzywe, półprzezroczyste wypełnienie, wyraźnie różne kolory dry i wet.

### 3. Auto-volume
Przycisk w Engine. Gra słyszalnie akord C-dur (2 nuty w pedale, 10 na manuale I) na wszystkich głosach (tutti) przez 5 s, z pogłosem, żaluzje otwarte; można przerwać. Mierzy szczyt przed limiterem i ustawia master = master × cel/szczyt (cel ok. -1,5 dBFS, maks. 0 dB). Zmienia tylko master; po pomiarze stan instrumentu wraca. Tylko wbudowany silnik, nic nie idzie do Hauptwerka. Bez sygnału master bez zmian.

### 4. Wizualizacja (zakładka Keyboards, na górze, zwijana)
Fasada organów: lewo-prawo i wysokość z ustawień klawiatury, odległość = wielkość i przygaszenie, Positiv w balustradzie z przodu na dole. Granie na żywo (sekcja świeci, piszczałki błyskają od basu po lewej do dyszkantu po prawej), lamele żaluzji ruszają się z pedałem, liczba świecących piszczałek wg włączonych głosów, klik przewija do karty klawiatury, przeciąganie zmienia położenie, Floating Division u góry w głębi, gdy włączona. Sekcje w tym samym miejscu nie mogą się całkiem zasłaniać.

### 5. Bass/Melody na jednej klawiaturze
"I M" / "I B" zawężają własne granie klawiatury (także pedału) do najwyższej / najniższej trzymanej nuty. Inne couplery bez zmian. Oba naraz = tylko skrajne nuty. Działa z Hauptwerkiem. To zwykłe couplery: w konsoli obok pozostałych B/M danej klawiatury, w Generalach, kombinacjach, Crescendo i MIDI. Przełącznik Couplers (C) ich nie dotyczy, podobnie jak własnego unisono klawiatury (mój dobór).

### 6. Wirtualne klawiatury
Pod fasadą, wszystkie jedna nad drugą, checkbox pokazywania. Klik = klawisz urządzenia (zakres, krótka oktawa, Bez Cis, inwerter, podział, couplery, Hauptwerk), bez przypisanego urządzenia. Podświetlenie na żywo (inny kolor dla nut z couplera), tryb "Przytrzymuj", glissando. Pokazany zakres klawiatury (bez ograniczenia: C–c4, pedał C–g1), nieme klawisze przygaszone, podział kreską.

### 7–10. Opcje klawiatur (manuał i pedał, domyślnie wyłączone)
- Krótka oktawa C/E: E→C, F→F, F#→D, G→G, G#→E, A, B, H, c bez zmian; klawisze C–D# wielkiej oktawy i niższe milczą; C wielkie = MIDI 36.
- Bez Cis: milczy 37. Wyklucza się z krótką oktawą.
- Zakres: listy min i max; skan dwóch klawiszy w dowolnej kolejności. Domyślnie bez ograniczenia. Klawisze poza zakresem ignorowane.
- Inwerter: nuta = min+max−nuta. Wymaga ustawionego zakresu i wyłączonych obu powyższych.
- Wszystko na własnym wejściu klawiatury, przed couplerami i podziałem.

### 11. Instrumenty domyślne
Zastępują Small/Medium/Large. Pełna konfiguracja: głosy, width, położenia, zakresy, żaluzje z przypisaniem, pogłos do wnętrza, głośność. Tryb syntezy. Kreator przy pierwszym uruchomieniu je proponuje. **Czeka na plik .md właściciela z dyspozycjami — nie startować bez niego.** Które instrumenty trafią do którego wydania: do ustalenia później.

### 12. Szerszy pogłos
M/S na samym sygnale pogłosu (wzmocnienie side powyżej ok. 300 Hz) oraz boczne wczesne odbicia 10–80 ms, różne L/R, w generowanych impulsach. Suwak "Width" w Engine: 0% mono, 100% jak dziś, maks. 200%, domyślnie 140% (także dla istniejących profili), w profilu.

### 13. Rückpositiv
"Positiv" w liście głębokości; pozostałe dwie listy disabled i pokazują Center, Bottom (zapisane wartości wracają po zmianie). +2 dB, góra +3 dB bez odejmowania za Bottom, 0 ms, pogłos 45%. Dla manuałów i pedału.

### 14. Wyłączanie Floating Division
Checkbox "Enable Floating Division" w Keyboards, domyślnie włączony, w profilu. Wyłączona: sekcja znika z konsoli (obu okien), jej stopy i sprzęgi milkną, ustawienia zostają. Accessoires bez zmian.

### 15. B/M w Floating Division
Jedna para przełączników B i M modyfikuje wszystkie włączone "Couple to…". Przy "All" skrajna nuta liczona osobno dla każdej klawiatury. Zachowują się jak inne przełączniki tej sekcji (Generale, kombinacje, Crescendo, MIDI).

### 16. Dzielona klawiatura
Przełącznik i klawisz podziału (lista lub skan pierwszego klawisza, w zakresie min–max; klawisz podziału należy do dyszkantu). Każdy głos na klawiaturze: A/B/D (wszystko/bas/dyszkant), cecha stała, nie rejestracyjna, domyślnie A. Na niedzielonej B/D wyszarzone, głos gra jak A, wybór zostaje zapisany. Couplery przenoszą całe klawiatury, A/B/D działa na klawiaturze głosu (po sprzęgach). Tylko wbudowany silnik.

## Zasady wspólne dla sesji
- Nowe funkcje we wszystkich wydaniach, w których jest potrzebny im silnik (mój dobór); nowe pliki opcjonalne do list w `tools/stage.py`.
- Jeden wspólny numer profilu: `ProfileStore.VERSION = 17`; nowe pola addytywne, zapisywane tylko gdy różne od domyślnych.
- Zmiana granicy Rust/Python: `API_VERSION` = 17 w każdej sesji, która ją zmienia.
- Sesje piszą testy do swoich zmian, ale ich **nie uruchamiają**. Po skończeniu zgłaszają się do sesji głównej.
- Każda sesja dopisuje do `docs/manual-todo.md` to, co trzeba opisać w instrukcji.

## Sesje
| Sesja | Punkty | Fala |
|---|---|---|
| A. Żaluzje | 1 | 1 |
| B. Engine | 2, 3 | 1 |
| C. Przestrzeń | 12, 13 | 1 |
| D. Couplery i Floating Division | 5, 14, 15 | 1 |
| E. Opcje klawiatur | 7–10 | 1 |
| H. Dzielona klawiatura | 16 | 2 (po E) |
| F. Wizualizacja i wirtualne klawiatury | 4, 6 | 3 (po C, D, E, H) |
| G. Instrumenty | 11 | 4 (po wszystkim, z plikiem .md) |

Po każdej fali sesja główna scala gałęzie, uruchamia testy i odsyła błędy do właściwych sesji, aż do zielonego. Kolejna fala startuje z tego stanu.

## Zostawione wykonawcom
Nazwy klas i komunikatów, układ szczegółów UI, dokładne liczby strojone na słuch.

## Uzupełnienie: zablokowane instrumenty i przydział dyspozycji
- Wbudowane instrumenty to zwykłe pliki JSON w aplikacji (bez szyfrowania — decyzja właściciela).
- Profil z nich utworzony jest zablokowany: nie zmienia się głosów i brzmienia, width, klawiatur, zakresów, podziału, położeń, żaluzji, pogłosu, Floating Division; nie ma edytowalnej kopii. Zmieniać można urządzenia i przypisania MIDI, Generale, kombinacje, Crescendo, rejestracje, master, strojenie i temperację.
- Pliki właściciela (`D:\Downloads\Disp`): Positiv → "Positiv organ" (dyszkant od cis1 — dobór roboczy); Chapel → "1+P | Chapel"; 2+P-Ger-Bar → "2+P | German Baroque"; 2+P-Sym → "2+P | Symphonic"; 3+P-Ger-Bar → "3+P | German Baroque" (dyspozycja z https://pipeorganmap.com/organ/naumburg-st-wenzel, nazwy spójne z 2+P; Rückpositiv = Positiv); 3+P-Sym → "3+P | Symphonic" (z Floating Division).
- Kolejność: fala 2 (H dzielona klawiatura, K blokada), fala 3 (F), fala 4 (G instrumenty).
