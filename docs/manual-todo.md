# Do opisania w instrukcji (na koniec prac)

Lista rzeczy do ujęcia w `docs/manual/`, gdy właściciel poprosi o aktualizację dokumentacji.

- Wirtualne klawiatury (góra zakładki Keyboards, „Show virtual keyboards”): klik gra jak klawisz urządzenia (także bez przypisanego urządzenia), przeciąganie to glissando, „Hold” włącza i wyłącza klawisze klikiem; osobne kolory dla własnych klawiszy i z couplera; nieme przygaszone, podział kreską; Panic, zmiana profilu lub układu i ukrycie puszczają klawisze.
- Dzielona klawiatura (bas/dyszkant, A/B/D przy głosach) działa tylko we wbudowanym silniku, nie z Hauptwerkiem. Keyboards: „Split keyboard”, „Discant starts at” (lista lub skan pierwszego klawisza, w zakresie klawiatury; domyślnie cis1). Registers: A/B/D przy głosie (na niedzielonej klawiaturze wyszarzone, pokazuje A, wybór zostaje). Liczy się nuta po couplerach; szumy i stałe głosy bez zmian.
- Engine: przycisk „Auto volume” (5 s głośnego akordu na wszystkich głosach, ustawia głośność główną; można przerwać; tylko wbudowany silnik, puszcza trzymane klawisze) oraz wykres widma: Dry i Reverb z legendą.
- Opcje klawiatur (karta w zakładce Keyboards): zakres (listy i skan dwóch klawiszy), krótka oktawa C/E, Bez Cis, inwerter (wymaga zakresu, wyklucza dwie poprzednie). Działają na klawisze klawiatury przed couplerami, także z Hauptwerkiem.
- Pozycja "Positiv" (Rückpositiv) na liście Depth: pozostałe dwie listy nieaktywne (Center, Bottom), dla manuałów i pedału.
- Suwak "Width" pogłosu w zakładce Engine (0% mono, 100% bez zmian, maks. 200%, domyślnie 140%).

- Couplery „I B” / „I M” (ta sama klawiatura, także pedał): klawiatura gra sama tylko najniższą / najwyższą trzymaną nutę, oba naraz obie skrajne; inne couplery bez zmian; przełącznik C ich nie wyłącza.
- Floating Division: przełączniki „B” i „M” ograniczają wszystkie włączone „Couple to…” do najniższej / najwyższej trzymanej nuty, liczonej osobno dla każdej klawiatury.
- Keyboards: „Enable Floating Division” (domyślnie włączone, w profilu); wyłączona sekcja znika z konsoli, jej stopy milkną, ustawienia zostają; Accessoires bez zmian.
- Żaluzje: suwak głębokości 0…-48 dB (domyślnie -12 dB, wcześniej -24 dB), lista kształtów (Quadratic, Linear, Square root, Logarithmic, S-curve) i wykres z bieżącą pozycją na karcie Swell.
- Zablokowane instrumenty: etykieta „Locked instrument” na zakładce Instrument; nie można zmieniać klawiatur, głosów i brzmienia, żaluzji, pogłosu ani Floating Division (kontrolki nieaktywne); urządzenia, MIDI, Generale, kombinacje, Crescendo, rejestracje, master i strojenie działają; import konfiguracji w takim profilu jest odrzucany.
- Keyboards: rysunek fasady na górze (przycisk „Hide facade” / „Show facade”): sekcja każdej klawiatury wg położenia (dalsze mniejsze i przygaszone, Positiv w balustradzie, Floating Division u góry), świeci i błyska przy graniu, lamele żaluzji ruszają się z pedałem; klik przewija do karty, przeciągnięcie zmienia położenie (nie w zablokowanym instrumencie).
- Instrumenty wbudowane (zamiast Small/Medium/Large), wszystkie zablokowane, dźwięk z syntezy: Positiv organ (6 głosów, podział od cis1, krótka oktawa), 1+P | Chapel (7), 2+P | German Baroque (26), 2+P | Symphonic (59), 3+P | German Baroque (53), 3+P | Symphonic (90, z Floating Division). Wydania z mniejszym limitem głosów pokazują większe jako niedostępne.

- Instrument tab (2027-01-02): new layout with a read-only summary of the loaded instrument (screenshot needed); the creation date shows only for profiles created from now on. About tab: quick start and manual link. Concert mode returns to the earlier window state, full screen included.

- Mixtures (2027-01-02): ranks from the stop name (Cornett and Sesquialtera with a tierce), rank editor in Parameters (screenshot needed), automatic breaks; the "Mixture choruses" setting is gone.
