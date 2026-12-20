# Kierunki rozwoju silnika organowego (po rdzeniu)

Kolejność w grupach: od największego zysku w stosunku do kosztu.

## Sampler
1. Kilka release'ów zależnych od długości dźwięku (krótkie nuty brzmią naturalnie).
2. Wyrównanie fazy przy przejściu w release, kilka ataków i pętli.
3. Kilka perspektyw mikrofonowych naraz z suwakami.
4. Nagrane próbki tremulanta.
5. Częściowe ładowanie, potem streaming release'ów z dysku.
6. Voicing pojedynczych piszczałek (głośność, strój, barwa).

## Syntezator
1. Analiza próbek → parametry syntezatora („zsyntetyzuj ten głos”).
2. Presety głosów jako `.voice` (współdzielone między profilami).
3. Sterowanie pojedynczymi piszczałkami.
4. Modelowanie fizyczne (waveguide) dla wybranych typów.

## Wspólne
1. Pogłos: kształtowanie (czas zaniku, pasma, pre-delay), osobny pogłos/panorama per sekcja; format `.hbw` impulsów Hauptwerka jest zamknięty i nie jest czytany (patrz `voicelib/README.md`, "Reverbs").
2. Rozmieszczenie piszczałek w przestrzeni stereo (układ C/Cis).
3. Model wiatru (ugięcie ciśnienia przy tutti).
4. Kradzież głosów według słyszalności zamiast wieku.
5. Wyjścia wielokanałowe / ASIO.
6. Nagrywanie do WAV i odtwarzanie MIDI.
7. Hałasy traktury i dmuchawy jako opcja.
8. Menedżer biblioteki (przeglądanie, odsłuch, porządkowanie).
