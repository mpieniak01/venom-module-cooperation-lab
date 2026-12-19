# R2e · Decyzja technologiczna po pilotażu OpenRouter

**R2 zamknięty. Zachowujemy EN jako format odniesienia i domyślny wybór dla badanego zadania.** KV nie uzyskał niższego kosztu na sukces na obu trasach. Nie zmieniamy konfiguracji produkcyjnej, nie wdrażamy nowego protokołu i nie rozszerzamy tej macierzy.

## Kryterium i wynik

[Plan R2d](R2D.md) wymagał ukończenia wszystkich par na obu modelach, braku utraty trafności i niższego kosztu na sukces na każdym modelu. Po dwóch kontrolach odczytu na model wykonano trzy sparowane zadania trasy i sumy. Wszędzie poprawna składnia i wartości. Nie zadziałała żadna reguła wcześniejszego zatrzymania.

| Model | Format | Zadania złożone | Tokeny wejścia | Tokeny łącznie | USD za 3 próby | USD na sukces |
|---|---|---:|---:|---:|---:|---:|
| Qwen4 35B A3B | EN | 3/3 | 544 | 1004 | 0,00007988 | 0,00002663 |
| Qwen4 35B A3B | KV | 3/3 | 557 | 959 | 0,00007144 | 0,00002381 |
| GPT-OSS 120B | EN | 3/3 | 670 | 1610 | 0,00039870 | 0,00013290 |
| GPT-OSS 120B | KV | 3/3 | 694 | 1632 | 0,00040014 | 0,00013338 |

Na Qwenie KV kosztował o 10,57% mniej, na GPT-OSS o 0,36% więcej. Na obu trasach KV zwiększył liczbę tokenów wejścia. Na Qwenie spadek o 58 tokenów wyjścia z nadwyżką pokrył wzrost o 13 tokenów wejścia. Zmienna długość odpowiedzi i rozumowania ogranicza możliwość przypisania różnic kosztu samej notacji. Włączenie kontroli odczytu zachowuje kierunek wyniku na obu modelach.

## Rozliczenie całego pilotażu

| Model | Dostawca | Odczyt | Wszystkie próby | Tokeny | Suma czasów żądań | Wycena maks. USD | Rozliczono USD |
|---|---|---:|---:|---:|---:|---:|---:|
| qwen/qwen4-35b-a3b | venice/fp8 | 2/2 | 8/8 | 2560 | 11,703 s | 0,00108020 | 0,00019563 |
| openai/gpt-oss-120b | google-vertex/global | 2/2 | 8/8 | 4204 | 11,665 s | 0,00292554 | 0,00102744 |
| Razem | | 4/4 | 16/16 | 6764 | 23,368 s | 0,00400574 | 0,00122307 |

Wszystkie 16 potwierdzeń odpowiada rozliczeniom w language_budget_v1. Bez ponowień, otwartych rezerwacji i ucięć. Trasy tymczasowe. Temperatura 0, limit odpowiedzi 768, ziarno danych 20261224. Kolejność formatów EN/KV dla odczytu, następnie KV/EN, EN/KV i KV/EN. Sumy w zadaniach wynosiły 18, 12 i 11.

## Odtwarzanie i granice decyzji

Lokalny operator może pobrać dowody przez `GET /api/v1/cooperation-lab/language/openrouter/r2e`. Odczyt ponownie ocenia zapisane odpowiedzi i nie wysyła zapytań do dostawcy. Magazyn SQLite `language_r2e_v1` zawiera instrukcję, ziarno, ofertę, skrót planu, identyfikator żądania, dostawcę, tekst, czas, tokeny i koszt każdej próby. Przed startem POST z modelem wycenia serię. Wykonanie wymaga zgodnego approved_hash. Po zakończeniu ponowne zgłoszenie zwraca archiwum. Identyfikatory planów z kontrolą budżetu znajdują się poniżej.

- Qwen `f1b90185917dd2fe518ed65b0981e73f5784637ea175605890e51901a6cfc8d1`
- GPT-OSS `682dc899b0952011029310c87d745cf1092d64de00872f69ceb0fc7152a95641`

Wzorce przygotował koder. Badano odbiorcę B na czterech wspólnych przypadkach, w tym trzech złożonych. Nie mierzono płatnego nadawcy A ani pełnej komunikacji dwóch modeli. Tak mała próba nie rozstrzyga o ogólnej przewadze formatu. Na lokalnej Gemmie EN również miał najniższy koszt tokenowy na sukces na wzorcach L2. Do tematu warto wrócić przy konkretnym zadaniu produkcyjnym z inną strukturą lub objętością danych.
