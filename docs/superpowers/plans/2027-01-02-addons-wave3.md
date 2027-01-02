# Pakiet dodatków, fala 3 — plan

> **Wykonanie:** dwie równoległe sesje (F1, F2), Sonnet z niskim wysiłkiem, każda we własnym worktree.

**Cel:** wirtualne klawiatury (punkt 6) i wizualizacja fasady (punkt 4).
**Projekt:** `docs/superpowers/specs/2027-01-02-addons-design.md`, punkty 4 i 6.

## Zasady
Jak w nagłówku `2027-01-02-addons-wave1.md`, z dwiema zmianami: **żadnych nowych pól profilu** (wersja zostaje 19), a testy piszesz, ale ich nie uruchamiasz.

## Wspólne
- Na górze zakładki Keyboards: najpierw fasada (F2), pod nią wirtualne klawiatury (F1), potem dzisiejsze karty. Każda część to osobny widget w osobnym pliku i osobny mixin panelu; `keyboards_panel._render_keyboards` dostaje od każdej sesji tylko jedno wywołanie, żeby scalanie było proste.
- Widoczność (zwinięcie fasady, checkbox klawiatur) to ustawienia `UiSettings`, nie profilu.
- Widgety przeżywają przerysowanie zakładki (żywy stan nie ginie) i nie pracują, gdy są niewidoczne.
- Nasłuchy z `MidiDriver` działają na wątku wejścia: tylko kolejkują, Qt odbiera na swoim wątku.

## Review Focus
1. Klawisz trzymany myszą albo w trybie "Przytrzymuj" zostaje zwolniony przy Panic, zmianie profilu, zmianie układu klawiatur i ukryciu klawiatur (test w F1).
2. Klik na klawiaturze bez urządzenia gra, także z opcjami klawiatury i podziałem (testy w F1).
3. Zablokowany profil: przeciąganie sekcji fasady nic nie zmienia i nie pokazuje błędów (test w F2).
4. Instrument bez klawiatur albo z samym pedałem rysuje się bez wyjątków (testy w F1 i F2).
5. Dwie klawiatury w tym samym położeniu obie są widoczne i klikalne (test w F2).

## F1. Wirtualne klawiatury
- `MidiDriver.press_virtual_key(channel: int, note: int, on: bool) -> None` (kanał logiczny 1..16): klawisz pseudo-urządzenia, który idzie tą samą drogą co klawisz urządzenia (opcje klawiatury, transpozytor, sostenuto, couplery B/M, harmonizer, nasłuchy, Hauptwerk), bez stref wejść. `release_virtual_keys() -> None` zwalnia wszystkie.
- Widget: klawiatury jedna pod drugą, manuały od najwyższego do najniższego, pedał na dole. Klik, glissando przez przeciąganie, checkbox "Przytrzymuj" (klik włącza i wyłącza).
- Zakres: `key_low`..`key_high`; bez ograniczenia C–c4 (36..96), pedał C–g1 (36..67). Nieme klawisze (krótka oktawa, Bez Cis) przygaszone, klawisz podziału oznaczony kreską.
- Podświetlenie: klawisze własne (`add_direct_note_listener`) i z couplera (`add_virtual_note_listener` minus własne) w dwóch różnych kolorach motywu.
- Napisy w UI po angielsku, jak reszta aplikacji.
- Testy: `press_virtual_key` w `midi` (opcje, coupler, zwolnienie, panic); widget: klik, przytrzymanie, glissando, zakres.

## F2. Wizualizacja fasady
- Rysowana `QPainter`em, kolory z motywu, zwijana (przycisk nad nią).
- Sekcja na każdą klawiaturę: lewo–prawo i wysokość z `OrganKeyboard.placement()`, głębokość = mniejsza i przygaszona, Positiv w balustradzie z przodu na dole. Floating Division u góry w głębi, gdy `floating_enabled`. Sekcje w tym samym miejscu są przesunięte tak, by żadna nie była zasłonięta w całości.
- Na żywo: sekcja świeci, gdy na jej klawiaturze gra nuta; piszczałki błyskają od basu (lewo) do dyszkantu (prawo); liczba świecących zależy od włączonych głosów; lamele żaluzji ruszają się z pedałem (`keyboard.swell_id`).
- Klik przewija zakładkę do karty klawiatury; przeciąganie ustawia położenie przez `set_keyboard_position` (Positiv: upuszczenie w balustradzie). W zablokowanym profilu przeciąganie wyłączone.
- Testy: układ sekcji jako czysta funkcja bez Qt (położenia, nakładanie), klik, przeciąganie, blokada, pusty instrument.
