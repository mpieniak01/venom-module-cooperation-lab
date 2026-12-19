# R1a · odtwarzalność lokalnego archiwum W1

Stan modułu `be43f14`. **Wynik częściowy.** W próbce można odtworzyć wszystkie dostępne liczniki. W serii zakończonej da się także odtworzyć oceny i potwierdzić je wcześniejszym raportem. W zatrzymanej brakuje treści historycznej instrukcji. Odtworzenie wyniku z odpowiedzi nie oznacza powtarzalności generacji.

## Zakres i metoda

W chwili odczytu lokalne `language_runs` zawierało 24 serie zakończone, jedną zatrzymaną i jedną z błędem. Do porównania wybrano zakończoną serię „Długość” z niezależnym zapisem agregatów oraz jedyną zatrzymaną serię. Poza zakresem są zdalne kampanie OpenRouter i kwalifikacja modeli. Dwie próbki nie wystarczają do oceny całego archiwum.

Odczyt SQLite przez URI z `mode=ro`. Stan z JSON przetworzono w pamięci, bez zapisu surowych prób do repozytorium. Przed pseudonimizacją sprawdzono skróty. W kopiach kroków zastąpiono identyfikatory modeli numerami według kolejności konfiguracji. Poniższe aliasy serii to pierwsze 12 znaków SHA-256 z identyfikatora zapisanego jako JSON. Brak wywołań modeli, wznowień, migracji i zmian historycznych ocen.

| Miara | Długość · 30259cd38b47 | Rozpoznanie · 8de3006d12ea |
|---|---:|---:|
| Status | completed | stopped |
| Wywołania w planie | 72 | 2 |
| Zapisane wyniki wywołań | 72 | 1 |
| Bez błędu wykonania | 72 | 0 |
| Bez zapisanego wyniku | 0 | 1 |
| Zaplanowane porównania B1/B2 | 36 | 0 |
| Ocenialne porównania | 36 | 0 |
| Poprawna interpretacja B1 | 12/36 | brak podstaw |
| Poprawne zadanie B2 | 6/36 | brak podstaw |
| Tokeny wejścia i wyjścia | 13 932 | 919 |
| Zgodność skrótu planu i danych | tak | tak |
| Zgodność szablonów z bieżącą wersją | tak | nie |
| Zgodne skróty faktycznych instrukcji | 72/72 | 0/1 |

## Skąd pochodzi wynik

| Pole protokołu | Źródło i kontrola |
|---|---|
| Seria i konfiguracja | Porównać kolumnę status z polem stanu. Odtworzyć digest z protocol, config, identities, parameters, fixtures i prompts według [service.py](../venom_module_cooperation_lab/language/service.py). Skrót planu nie obejmuje treści odpowiedzi. |
| Przypadek, wariant, rola, wywołanie | steps zawiera case, variant, sender, receiver, role, source i id. Sprawdzić unikalność id, calls względem liczby kroków i klucze results względem wykonanego prefiksu planu. Osobne identyfikatory klastra, powtórzenia i próby nie są jawne w tych zapisach. |
| Wykonanie i przerwanie | done odpowiada liczbie results, łącznie z błędami. Oddzielić error i stop_reason od brakujących wyników. Suma input_tokens i output_tokens po wynikach obejmuje B1 oraz nieudaną odpowiedź. Brak podstaw do wyceny USD. |
| Wersja danych i instrukcji | Porównać fixtures ze skrótem listy przypadków w kolejności config.cases. Odtworzyć prompts z par krok i prompt z zastępczą treścią `<raw>`. Dla każdego wyniku porównać prompt_sha256 ze skrótem instrukcji z [protocol.py](../venom_module_cooperation_lab/language/protocol.py) z wiadomością wyznaczoną przez delivered. Skróty wykorzystują SHA-256 z JSON z uporządkowanymi kluczami. |
| Ocena | comparisons porównać z liczbą końcowych kroków B2. [reports.report](../venom_module_cooperation_lab/language/reports.py) łączy B1 i B2 po przypadku, nadawcy, odbiorcy i wariancie. W próbce „Długość” wymagano obu zestawów sprawdzeń i braku błędu. Sumować understood i passed oddzielnie. recognition nie tworzy pary B1/B2. |

## Kontrola względem wcześniejszego raportu

Punktem odniesienia jest lokalny raport W1 „Notacje i długość” (`SAL_W1_NOTATION.md`, tabela retencji i rejestr). Każdy wiersz obejmuje cztery porównania. Wszystkie wartości odpowiadają historycznej tabeli.

| Wariant | Rekordy | B1 | B2 | Wejście B2 | Całe B2 |
|---|---:|---:|---:|---:|---:|
| Mapa | 18 | 1 | 0 | 850 | 900 |
| Mapa | 9 | 1 | 1 | 676 | 739 |
| Mapa | 3 | 2 | 1 | 556 | 619 |
| CSV | 18 | 2 | 0 | 856 | 905 |
| CSV | 9 | 0 | 0 | 682 | 731 |
| CSV | 3 | 2 | 2 | 562 | 625 |
| EN | 18 | 1 | 0 | 896 | 946 |
| EN | 9 | 1 | 1 | 696 | 744 |
| EN | 3 | 2 | 1 | 560 | 623 |

Suma wejść B2 spada z 2602 do 1678 tokenów (35,5%). Liczba sukcesów B2 rośnie z 0/12 do 4/12. To odtworzenie wcześniejszego pomiaru na tych samych odpowiedziach. W bazie ocena jest wyliczana przy odczycie. Zgodność agregatów nie dowodzi identyczności historycznych ocen każdego wiersza ani wersji oceniającego.

## Diagnoza przerwania i decyzja

Zapisano jedną deklarację rozpoznania z błędem `token_limit` i przyczyną zakończenia `length`. Wejście miało 151 tokenów, wyjście 768. Drugie wywołanie nie ma wyniku. Nie wolno uznać uciętej deklaracji za dowód znajomości formatu ani wyświetlać 0% skuteczności. Plan od początku nie obejmował zadań B2.

Skrót planu zgadza się z zapisanymi polami, lecz odtworzony szablon i instrukcja rozpoznania nie pasują do skrótów. Sprawdzono także definicję DISCOVERY_H6 z pierwszej wersji modułu z W1 (`98649b2`). Obie sprawdzone wersje mają tę samą treść. Sam skrót nie pozwala odzyskać historycznego tekstu. Nie ustalono dokładnej wersji użytej w tej serii. Rozbieżność nie wyjaśnia przerwania, którego przyczynę podaje zapis limitu.

**Kontrole obszarowe.** Dwukrotne przeliczenie obu kopii dało identyczne raporty. Po usunięciu z kopii jednej odpowiedzi B1 albo osobno B2 liczba kompletnych porównań wyniosła 35 zamiast 36. Pięć testów z `tests/test_language_protocol.py` przeszło z filtrem `replay_costs or partial_or_failed or notation_probes or h6`.

**Rekomendacja dla R1b.** Dla nowych serii utrwalać wersję i odtwarzalny szablon jawnej instrukcji eksperymentu, wersję oceniającego i pierwotny wynik każdej próby. Zachować rozdział między zapisanym wywołaniem, poprawną odpowiedzią i ocenialnym zadaniem. Dla wcześniejszych prób jawnie oznaczać niezgodność wersji. R1a nie zmienia formatu zapisu.
