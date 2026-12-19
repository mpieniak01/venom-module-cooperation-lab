# R2b · Czy Gemma potrafi odczytać trzy rekordy?

**5/5 prób poprawnych, jeden wspólny przypadek.** Każda niezależna sesja B otrzymała wzorzec z kodera i zwróciła trzy tablice JSON z polami id, city, next i units w kolejności wejścia. Wszystkie wartości, typy, polskie znaki i pozycje były zgodne. Zadanie nie wymagało podążania za odsyłaczami ani liczenia. Wynik obejmuje też umiejętność wygenerowania odpowiedzi JSON.

| Kolejność | Pola | Wejście | Wyjście | Tokeny na sukces | Czas wywołania |
|---|---:|---:|---:|---:|---:|
| KV | 12/12 | 170 | 33 | 203 | 15,402 s |
| TOON | 12/12 | 173 | 33 | 206 | 0,481 s |
| EN | 12/12 | 158 | 41 | 199 | 0,488 s |
| JSON | 12/12 | 171 | 33 | 204 | 0,418 s |
| CSV | 12/12 | 150 | 33 | 183 | 0,450 s |

Wszystkie próby były ocenialne. Łącznie 822 + 173 = 995 tokenów, 17,24 s w wywołaniach, 0 USD za API. Pierwsze wywołanie trwało znacznie dłużej, więc nie porównujemy szybkości formatów. W EN odpowiedź zawierała dodatkowe spacje. CSV zużył o 8 tokenów mniej na wejściu niż EN i o 16 mniej łącznie. Pojedynczy przypadek nie pozwala oszacować przewagi w populacji.

## Decyzja po odczycie

Wykorzystano [trzy serie L2](R2A_AUDIT.md) po 500 odpowiedzi. Każda obejmowała te same 20 przypadków. Pełny kontrakt zapisu A spełniły CSV, KV i JSON po 60/60. TOON i EN uzyskały po 0/60 w rygorystycznej ocenie zapisu. Nie przenosimy tej oceny na odbiór wzorca.

Do osobnych prób trasy i sumy plan wybiera EN jako odniesienie oraz CSV i KV. Dla trzech dopuszczonych kandydatów rozstrzyga suma tokenów wymiany A+B w L2 na identycznych przypadkach. CSV zużył 20 121, KV 22 540, JSON 22 598. Różnica KV względem JSON to tylko 58 tokenów. JSON pozostaje rezerwowy. W TOON warto osobno sprawdzić generowanie nagłówka. Poprawny prosty odczyt nie rozstrzyga, czy błąd zadania złożonego wynika z relacji, dodawania czy ich połączenia.

**Następny plan C** wymaga osobnego zatwierdzenia. Obejmuje najwyżej 6 wywołań B na wzorcach, po jednej trasie i jednej sumie dla każdego wybranego formatu. Nie wykonano ich w R2b. Brak poprawnego EN lub kwalifikujących się kandydatów kieruje do diagnozy D bez automatycznego startu.

## Odtworzenie i limity

- Ollama `gemma4:e4b` Q4_K_M, rewizja `dc35e8d9c6061baa6f0fa870975ab6932e2542b579b13ea0f199fa4bb7300c9c`. Sonda `ff8d310fa99f4830aa4c689686cf91fc`, protokół `sal-w2-read-probe-v1`, ocena `w2-read-v1`, dane i instrukcja `read-v1`.
- W API `/api/v1/cooperation-lab/language` pobierz `GET runs/ff8d310fa99f4830aa4c689686cf91fc`. Sekcja `basis` wskazuje źródła, skróty planów i wyników. Eksport `GET trials/local/ff8d310fa99f4830aa4c689686cf91fc?fmt=json` oraz JSONL i CSV dały identyczne rekordy i zero rozbieżności przy ocenie offline.
- Do `POST plans` służy obiekt `config` z serii, z profilem `read`, ziarnem 20261222, przypadkiem read01 i limitem 768 tokenów odpowiedzi. Ponowne planowanie zwróciło `calls=0` i identyfikator serii w `reuse`. Nowy start przez `POST runs` wymaga skrótu planu i klucza idempotencji. Archiwum panelu pokazuje wyniki i dowody.
- Plan sprawdza ostatnie 100 wpisów historii, tożsamość modelu, parametry, spójność planu, instrukcji i ocen. Zachowuje źródła decyzji w planie. Wcześniejsze serie L2 nie obciążają nowego budżetu. Zmiana etapu lub wznowienie nie zeruje rejestru R2b.
- [Limity ścieżki](R2A_METHOD.md) dotyczą dostawcy i modelu. Po sondzie wykorzystano 5/14 w B i 5/194 lokalnie. Brak otwartych rezerwacji. Przed wysyłką rezerwujemy wywołanie i tokeny, po odpowiedzi rozliczamy pomiar. Niepewne rozliczenie blokuje kolejne wysyłki.
- OpenRouter ma osobny pułap 40 wywołań i 0,10 USD na model. Adapter pojedynczego kroku korzysta z wyceny i wykonania hosta. Brak automatycznej kampanii W2 przez API płatne. Dotychczasowe kampanie W1 i historyczne profile W2 pozostają poza rejestrem R2b.
