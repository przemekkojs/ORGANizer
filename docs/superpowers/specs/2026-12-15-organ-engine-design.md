# Silnik organowy: sampler i syntezator — projekt

Data: 2026-12-15. Status: po recenzji (Opus), czeka na akceptację.

## 1. Po co

ORGANizer ma sam wydawać dźwięk, bez Hauptwerka i GrandOrgue. Dwa sposoby, nigdy naraz:
prosty, ale porządny sampler (z zestawów Hauptwerka, ze wspólną biblioteką głosów) oraz
znacznie lepszy niż obecny syntezator piszczałek. Priorytet: dokładność, nie tempo prac.

**Cele:** działający sampler i syntezator na jednym silniku; import zestawu jednym poleceniem
z utworzeniem profilu; biblioteka pozwalająca składać instrumenty z głosów z różnych źródeł.

**Nie-cele (teraz):** jakość Hauptwerk/Organteq; częściowe ładowanie i streaming z dysku;
wiele release'ów; pogłos; model wiatru; przenoszenie kopulacji i grafiki konsoli;
priorytety przy kradzieży głosów; obsługa zestawów szyfrowanych (i żadnego obchodzenia
zabezpieczeń).

**Anty-cele:** trzaski i dropouty przy zwykłej grze; zepsucie obecnego sterowania MIDI
i potwierdzeń; aplikacja, która bez modułu audio w ogóle się nie uruchamia; nagrania
z zestawów w repozytorium (licencje).

## 2. Podejścia do jądra audio

| Podejście | Plusy | Minusy |
|---|---|---|
| **Rust (PyO3 + maturin) — wybrane** | wielowątkowość, bezpieczeństwo pamięci, znika numba | toolchain Rust + MSVC na maszynie deweloperskiej |
| C++ (pybind11 + CMake) | ta sama wydajność, MSVC częściowo obecny | błędy pamięci trudne do wykrycia, kod piszą subagenci |
| Numba jak dziś | zero nowych narzędzi | jeden wątek, JIT przy starcie, kłopot z pakowaniem |

Aplikacja zostaje w Pythonie/Qt. Silnik zostaje osobnym procesem z dzisiejszym protokołem
komunikatów (`sound/protocol.py`); Python decyduje, co gra, Rust liczy próbki i czyta pliki.
`rustc`/`cargo` nie są dziś zainstalowane.

**Strumień audio zostaje w Pythonie (`sounddevice`)**, więc WASAPI exclusive i fallback do
shared działają jak dziś; callback woła jądro Rust, które zwalnia GIL i samo rozdziela pracę
na wątki. Plan 1 mierzy, czy przy buforach 128–512 nie ma dropoutów; jeśli są, strumień
przechodzi do Rusta.

Synteza: **hybryda addytywno-wavetable** (kilka tablic na piszczałkę z osobnymi obwiedniami,
szum, chiff, modulacje). Odrzucone: pojedyncza statyczna tablica (brzmi elektronicznie),
czysta addytywna na żywo (koszt 32× bez proporcjonalnej korzyści), modelowanie fizyczne
(za trudne na start).

## 3. Wspólny silnik

- Stereo na całej ścieżce. Wielowątkowe miksowanie. Urządzenie, sterownik (shared /
  WASAPI exclusive z dzisiejszym fallbackiem), bufor, sample rate, polifonia: ustawienia
  globalne, wspólne dla obu trybów (`sound-engine.json`).
- **Tryb symulacji** (`Syntezator` / `Sampler` / `Wyłączona`), **strój A** i **temperacja**
  są zapisywane w profilu. Zastępują dzisiejsze `SoundSettings.enabled`; profil bez tych
  pól = Syntezator, 440 Hz, równomierna (a gdy globalne `enabled` było wyłączone: Wyłączona).
  Zmiana trybu zwalnia wszystkie dźwięki i pamięć poprzedniego.
- Zmiana urządzenia, sterownika lub bufora (także fallback) **otwiera strumień od nowa
  w tym samym procesie**; próbki nie są przeładowywane.
- Jednorazowa migracja globalnego `enabled` zapisuje tryb do istniejących profili; wersja
  formatu profilu rośnie. Przy wczytaniu innego profilu stare próbki są najpierw zwalniane.
- **Praca bez Hauptwerka:** przy włączonym silniku brak portów loopMIDI nie blokuje
  rejestrów, Generałów ani crescendo (dziś Generały są wtedy „Unavailable”, a zmiany
  wymagające hosta odrzucane). Gdy port hosta działa, zachowanie MIDI się nie zmienia
  (Hauptwerk nadal dostaje zdarzenia; podwójnego brzmienia unika się trybem „Wyłączona”).
- Master volume (globalny), miękki limiter na wyjściu i lampka zadziałania limitera.
- Polifonia: po przekroczeniu ucinamy najstarsze (najpierw wybrzmiewające), z krótkim
  wygaszeniem. Jedna „jednostka polifonii” = jedna grająca piszczałka (warstwa). Domyślny limit polifonii rośnie (dziś 256) po pomiarze w planie 1.
- Ta sama piszczałka może grać w kilku egzemplarzach naraz (ponowne naciśnięcie w trakcie
  wybrzmienia); dziś mikser ma jeden slot na (klawiatura, głos, nuta).
- **Żaluzje:** klawiatura z przypisanym swellem (`OrganKeyboard.swell_id`) jest ściszana
  i filtrowana dolnoprzepustowo według jego efektywnej wartości (odwrócenie i nieaktywność
  tak, jak dziś wpływają na wysyłaną wartość; General Swell działa przez przypisane swelle).
  Domyślnie 127 = otwarta (bez zmian), 0 ≈ −24 dB i przyciemnienie. Zmiany wygładzane.
  Uwaga: dzisiejsza wartość początkowa kontrolera to 0 — plan musi zdecydować, jak uniknąć
  wyciszenia klawiatury przed pierwszym ruchem pedału (propozycja: dopóki nie przyszła
  żadna wartość, żaluzja jest otwarta).
- **Tremolo:** efektywny stan `Tremolo.is_enabled` danej klawiatury włącza wyliczaną
  modulację wysokości i amplitudy (i lekko barwy) wszystkich jej głosów. Jeden zestaw
  parametrów domyślnych; bez próbek tremulanta.
- Crescendo nie zmienia głośności, tylko rejestry (jak dziś).
- Kopulacje działają jak dziś (silnik dostaje nuty po kopulacjach). Velocity ignorowane.

## 4. Biblioteka głosów

- Folder wybierany w Preferencjach (domyślnie `~/.organizer/library`). Podfolder na
  instrument/import: pliki `.voice` + `audio/`.
- `.voice` (JSON, wersjonowany): nazwa, stopaż, typ, czy Anches (do potwierdzenia przez
  użytkownika na liście), źródło (instrument, budowniczy, dostawca), perspektywa, skala,
  strój i temperacja źródła, a dla każdego klawisza lista warstw (mikstura = kilka
  piszczałek): plik ataku/pętli, punkty pętli, plik lub fragment release'u, wzmocnienie,
  wysokość nominalna i zmierzona, znacznik „dorobiona”.
- Pliki audio kopiowane bez obróbki, tylko potrzebne (atak z pętlą, jeden release, jedna
  perspektywa). Pliki wspólne dla kilku głosów kopiowane i ładowane do RAM raz.
- Pliki dorobione (uzupełnienie skali) leżą obok oryginałów i dają się usunąć lub
  wygenerować ponownie.
- Ponowny import tego samego zestawu: „zastąp” albo „dodaj jako nową wersję”.
- Profil wskazuje głos przez identyfikator i ścieżkę względną w bibliotece. Brak pliku:
  głos milczy i jest oznaczony, profil się ładuje. Eksport profilu nie zawiera audio.
- Te same próbki mogą być użyte przez wiele głosów i profili.
- Usuwanie z biblioteki ostrzega o profilach, które z głosu korzystają.

## 5. Import

Wejścia przy panelu głównym: **Create from samples** (import + nowy profil) i
**Import library** (tylko biblioteka).

- Źródła: najpierw folder w układzie Hauptwerka (`OrganDefinitions/` +
  `OrganInstallationPackages/`: zainstalowany albo samodzielnie rozpakowany, plan 3), potem
  archiwa `.zip` (osobny plan 9, sam Python). **`.rar` i `.7z` nie są rozpakowywane przez
  aplikację** (decyzja użytkownika: ograniczenia licencji unRAR; `tar.exe` z Windows nie
  radzi sobie z tymi archiwami). Żadne zewnętrzne programy nie są dołączane.
- Instrument może składać się z wielu paczek, a **perspektywy to osobne paczki** (Caen:
  przód 1318–1320+1691, tył 1692–1695; St. Maximin: przód 839/840, tył 841/842, wspólna
  838). Brakujące paczki są sprawdzane tylko dla wybranej perspektywy.
- Perspektywy rozpoznaje się po nazwach ranków („Front:/Rear:”, „(close)/(front)/(rear)”).
  Jeden import = jedna perspektywa; drugi import może dodać inną jako osobne głosy.
  Ranki dzielone „(L component)/(R component)” (Caen) trafiają do jednego głosu. Ranki
  „tremmed” Erfurtu (nagrany tremulant) są celowo pomijane.
- Nazwy bywają uszkodzone (znak U+FFFD zamiast umlautów); heurystyki muszą to znosić. Archiwa to dane niezaufane:
  rozpakowanie do świeżego katalogu tymczasowego, ochrona przed wyjściem poza katalog.
- Przed importem **lista**: głosy (zaznaczone domyślnie, poza hałasami), typ/stopaż do
  poprawienia, perspektywa mikrofonowa (domyślnie przednia), uzupełnianie skali per głos,
  miejsce na dysku i w RAM.
- Hałasy (dmuchawa, traktura, ambient) pomijane: importowane są tylko piszczałki
  osiągalne z głosów; nazwy wyglądające na hałas/efekt są domyślnie odznaczone.
- Pliki nieczytelne/szyfrowane/brakujące: pomijane i w raporcie; częściowy głos
  importowany z ostrzeżeniem. Przerwanie importu nie zostawia śmieci. Przed startem
  sprawdzane jest miejsce na dysku.
- „Create from samples” tworzy klawiatury bez przypisanych urządzeń MIDI (dziś urządzenia
  wymagają `KeyboardManager`, `ChannelPlanner` i walidacja kanałów — to trzeba poluzować;
  po imporcie aplikacja prosi o przypisanie urządzeń, bez nich instrument milczy), głosy
  (typ i stopaż zgadywane z nazw: polskich, niemieckich, francuskich, angielskich;
  `anches` z dywizji „Anches”, gdy istnieją) i żaluzje z definicji (dywizja ≠ klawiatura:
  Caen ma 8 dywizji na 4 klawiaturach). Tremola istnieją dla każdej klawiatury jak dziś;
  parametry tremulanta z definicji mogą ustawić domyślną szybkość i głębokość. Kopulacji nie przenosi (domyślne unisono działa jak dziś). Limity: 6
  klawiatur, 256 głosów — nadmiar jest zgłaszany.
- Biblioteki zewnętrzne i importer nie zależą od Qt.

## 6. Sampler

- Atak → pętla → po puszczeniu release z płynnym przejściem (bez słyszalnego trzasku ani
  dołka; jeśli test pokaże dołek, plan dodaje wyrównanie fazy). Jeden release, najdłuższy.
  Ponowne naciśnięcie w trakcie wybrzmienia nakłada nowy dźwięk.
- Odtwarzanie ze zmiennym stosunkiem (interpolacja): załatwia sample rate, strój
  i temperację.
- Pamięć: 16 bit domyślnie, 24 bit opcjonalnie (ustawienie globalne).
- **Limit RAM** (Preferencje, % całej pamięci systemu, liczone łącznie z innymi
  programami): przed ładowaniem szacunek i odmowa, jeśli się nie zmieści; w trakcie
  kontrola i po przekroczeniu przerwanie oraz zwolnienie. Bez częściowego ładowania.
- Pamięć próbek jest blokowana w RAM (bez stronicowania przez Windows), o ile system na to
  pozwala; brak uprawnień to ostrzeżenie, nie błąd. Limit RAM sprawdzany jest tylko przy
  ładowaniu; później nic nie jest samo zwalniane.
- **Wybór próbek z definicji:** pierwszy (domyślny) atak, najdłuższa pętla, release dla
  najdłuższego przytrzymania klawisza (nie najdłuższy plik). Do `.voice` trafia łączne
  wzmocnienie (rank × piszczałka × warstwa × próbka) oraz parametry crossfade.
- Ładowanie całego instrumentu w tle z paskiem postępu i przyciskiem przerwania;
  wątek audio nigdy nie czyta dysku.
- Menu głosu (prawy przycisk) w trybie samplera: wybór głosu z biblioteki, głośność,
  dostrojenie w centach. Głos bez próbek milczy i jest oznaczony w Rejestrach.
- Wysokość dźwięku wynika z próbek; stopaż w profilu jest wtedy tylko etykietą.
  Klawisze poza skalą głosu milczą.

## 7. Uzupełnianie skali

Do c4 (nuta 96) w manuałach, do f1 (nuta 65) w pedale. Brakujące piszczałki z piszczałek
o oktawę niższych: transpozycja o oktawę z korektą obwiedni widmowej (formantów) i bez
skracania ataku/release'u. Raz, przy imporcie, do osobnych plików. Na liście importu można
wyłączyć per głos; głosy celowo połówkowe (bas/dyszkant) domyślnie wyłączone.
Pełny automat, bez ręcznego wskazywania piszczałek.

## 8. Strojenie i temperacje

- Temperacje: równomierna, oryginalna (tylko sampler), Werckmeister III, Kirnberger III,
  Vallotti, mezotoniczna 1/4. Strój A regulowany (domyślnie 440,0 Hz).
- Zasada: korygujemy tylko to, co wynika ze stroju odniesienia i temperacji (instrument
  432 Hz i 440 Hz brzmią razem), **indywidualne odchyłki piszczałek zostają** (Voix
  céleste i Unda maris muszą nadal dudnić).
- „Oryginalna” = próbki bez korekty, przesuwane tylko o różnicę A.
- Wysokość i temperacja źródła, w tej kolejności: plik temperacji dołączony do zestawu
  (`Temperaments/`, St. Maximin ma oryginalny mezoton); wysokości per próbka z definicji
  (ma je tylko Erfurt, A=435); w pozostałych przypadkach oszacowanie z pomiaru: A oraz 12
  odchyłek klas wysokości, liczone po wszystkich rankach. **Nigdy nie zakładamy, że źródło
  jest równomierne.** Część release'ów nie ma `smpl`. Uwaga: nuta w `smpl` to wysokość brzmiąca (np. rank 2 2/3' ma inny numer niż klawisz).

## 9. Syntezator

- Modele: pryncypał, smyczek, flet, mikstura, język. Parametry głosu w menu „Parametry”
  (prawy przycisk): **agresja** (atak, chiff, ostrość), **jasność** (udział wysokich
  harmonicznych), **szerokość** (rozrzut stereo, lekkie rozstrojenia, falowanie),
  głośność; „Zaawansowane”: szum, czasy ataku i wybrzmienia, przebieg barwy bas–dyszkant,
  liczba chórów mikstury; „Przywróć domyślne”.
- Piszczałki to osobne byty wyliczane z parametrów dla a1 = 440 Hz przez skalowanie,
  z deterministycznym rozrzutem (ten sam klawisz zawsze brzmi tak samo).
- Do 32 harmonicznych, bez aliasingu (ograniczenie przy Nyquiście). Mikstury: kilka
  piszczałek na klawisz z załamaniami, skład zależny od stopażu.
- Zmiany parametrów słychać od razu, także na trzymanych dźwiękach. Zapis w profilu.
- Etap końcowy: narzędzie renderujące próbki WAV każdego modelu, odsłuch i strojenie
  z użytkownikiem.

## 10. UI (zmiany)

- Engine: przełącznik trybu, strój A, temperacja, pamięć próbek, lampka limitera.
- Preferencje: limit RAM %, folder biblioteki.
- Rejestry: prawy przycisk → opcje zależne od trybu (tylko syntezatorowe albo tylko
  samplerowe).
- Panel główny: „Create from samples”, „Import library”.
- Wszystkie okna przez `BaseDialog`, motywy bez zahardkodowanych kolorów.

## 11. Ograniczenia i jakość

- Python 3.11+, Windows 10 jako platforma docelowa; `midi/` i `sound/` bez Qt;
  `sound/` nie importuje `organizer`.
- Testy silnika pomijają się czysto bez modułu Rust; usunięcie numby obejmuje
  `tests/sound`, `configure_numba_cache` i `test_sound_entry`.
- Testy bez sprzętu audio i bez cudzych nagrań: zestaw testowy generowany kodem
  (miniaturowa definicja Hauptwerka + syntetyczne WAV-y). Testy na prawdziwych zestawach
  są opcjonalne (pomijane, gdy brak folderu).
- Wydajność: cel do potwierdzenia pomiarem w planie silnika — 2000 piszczałek stereo
  z interpolacją przy buforze 512/48 kHz na 8 rdzeniach bez dropoutów; callback audio bez
  alokacji i blokad.
- Bez zbudowanego modułu Rust aplikacja się uruchamia, a silnik zgłasza błąd.

## 12. Podział na plany

| # | Plan | Zależy od |
|---|---|---|
| 1 | Jądro w Ruście: stereo, wątki, parytet brzmienia, limiter, polifonia, wiele egzemplarzy piszczałki, reopen strumienia w procesie, praca bez portu hosta; usunięcie numby | — |
| 2 | Ekspresja: żaluzje, tremolo, strój i temperacje w silniku i UI | 1 |
| 3 | Biblioteka, `.voice`, parser zainstalowanych zestawów, pliki temperacji, pomiar wysokości (bez Qt) | — |
| 4 | Sampler: odtwarzanie, ładowanie, blokada pamięci, limit RAM, menu głosu | 1, 2, 3 |
| 5 | UI importu i tworzenie profilu | 3, 4 |
| 6 | Uzupełnianie skali (po rdzeniu) | 3, 4 |
| 7 | Syntezator i jego edytor | 1, 2 |
| 7b | Strojenie brzmienia syntezatora na ucho (renderer WAV + sesje z użytkownikiem) | 7 |
| 8 | Dystrybucja i instalator (poza rdzeniem) | 4, 5 |
| 9 | Import z archiwów `.zip` (poza rdzeniem) | 3, 5 |

Modele i przydział zadań opisują plany.

## 13. Fakty o zestawach użytkownika (sprawdzone 2026-12-15)

Folder: `D:\Program Files\Hauptwerk\Samplesets\HauptwerkSampleSetsAndComponents`
(tylko do odczytu).

- Archiwa `.CompPkg.Hauptwerk.rar` (St. Maximin wieloczęściowy `.r00–.r02`); paczki
  zainstalowane w `OrganInstallationPackages/<numer 6 cyfr>`; definicje w
  `OrganDefinitions/*.Organ_Hauptwerk_xml`.
- Definicje to XML `<Hauptwerk FileFormat="Organ">`, `ObjectList ObjectType=…`, wersje
  formatu 4.20, 6 i 9. **Wszystkie 11 jest w formie „compacted”** (pola nazwane literami).
  Potrzebna tabela litera→pole per typ, potwierdzona testami na każdym pliku. Ustalone:
  Stop a=id b=nazwa c=dywizja d=przełącznik; StopRank a=stop d=rank h=pierwsza nuta
  i=liczba klawiszy j=przesunięcie; Pipe b=rank c=przełącznik d=nuta f=harmoniczna
  (8=8′); Sample b=paczka c=ścieżka g=wysokość w Hz.
- Łańcuch: `Stop` → `StopRank` → `Rank` → `Pipe_SoundEngine01` → `_Layer` →
  `_AttackSample`/`_ReleaseSample` → `Sample`.
- **Erfurt nie ma `StopRank`:** trzeba przejść sieć przełączników (19 620 `Switch`,
  17 609 `SwitchLinkage`) wstecz od przełącznika piszczałki do przełącznika rejestru,
  pomijając bramki tremulanta, crescendo i hałasów. 288 ranków = 68×3 perspektywy + 28×3
  „tremmed”.
- Próbki: RIFF WAV, nieszyfrowane, głównie 48 kHz 24 bit stereo, część float i mono;
  pętle w `smpl` (do 9); chunki w różnej kolejności; 2–4 ataki/release'y na piszczałkę.
  **Wyjątek: St Anne's** ma 4501 próbek `.hbw` (nagłówek `HPW3`, format zamknięty) —
  nieobsługiwany. Format 6 poza tym reprezentują tylko organy testowe.
- RAM dla jednej (przedniej) perspektywy, 16 bit / 24 bit upakowane: Szczecinek 3,0/4,5 GB;
  Kraków 5,4/8,1; Lipiny 2,9/4,4; Erfurt 5,6/8,4; St. Maximin 5,2/7,8; Caen 8,5/12,7
  (wszystkie perspektywy Caen ok. 18/27). Maszyna: 32 GB, 8 rdzeni. Plan 4 wybiera między
  24 bit upakowanym a `i32` (dwa razy więcej niż 16 bit).
- Licencje zestawów: kopiowanie do lokalnej biblioteki jest na odpowiedzialność
  użytkownika; aplikacja niczego nie udostępnia ani nie eksportuje audio.
- Lipiny: manuały 54 klawisze (do f3), pedał 30.

## 14. Zostawione wykonawcy

Układ crate'a i granica Python–Rust, algorytm interpolacji i przejścia w release, dokładne
krzywe żaluzji/tremola/suwaków syntezatora (do strojenia na ucho), algorytm korekty
formantów, schemat `.voice` w szczegółach, heurystyki typu/stopażu/perspektywy/hałasu.
