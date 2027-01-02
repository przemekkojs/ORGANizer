# Rzędy mikstur i repetycje — projekt

## Cel

Głos typu mikstura ma brzmieć jak prawdziwa mikstura: z nazwy wiadomo, jakie ma rzędy,
rzędy da się dodawać, usuwać i ustawiać (typ i stopaż), a mikstura repetuje. Dziś rzędy
to same oktawy i kwinty o jednym brzmieniu, więc Cornett i Sesquialtera nie mają tercji.
Prawdopodobnie ostatnia zmiana przed v0.3.0.

## Podejścia

1. **Rzędy jako lista w głosie** (wybrane): każdy rząd ma już w silniku własne piszczałki,
   więc dostaje własny typ i stopaż.
2. Każdy rząd jako osobny ukryty głos: zjada limit głosów (32 w lite) i komplikuje
   repetycje. Odrzucone.

## Rzędy

- Rząd to `(typ, stopaż)`. Typy: flet, smyczek, pryncypał, język. Od 1 do 10 rzędów.
- Dopóki użytkownik nie edytuje rzędów, wynikają z nazwy i stopażu głosu; zapisywane są
  tylko rzędy ustawione ręcznie. "Reset to default" je kasuje.
- Domyślne zestawy:

| Nazwa | Rzędy |
|---|---|
| Cornett | flet 8', pryncypał 4', flet 2 2/3', flet 2', flet 1 3/5'. Przy "4 fach" odpada 8', przy "3 fach" zostają 2 2/3', 2', 1 3/5' |
| Sesquialtera | pryncypał 2 2/3', 1 3/5' |
| Rauschpfeife | pryncypał 2 2/3', 2' |
| pozostałe (Mixtur, Cymbel, Scharff, Fourniture, Harmonia, nieznane) | pryncypały: kolejne kwinty i oktawy w górę od stopażu głosu |

- Liczba rzędów: z nazwy ("3 fach", "5 x", rzymskie; z "3-4 fach" jak dziś), potem
  z ręcznego parametru `choruses` starszych profili, potem 4 (stopaż >= 2') lub 3.
- Drabinka: 16, 10 2/3, 8, 5 1/3, 4, 2 2/3, 2, 1 1/3, 1, 2/3, 1/2, 1/3, 1/4 (stóp).
  Np. Mixtur 2' 4 fach = 2, 1 1/3, 1, 2/3.

## Repetycje

- Granica: żadna piszczałka nie brzmi wyżej niż piszczałka 2' na klawiszu c4 (MIDI 96).
  Liczona z nominalnych wysokości (klawisz i stopaż), niezależnie od stroju i A4.
- Rzędy kwintowe i oktawowe: gdy najwyższy przekracza granicę, odpada, a pod najniższym
  dochodzi następny szczebel drabinki. Typy i głośności zostają przy miejscach
  (od najniższego).
- Inne rzędy (tercja i podobne): przekraczający rząd sam schodzi o oktawę.
- Przykład (Mixtur 2' 4 fach): od C 2, 1 1/3, 1, 2/3; od f2 2 2/3, 2, 1 1/3, 1;
  od cis3 4, 2 2/3, 2, 1 1/3; od f3 5 1/3, 4, 2 2/3, 2.
- Repetycje są domyślnie włączone, w Cornetcie wyłączone; można to zmienić w każdym
  głosie. Zastępują dzisiejsze repetycje dopasowane do nagrań (`mixture.BREAKS`) i
  ograniczenie `MIX_TOP_HZ`.

## Panel

W oknie "Parameters..." głosu typu mikstura, w miejscu listy "Mixture choruses":
lista rzędów (typ, stopaż, usuń), "Add rank", "Reset to default", pole "Breaks
(repetition)". Zmiana przebudowuje piszczałki głosu (trzymane nuty startują od nowa).
W zablokowanym instrumencie wyłączone.

## Moje rozstrzygnięcia

- Rząd pryncypałowy gra dzisiejszym, dopasowanym brzmieniem mikstury (`"mixture"`
  voicing); flet, smyczek i język grają swoim.
- Suwaki głosu (głośność, jasność, ...) działają na wszystkie rzędy naraz.
- Tylko wbudowany syntezator (także stopy "Synthesized" w trybie sampler). Próbki bez zmian.
- Profil: wersja 20, klucze `"ranks"` i `"repeats"` tylko gdy ustawione.

## Poza zakresem

Ręczna lista klawiszy repetycji, osobne głośności rzędów, rzędy głosów próbkowanych.

## Skutek uboczny

Wszystkie istniejące mikstury zmienią brzmienie, także w obecnych profilach.
