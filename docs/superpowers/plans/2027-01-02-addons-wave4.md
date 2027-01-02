# Pakiet dodatków, fala 4 — instrumenty (sesja G)

> **Wykonanie:** jedna sesja, Sonnet z niskim wysiłkiem, we własnym worktree.

**Cel:** punkt 11 — wbudowane, zablokowane instrumenty zamiast Small/Medium/Large.
**Projekt:** `docs/superpowers/specs/2027-01-02-addons-design.md` (punkt 11 i "Uzupełnienie").
**Zasady:** jak w nagłówku wave1, ale **bez nowych pól profilu** (wersja 19). Testy piszesz, nie uruchamiasz.

## Instrumenty
Źródło dyspozycji: `D:\Downloads\Disp\<plik>.txt` (głosy, kolejność, klawiatury i zakresy z pliku; tylko do odczytu).

| JSON w `organizer/assets/instruments/` | Nazwa | Źródło |
|---|---|---|
| `positiv.json` | Positiv organ | `Positiv.txt` |
| `chapel.json` | 1+P \| Chapel | `Chapel.txt` |
| `german-baroque-2p.json` | 2+P \| German Baroque | `2+P-Ger-Bar.txt` |
| `symphonic-2p.json` | 2+P \| Symphonic | `2+P-Sym.txt` |
| `german-baroque-3p.json` | 3+P \| German Baroque | niżej (`3+P-Ger-Bar.txt` odsyła do Naumburga) |
| `symphonic-3p.json` | 3+P \| Symphonic | `3+P-Sym.txt` (Floating Division włączona) |

### Naumburg, St. Wenzel (pipeorganmap.com/organ/naumburg-st-wenzel)
- Rückpositiv (I): Principal 8', Viol di Gambe 8', Praestanta 4', Quintadehn 8', Rohr-Floete 8', Vagara 4', Rohr-Floete 4', Nassat 3', Octava 2', Rausch-Pfeife 2fach, Mixtur 5fach, Fagott 16'
- Hauptwerk (II): Principal 16', Quintadehn 16', Octava 8', Spitz-Floete 8', Praestanta 4', Cornet 4fach, Gedakt 8', Spitz-Floete 4', Sesquialter 2fach, Octava 2', Quinta 3', Weit-Pfeife 2', Mixtur 8fach, Bombart 16', Trompete 8'
- Oberwerk (III): Bordun 16', Principal 8', Hohl-Floete 8', Unda maris 8', Praestanta 4', Gemshorn 4', Quinta 3', Octava 2', Wald-Floete 2', Tertia 1 3/5', Quinta 1 1/2', Sif-Floete 1', Scharff 5fach, Vox humana 8'
- Pedal: Principal 16', Violon Bass 16', Subbass 16', Octaven Bass 8', Violon Bass 8', Octaven Bass 4', Octava 2', Mixtur Bass 7fach, Posaune 32', Posaune 16', Trompet Bass 8', Clarin Bass 4'

Nazwy ujednolić z `2+P-Ger-Bar.txt` (np. Octave, Hohl Flöte, Spitz Flöte, Gedackt, Sub Baß, Principal Baß, Octav Baß, Posaunen Baß, "Mixtur 5 fach"). Manuały C–c3, pedał do d1, bez Cis, bez Floating Division.

## Konfiguracja (dobór sesji G, właściciel poprawi później)
- Każdy instrument: `"locked": true`, tryb syntezy; zakresy i opcje klawiatur z pliku; szerokości głosów jak z auto width; położenia klawiatur (`position_lr/height/depth`), w 3+P German Baroque Rückpositiv = głębokość "positiv"; kolejność manuałów (`manual_rank`) zgodna z instrumentem.
- Żaluzje: tylko w instrumentach symfonicznych (manuał II, w 3+P także III), bez urządzenia.
- Tremolo w manuałach, pogłos pasujący do wnętrza (kaplica mała, barok kościół, symfonika duża sala/katedra), temperacja: barokowe z listy `TEMPERAMENT_CENTS`, reszta równa.
- Positiv: klawiatura dzielona od cis1 (61), głosy "B"/"M" z pliku to bass/discant, krótka oktawa włączona, zakres do c3 bez najwyższej oktawy jak w pliku.
- Typy głosów (`flute/principal/string/reed/mixture`, języczki = anches) i nazwy pasujące do rodzin w `sound/synth/presets.py`; stopy z ułamkami i 32' muszą parsować się przez `parse_footage`; "Vox Celestis"/"Unda Maris" rozstrojone, jeśli synteza to obsługuje.
- Master volume jest ustawieniem globalnym, nie instrumentu — nie ustawiać.

## Kod
- `organizer/services/templates.py`: format JSON rozszerzony o powyższe (pola opcjonalne), przeniesienie przez `InstrumentPlan` i `create_profile_from_plan`; przy blokadzie ustawianie idzie przed zablokowaniem. Usuń `small/medium/large.json` i zaktualizuj odwołania (kreator, przyciski, `tools/stage.py`, spec PyInstallera, self-test).
- Instrumenty z liczbą głosów ponad `edition.MAX_VOICES` nie są oferowane (jak dziś); przydziału do wydań nie zmieniaj.
- Urządzeń MIDI JSON nie zawiera; kreator przypisuje je jak dziś (liczba klawiatur zależy od instrumentu, także bez pedału).

## Testy
Każdy JSON wczytuje się i tworzy profil: liczby głosów 6, 7, 26, 59, 53, 90; `locked`; podział Positivu 61; Floating Division tylko w 3+P Symphonic; `parse_footage` dla każdego głosu; kreator dla instrumentu bez pedału.
