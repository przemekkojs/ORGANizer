# Pogłos (reverb) — projekt

Data: 2026-12-20. Status: do zatwierdzenia.

## Po co

Próbki syntezatora są "dry", a część próbek Hauptwerka też. Bez przestrzeni instrument brzmi jak
nagrany w komorze bezechowej. Pogłos ma dać wrażenie kościoła: od małego (1–2 s) po duży (> 5 s),
z naturalnym tłumieniem skrajnych pasm (wysokie tony zanikają szybciej, najniższe też nie dudnią
w nieskończoność).

## Cele

- Dropdown **Reverb** w zakładce Engine: `None` + wpisy banku pogłosów.
- Dwa suwaki 0–100 pod "Master volume": **Dry** (bezpośredni dźwięk piszczałek, "bliskie
  piszczałki") i **Room** (poziom pogłosu). Master steruje całością.
- Pogłos należy do **profilu** (całego instrumentu), nie do sekcji. Może pochodzić z innego
  samplesetu niż próbki: próbki z "EXAMPLE 2" można umieścić w przestrzeni z "EXAMPLE".
- **Bank pogłosów** = wbudowane wpisy + impulsy z Hauptwerka (`ImpulseResponseReverbs`), wszystkie
  widoczne w dropdownie.
- Wbudowane **Small / Medium / Large** są zawsze dostępne, bez żadnych plików.
- Jeden tor DSP: pogłos splotowy. Wbudowane wpisy to impulsy generowane programowo.

## Poza zakresem (świadomie)

- Pogłos per sekcja/klawiatura. Panorama per sekcja to osobna, późniejsza funkcja.
- Rozbudowane kształtowanie pogłosu (edytor czasu zaniku, pasm, pre-delay). Generator impulsu ma
  jednak przyjmować te parametry, żeby to było później tanie.
- Antycelem jest pogłos, który psuje atak i czytelność nut przy gęstej grze, albo który powoduje
  trzaski (underruns) na zwykłym sprzęcie.

## Podejścia, które rozważyliśmy

| | Opis | Plusy | Minusy |
|---|---|---|---|
| A | FDN dla wbudowanych + osobny konwolwer dla impulsów | FDN tani w CPU | dwa tory DSP, przejścia między nimi |
| **B (wybrane)** | Jeden konwolwer; wbudowane wpisy to syntetyczne impulsy (szum z zanikiem per pasmo, osobny dla L i R) | jeden tor, jednolity bank, "lepsze kształtowanie" później to tylko zmiana generatora | stały koszt CPU zależny od długości impulsu (6–8 s stereo to dużo) |
| C | Samo algorytmiczne | najprościej | nie spełnia wymagania impulsów z Hauptwerka |

Wyjście awaryjne: jeśli pomiar CPU dla Large okaże się nie do przyjęcia, dla wbudowanych wpisów
dokładamy FDN za tym samym interfejsem pogłosu (wtedy B zamienia się w A).

## Projekt

### Silnik (Rust, `native/organ_engine`)

- Nowy moduł `reverb.rs`: stereofoniczny **jednorodnie partycjonowany konwolwer FFT** (partycja =
  `BLOCK`). Wszystkie bufory alokowane przy tworzeniu/ładowaniu impulsu, nie w `render`.
- Miejsce w torze: w `Renderer::block`, **po zsumowaniu szyn, przed `master`**:
  `wet = reverb(suma)`; `out = dry_gain * suma + room_gain * wet`. Suwaki Dry/Room to dwa
  `SmoothedGain` (jak `master`), więc zmiany nie trzeszczą. Limiter zostaje na końcu.
- Konwolwer pracuje na wątku audio w `render` (jak reszta) albo na puli roboczej, jeśli pomiar
  pokaże, że wątek audio nie wyrabia. Wybór: decyzja wykonawcy po pomiarze (`ORGANIZER_PERF`).
- Ładowanie impulsu: komenda przez lock-free ring (jak źródła): impuls przygotowany (FFT partycji)
  poza wątkiem audio, przekazany jako gotowy obiekt, stary trafia do `garbage`. Zmiana impulsu =
  **crossfade** starego i nowego wyjścia (kilkadziesiąt ms), żeby nie było kliknięcia.
- `None` = konwolwer omijany (zero kosztu), Room ignorowany.
- Nowe `BusParam`/komendy: `SetReverb` (impuls), `SetMix(dry, room)`. Zmiana granicy → podbicie
  `API_VERSION` w Rust i `REQUIRED_API_VERSION` w Pythonie razem.

### Generator impulsów wbudowanych (`sound/reverb/`, Python, numpy-free interfejs)

- Wejście: `ReverbSpec` (zamrożony): `rt60_mid_s`, mnożniki RT60 dla pasm (np. 125 Hz, 250 Hz,
  500 Hz–2 kHz, 4 kHz, 8 kHz), pre-delay, długość. Wyjście: dwa kanały float.
- Metoda: szum biały (osobne ziarno dla L i R) → filtracja na pasma → obwiednia wykładnicza z RT60
  danego pasma → suma. To daje tłumienie wysokich i niskich zależne od pasma.
- Wartości wyjściowe (do strojenia na ucho, nie ostateczne): Small RT60 ~1,5 s, Medium ~4 s,
  Large ~7 s; wysokie pasma (8 kHz) zanikają ok. 2–3x szybciej niż środek, najniższe ok. 1,3x.
- Wygenerowany impuls jest deterministyczny (stałe ziarno), więc ten sam wpis brzmi tak samo przy
  każdym uruchomieniu. Wynik cache'owany na dysku obok biblioteki.
- Generator działa w procesie silnika (numpy tam już jest), aplikacja Qt go nie importuje.

### Import impulsów (`voicelib/`)

- `odf/` czyta definicje impulsów z Hauptwerka (`ImpulseResponseReverbs`): pliki WAV (+ parametry,
  jeśli definicja je niesie: poziom, opóźnienie, długość). Brak parametrów = liczone z samego WAV
  (poziom normalizacji, przycięcie ciszy na końcu).
- Impulsy kopiowane do biblioteki jako osobne wpisy `reverbs/<id>/` (plik + manifest JSON), niezależne
  od samplesetu, z którego pochodzą. Źródło traktujemy jak dane nieufne i tylko do odczytu (jak resztę
  `voicelib`).
- Dotychczas `voicelib` w ogóle nie czyta impulsów: to nowa funkcja, ze scenariuszami "brak
  impulsów", "uszkodzony WAV", "wielokanałowy/mono impuls" (mono = ten sam sygnał na L i R).

### Bank pogłosów i profil

- `ReverbBank` (Qt-free): lista wpisów `{id, nazwa, kind: builtin|library}`; wbudowane zawsze
  pierwsze po `None`.
- Profil (`OrganState`): `reverb_id` (domyślnie `"none"`), `reverb_dry`, `reverb_room` (0–100,
  zapisywane tylko gdy różne od domyślnych). `ProfileStore.VERSION` 6 (jak przy `engine_mode`:
  nowe pola opcjonalne, starsze wersje wczytują się z domyślnymi).
- Gdy zapisany `reverb_id` nie istnieje w banku (np. usunięty sampleset): spada na `none`, z
  komunikatem w statusie (bez dialogu modalnego).
- Master volume zostaje globalny w `SoundSettings`.

### Protokół i aplikacja

- `protocol.py`: `ReverbChanged(reverb_id, dry, room)` (+ pola w `FullSync`). Impuls ładuje proces
  silnika sam, po identyfikatorze, z biblioteki (aplikacja nie przesyła próbek).
- `SoundService.sync_reverb()` (jak `sync_tuning`): diff względem ostatnio wysłanego, wołane z
  `sync()` i przy zmianie profilu.
- `engine_panel.py`: `SafeComboBox` "Reverb" + dwa suwaki Dry/Room pod Master volume; wartości w
  profilu, zmiany debounce'owane. Dropdown odświeża się po zmianie biblioteki.
- Domyślne **Dry = 100, Room = 35** przy wybranym pogłosie (propozycja, do strojenia na ucho).

## Kolejność prac (trzy etapy, każdy działa sam)

1. **Silnik + wbudowane**: `reverb.rs`, generator Small/Medium/Large, `ReverbChanged`, profil v6,
   dropdown i suwaki. Daje działającą funkcję bez importu. Zawiera pomiary CPU/pamięci.
2. **Import impulsów** w `voicelib` (+ testy na prawdziwej instalacji, pomijane bez Hauptwerka).
3. **Bank w dropdownie**: wpisy z biblioteki, odświeżanie, obsługa brakującego impulsu.

## Ryzyka i testy

- **CPU**: konwolwer 7 s stereo przy 48 kHz to ok. 336 tys. próbek na kanał; partycjonowane FFT
  powinno dać jednocyfrowy % jednego rdzenia, ale trzeba to zmierzyć przy 2000 piszczałek
  (`tests/sound/test_engine_perf.py`, `ORGANIZER_PERF=1`) i podać wynik w README dźwięku.
- **Pamięć**: impuls + partycje FFT per kanał; stały limit długości impulsu (np. 10 s), dłuższy jest
  obcinany z krótkim wyciszeniem na końcu.
- **Poprawność**: test, że Room=0 daje wyjście równe obecnemu (bit w bit, `None` = bez zmian);
  test splotu na impulsie delta (wyjście = wejście); test zaniku RT60 generatora (pomiar nachylenia
  w pasmach); test crossfade bez skoku poziomu; test, że `render` nie alokuje.
- **Częstotliwość próbkowania**: impuls z innej częstotliwości niż silnik jest resamplowany przy
  ładowaniu (silnik wspiera 44,1/48/96 kHz).
- **Limiter**: pogłos dodaje energii, więc poziom Room musi mieć rozsądny zapas względem
  `DEFAULT_GAIN`, żeby domyślnie nie uruchamiać limitera na tutti.

## Zostawione wykonawcy (drobne decyzje)

Rozmiar partycji i ewentualny podział impulsu na część krótką/długą, dokładne krzywe suwaków
(liniowo czy dB), konkretne parametry Small/Medium/Large, miejsce pamięci podręcznej impulsów.
