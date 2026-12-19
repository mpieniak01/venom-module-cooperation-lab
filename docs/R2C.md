# R2c · Trasa i suma osobno

Gemma 4 E4B Q4_K_M w Ollama, ta sama rewizja i parametry co w [R2b](R2B.md). Sześć niezależnych sesji B, wzorce z kodera, jeden przypadek z trzema rekordami. Bez ponowień. Suma wymagała dodania 2 + 9 + 9. Trasa wymagała przejścia S → D → X, mimo kolejności rekordów S, X, D.

| Format | Trasa | Suma | Tokeny trasy | Tokeny sumy |
|---|---|---:|---:|---:|
| EN | Toruń → Opole → Słupsk ✓ | 20 ✓ | 171 | 136 |
| CSV | Słupsk → Toruń → Opole ✗ | 20 ✓ | 163 | 127 |
| KV | Toruń → Opole → Słupsk ✓ | 20 ✓ | 183 | 147 |

Wszystkie odpowiedzi miały prawidłowy schemat. 5/6 poprawnych, 857 tokenów wejścia i 70 wyjścia, 19,08 s w wywołaniach, 0 USD. Pierwsze wywołanie zajęło 17,98 s. Po R2b i R2c wykorzystano 11/194 wywołań i 1922 tokeny, bez otwartych rezerwacji.

W CSV model zaczął od miasta końcowego. W R2b prawidłowo skopiował wszystkie pola. Błąd wystąpił już przy samej trasie, bez dodatkowego zadania arytmetycznego. Nie znamy przyczyny ani częstości. Jeden przypadek nie rozstrzyga o jakości formatu.

## Odtworzenie

Seria `226d00791b96406e9f3e04ec9c97c0d8` wskazuje źródło `ff8d310fa99f4830aa4c689686cf91fc` w `basis`. Profil `split`, ziarno 20261222, przypadek split01, warianty en, csv, kv, limit 768 tokenów wyjścia. Plan wymaga zgodnej decyzji R2b i wspólnego klucza. Eksporty JSON, JSONL i CSV odtworzyły oceny i raport bez różnic. Ponowne planowanie zwróciło zero nowych wywołań.

## Cel R2d · wybór formatu do pilotażu

Rozstrzygnąć, czy krótszy komunikat zachowuje poprawność całego zadania względem EN. W jednym etapie wykorzystać historyczne wyniki L2, zamknąć porównanie trasy z sumą na obecnym przypadku dla EN i KV (2 wywołania wskazane przez planer) i sprawdzić wrażliwość CSV na kolejność. Dla CSV porównać dwie inne permutacje z tymi samymi odsyłaczami oraz kontrolę EN na tych permutacjach (4 wywołania diagnostyczne). Zmieniać tylko kolejność w obrębie formatu. Jeżeli CSV pozostanie niestabilny, wyłączyć z proponowanej ścieżki bez naprawy. Jeżeli oba formaty w zadaniu łącznym zawiodą, wstrzymać wybór. Porównać tokeny na poprawny wynik z uwzględnieniem porażek. Raportować osobno permutacje i niezależne przypadki. To propozycja, dalszych prób nie wykonano.
