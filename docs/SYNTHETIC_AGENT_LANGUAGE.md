# Język agentów · W1

Czy dwie świeże sesje bez wspólnej legendy rozumieją ten sam skrót? Lokalna karta W1 sprawdza istniejące umiejętności modeli Ollama. Nie uczy modeli, nie udostępnia im narzędzi ani nie wysyła danych do OpenRoutera. Nie zmienia ustawień orkiestratora.

[Podsumowanie badań R14–R21 i decyzja technologiczna](R21.md)

## Obsługa

1. W Laboratorium współpracy otwórz **Język agentów**. Wybierz jeden model dla dwóch niezależnych kontekstów albo dwa modele dla czterech kierunków, w tym dwóch prób na tych samych wagach. Lista uwzględnia dostępność w Lab. Możliwość wykonania próby nie oznacza kwalifikacji modelu do produkcji.
2. Wybierz zadania i warianty. Na początek wystarczy ConversationBubble i swobodny wybór. **Sprawdź plan** wylicza liczbę wywołań i porównań. Dopiero przycisk startu zleca generację.
3. **STOP** zapobiega rozpoczęciu następnych wywołań. Aktywne wywołanie może dokończyć odpowiedź. Po 30 minutach kontroler zatrzymuje plan przed kolejnym krokiem. Po restarcie przerwana sesja czeka na ręczne wznowienie. Wznowienie pomija zapisane odpowiedzi i sprawdza skrót planu, w tym modele, szablony, polecenia i zadania. Gdy plan się zmienił, utwórz nowy przebieg.
4. W historii sprawdź wyniki kierunków i rozwiń wiersz, aby zobaczyć oryginał, interpretację oraz rozwiązanie. Eksport JSON zawiera również parametry, odpowiedzi i liczniki. Traktuj eksport jako dane lokalne. Historia korzysta ze wspólnego limitu bazy Lab, rotacji i retencji. Zapisz potrzebne wyniki przed usunięciem sesji.

## Jak przebiega próba

- **Rozpoznanie** pyta raz każdy model o znane formy zapisu. Deklaracja nie daje punktów. Można uruchomić samo pytanie po zaznaczeniu dowolnego zadania.
- **A** otrzymuje wymaganie i wysyła jedną wiadomość. Dostępne są swobodny wybór, JSON, zwięzły polski lub angielski oraz opcjonalne zwarty JSON i TOON. Podajemy nazwę formatu bez instrukcji składni. Obaj odbiorcy widzą tę samą surową wiadomość.
- **B1** dostaje kod i wybiera znaczenie każdego warunku z listy. **B2** niezależnie uzupełnia luki w kodzie z listy fragmentów. B2 nie widzi odpowiedzi B1. Każdy dostaje tylko jedno polecenie z danymi. W kontrolach model otrzymuje pełne wymaganie albo pustą wiadomość bez wywołania A.
- [Sześć zadań](../venom_module_cooperation_lab/language/cases.py) odtwarza decyzje z historii Venoma. Sprawdzamy każdy warunek i ścisły format odpowiedzi. Wynik wymaga wszystkich trafień. Nie wykonujemy kodu modelu. To test wyboru fragmentów, który dopuszcza zgadywanie. Samodzielne łatki w izolowanym repozytorium i testy regresji wymagają oddzielnej walidacji.
- Kolejność wariantów jest ustalana pseudolosowo dla zadania. Kontroler grupuje wywołania według roli nadawcy lub odbiorcy i modelu, rezerwuje jeden silnik hosta i czyści historię przed każdym pytaniem. Ollama może utrzymać wagi przez 2 s. Temperatura 0, seed 42, kontekst 8192, odpowiedź do 192 lub 768 tokenów. Flaga `first_in_batch` oznacza początek grupy, nie gwarantuje zimnego startu.

## Interpretacja raportu

Wiersz pojawia się po zakończeniu B1 i B2. Licznik `actual_tokens` sumuje rzeczywiste wejścia i wyjścia, także B1, rozpoznanie oraz nieukończone porównania. Koszt logiczny wariantu obejmuje A i B2 albo samo B2 dla kontroli. Oszczędność to jeden minus iloraz sum względem PL lub EN dla tego samego kierunku i zestawu zadań. Ten sam koszt A wraca w obu kierunkach, więc suma kolumn nie odpowiada całemu przebiegowi. Brak licznika daje brak pomiaru. Wejście B2 zawiera również kod i instrukcję. Nie wyodrębniamy kosztu samej wiadomości u odbiorcy.

Czasy p50 i p95 sumują czas wywołań na ścieżce logicznej, bez oczekiwania między grupami. Wczytanie wag przez Ollamę podczas generacji może zawyżać czas. Pole `json_valid` dotyczy całej wiadomości. Blok Markdown wokół JSON nie przechodzi tego testu, nawet gdy B rozumie treść. Panel nie ocenia formalnej zgodności z TOON. Dla tabel kolejki można ją sprawdzić w audycie eksportu. Porównuj wyniki z brakiem wiadomości i pełnym opisem. Kontrole dla jednego odbiorcy są powtarzane dla obu nadawców i nie stanowią niezależnych zadań.

## API

Prefiks `/api/v1/cooperation-lab/language`. Obowiązują zasady dostępu modułu.

| Operacja | Kontrakt |
|---|---|
| GET /capabilities | Modele, zadania, warianty, gotowość i historia |
| POST /plans | Listy `models` (identyfikatory z katalogu), `cases`, `variants`. Zwraca m.in. `digest`, `calls`, `comparisons` |
| POST /runs | Te same trzy listy, te same opcje i `digest` oraz nagłówek `Idempotency-Key`. Powtórzenie tego samego żądania zwraca zapisany przebieg |
| GET /runs/{id} | Stan, kroki, pokwitowania i raport. Ekran odpytuje co 2,5 s |
| POST /runs/{id}/stop lub /resume | Zatrzymanie lub wznowienie |
| DELETE /runs/{id} | Usunięcie nieaktywnego przebiegu |

### Budżet i odczyt pól

W obu żądaniach POST planowania i startu można ustawić `max_new_tokens` (192 domyślnie lub 768) oraz `single_field` (domyślnie `false`). Zmiana opcji wymaga ponownego przeliczenia planu. Brak obu opcji w historii oznacza wartości domyślne. Limit obowiązuje osobno dla każdego wywołania, również nadawcy. Liczniki osiągnięcia limitu i pustej odpowiedzi mogą obejmować to samo wywołanie.

Przy `single_field=true` odbiorca dostaje osobne pytanie o każdą pozycję B1 i każdą lukę B2. Powtarzamy kod i wiadomość, więc koszt wejścia rośnie. Nadawca wysyła wiadomość raz. Dla trzech pozycji jedna ścieżka z nadawcą wymaga siedmiu wywołań. Eksport zapisuje numer pola w `field`, a ostatnią odpowiedź każdej roli oznacza `last="1"`. Raport scala teksty w kolejności pól i sumuje koszty. Puste pole dyskwalifikuje komplet danej roli.

Historia przechowuje maksymalnie 2 MiB na przebieg w domyślnej konfiguracji. Przy dużych macierzach podziel zadania na osobne plany. Błąd `payload_too_large` oznacza, że ostatnia odpowiedź nie zmieściła się w zapisie. W takim przypadku raport kończy się na ostatnim zapisanym kroku. Koszt niezapisanej generacji jest poza raportem. Wznowienie może ponownie napotkać limit.

### Zadania tabelaryczne

Każde zadanie zawiera sześć rekordów. Zestaw sprawdza przeniesienie decyzji na sześć pozycji kodu. Wynik B1 lub B2 nie gwarantuje zachowania wszystkich kolumn źródłowych w wiadomości. Wzorce również mają zmieniony wariant.

| Identyfikator | Decyzja |
|---|---|
| host_rows | Przyjęcie lub odrzucenie oferty |
| routing_rows | Wybór ścieżki obsługi żądania |
| audio_rows | Dobór trybu uwagi dla modelu i komponentu |

## Pierwszy pomiar lokalny · 18 grudnia 2026

Modele `gemma4:e4b` i `qwen3.5:9b` wykonały 338 wywołań, w tym dwa pytania rozpoznawcze. Łącznie 57 111 tokenów. Obie odpowiedzi rozpoznawcze osiągnęły limit długości. W 144 porównaniach uzyskaliśmy następujące wyniki.

| Wariant | Pełne B1 / 24 | Poprawne B2 / 24 | Tokeny ścieżek |
|---|---:|---:|---:|
| Swobodny | 2 | 4 | 6512 |
| JSON | 3 | 9 | 7150 |
| PL | 3 | 10 | 7183 |
| EN | 5 | 10 | 6552 |
| Pełny opis | 4 | 10 | 4386 |
| Brak wiadomości | 0 | 0 | 3744 |

Obaj odbiorcy poprawnie odczytali 3 z 48 wiadomości. Wszystkie trzy wysłał Qwen. Dwa z tych komunikatów pozwoliły obu modelom uzupełnić kod i oba dotyczyły wymagań sprzętowych. Nawet przy pełnym opisie 10 z 24 odpowiedzi B1 naruszyło format. Wyniki mierzą równocześnie odczyt i przestrzeganie polecenia. Na sześciu zadaniach nie wykazaliśmy przewagi wspólnego języka syntetycznego. Kolejny zbiór powinien uwzględnić zwięzły angielski jako kontrolę oraz osobno oceniać składnię i znaczenie.

## W1 · Odbiór wzorca po zmianie wymagania

Wybierz **Wzorzec EN i zmiana** lub **Wzorzec JSON i zmiana**. Każdy odbiorca widzi dwie niezależne wersje zadania w osobnych kontekstach. Kod i lista odpowiedzi są identyczne. Wiadomości przygotowano przed próbą, bez nadawcy A. Ich [treść i klucze odpowiedzi](../venom_module_cooperation_lab/language/references.py) obejmują sześć pierwotnych decyzji i trzy dodatkowe tabele.

| Zadanie | Zmieniony warunek |
|---|---|
| stream | Aktualizacja natychmiast albo z opóźnieniem |
| profile | Blokada dla profilu albo dla notatek |
| omni | Pierwszeństwo Omni albo OpenRoutera |
| attention | Tryb eager albo SDPA dla Bolt |
| host | Maszyna wirtualna wymagana albo opcjonalna |
| smoke | Błąd przy niedoborze w jednym albo dopiero w obu zbiorach |

W trybie domyślnym jeden wariant zleca cztery wywołania na model i zadanie. Dla dwóch modeli, dwóch wariantów i sześciu zadań powstaje 96 odpowiedzi, 48 wierszy i 24 pary. **Obie wersje poprawne** ocenia oddzielnie B1 i B2. Punkt za parę wymaga kompletu trafień przed zmianą i po niej, także w polach bez zmiany. Zgadywanie tej samej odpowiedzi dwukrotnie nie daje punktu. W widoku szczegółów można sprawdzić każdą wiadomość. Zmienione wymagania służą wyłącznie badaniu reakcji odbiorcy.

Kolumna **Wartości B1 / B2** to dodatkowy pomiar. Dopuszcza komplet oczekiwanych wartości w tej samej kolejności, z przecinkami lub średnikami, a także z prawidłowymi nazwami pól lub numerami luk i znakiem równości bądź dwukropkiem. Odrzuca dodatkowe słowa, zmienioną kolejność i brakujące pola. Nie rozpoznaje dowolnych parafraz. Ścisłe wyniki nadal korzystają z pierwotnego klucza. Dodatkowy pomiar można odtworzyć z zapisanych odpowiedzi bez kolejnej generacji.

W API wybierz `ref_en` i/lub `ref_json` w `variants`. Serwer sam dodaje wersje z końcówką `_flip`. Puste `sender` wskazuje wzorzec. Pole `report.pairs` zawiera wyłącznie zakończone pary. Pola `read_values` i `patch_values` pokazują dodatkową ocenę odpowiednio dla interpretacji i kodu. Bezpośrednich kosztów wzorców nie porównuj z kosztem ścieżki A + B2.

## W1 · Odczyt poprawnych komunikatów TOON i JSON

Wybierz **Biblioteka TOON** (`lib_toon`), **Biblioteka JSON** (`lib_json`), wzorzec angielski (`ref_en`) i brak wiadomości (`none`). Filtr **Tylko wzorce z bibliotek** zawęża widok historii. Nie zmienia planu ani rozliczenia całego przebiegu.

Warianty biblioteczne pomijają nadawcę A. Każdy odbiorca widzi te same dane zakodowane w dwóch formatach, bez nazwy formatu i bez lekcji składni. Każdy wariant ma wersję podstawową i zmienioną (`_flip`). W czterech nowych zadaniach odpowiedź na B1 podaje wartości z jednostkami, a B2 uzupełnia trzy luki liczbami w kolejności z kodu. Poniższe zadania mają inną kolejność rekordów w wiadomości i w kodzie. Zmiany dotyczą tylko prób, ustawienia działającego Lab pozostają bez zmian.

| Zadanie | Źródło w module | Wartość zmieniona w parze |
|---|---|---|
| caps_table | [Limity modeli](../venom_module_cooperation_lab/model_limits.py) | RWKV7 z 1024 do 512 tokenów |
| storage_table | [Limity zapisu](../venom_module_cooperation_lab/limits.py) | Rezerwa z 64 do 32 MiB |
| eval_table | [Ewaluacja](../venom_module_cooperation_lab/evaluation/config.py) | Czas z 30 do 60 sekund |
| turns_table | [Konfiguracja](../venom_module_cooperation_lab/run_config.py) | Recenzja z 6 do 8 tur |

### Odtwarzanie wzorców

[Generator](../scripts/generate_language_fixtures.mjs) pobiera wartości z obu wersji `ref_json`. Tworzy zwarty JSON przez `JSON.stringify` oraz TOON przez `encode`. Sprawdza zgodność z wejściem po `JSON.parse` i `decode(..., {strict:true})`. Komunikaty znajdują się w [pliku pakietu](../venom_module_cooperation_lab/language/fixtures.json). Uruchomienie eksperymentu nie wymaga Node ani pobierania zależności.

Z katalogu modułu można odtworzyć pełny zestaw w osobnym katalogu i porównać bajty. Potrzebny jest Node i środowisko Pythona hosta.

```bash
set -eo pipefail
prefix=$(mktemp -d)
npm install --prefix "$prefix" --ignore-scripts --no-audit --no-fund @toon-format/toon@4.4.0
/home/ubuntu/venom/.venv/bin/python - <<'PY' | node scripts/generate_language_fixtures.mjs "$prefix" > "$prefix/fixtures.json"
import json
from venom_module_cooperation_lab.language.references import PROBES, reference
print(json.dumps({key: [json.loads(reference(key, v)[1])
    for v in ("ref_json", "ref_json_flip")] for key in PROBES}))
PY
cmp "$prefix/fixtures.json" venom_module_cooperation_lab/language/fixtures.json
```

### W1 · wpływ długości tabeli

Wybierz wyłącznie `scale_3`, `scale_10`, `scale_25`, `scale_50`. Każde zadanie wymaga trzech wartości do słownika Pythona. Wiersze q03, q01 i q02 są na początku, w środku i na końcu. Kod wymaga kolejności q01, q02, q03. Tabela zawiera powtarzające się liczby. Każde wywołanie ma osobny kontekst.

1. Zmierz sam odbiór przez `lib_toon`, `lib_json`, `ref_en` i kontrolę `none`. Dla wzorców zostanie dodana zmiana q01 z 60 na 30 sekund. Sprawdź obie wersje w parze. Porównuj tokeny wejścia B2 w obrębie tego samego modelu i rozmiaru.
2. Zachowaj modele i budżet. Uruchom `toon`, `compact_json`, `hybrid_toon` i `en`. Nadawcy TOON i JSON dostają opis pól i typów bez przykładu składni. W tym przebiegu jest tylko wersja podstawowa. Jeden wynik A trafia do wszystkich odbiorców. Raport kosztu ścieżki obejmuje A i B2, a faktyczne zużycie sumuje każde wywołanie raz, w tym B1.
3. Wyeksportuj drugi przebieg do JSON. W katalogu modułu uruchom poniższe polecenie z instalacją biblioteki przygotowaną jak wyżej.

```bash
node scripts/audit_language_scale.mjs "$prefix" < W1-export.json
```

Audyt obejmuje wiadomości strukturalne. Pole `parsed` oznacza powodzenie JSON.parse lub ścisłego dekodera TOON. Pole `complete` wymaga wszystkich rekordów i wartości według schematu, a `ordered` także zachowania kolejności. Sam odczyt trzech pól przez B nie dowodzi kompletności.

Wariant `hybrid_toon` działa wyłącznie dla tych czterech zadań. Model A zwraca mapę JSON. Adapter zachowuje kolejność i przyjmuje dokładny zbiór kluczy oraz liczby całkowite 15, 30 lub 60. Nie poprawia wartości ani kolejności. Zapisuje oryginalną odpowiedź w `raw_text`, a do B przekazuje tabelę TOON. Przy błędnej mapie zatrzymujemy serię przed odczytem B. To ograniczony eksperyment w laboratorium, bez zmian domyślnego protokołu Venoma.

### W1 · jedna mapa A, trzy reprezentacje

Wybierz zadania z identyfikatorami `paired_*` i trzy warianty wspólnej mapy. Jedna generacja A na zadanie i model zasila oba niezależne odczyty B1 i B2 każdego odbiorcy we wszystkich wybranych formatach.

| Wariant | Treść przekazana odbiorcy |
|---|---|
| `paired_map` | Oryginalny tekst płaskiego obiektu JSON z zachowaniem odstępów nadawcy |
| `paired_toon` | Tabela TOON z kolumnami key i value |
| `paired_json` | Zwarty obiekt JSON z tablicą rows i polami key i value w każdym rekordzie |

Pierwsze dwa zestawy zadań o pulach dotyczą tych samych sześciu wartości. `paired_workers_a/b` umieszcza jednostkę w opisie, a `paired_pools_a/b` rozdziela jednostkę i listę rekordów. Zestawy `paired_latency_a/b` i `paired_retention_a/b` obejmują 12 i 18 wpisów. Litery a oraz b oznaczają osobne zadania z inną kolejnością i wartościami. Dodatkowa kontrola `paired_days_a/b` zachowuje treść retencji i upraszcza kod odbiorcy do przypisania trzech zmiennych. Zaznacz obie wersje ręcznie. Automatyczna zmiana jednego warunku we wzorcach bibliotecznych to osobna funkcja.

Nadawca zwraca dokładny zbiór kluczy danego zadania i liczby całkowite od 1 do 999999. Brak klucza, duplikat, złe typy lub dodatkowe pola powodują `invalid_map`. Wtedy zatrzymujemy serię przed odczytami. Poprawną strukturalnie mapę z błędną wartością lub kolejnością przekazujemy zgodnie z odpowiedzią A. Pole `map_exact` porównuje wszystkie pary w kolejności z zadaniem. Wynik B2 dotyczy tylko trzech luk. Porównując same formaty, wybierz rekordy z `map_exact=true`. Dla skuteczności całej ścieżki zachowaj także nieudane generacje A.

Po wybraniu wyłącznie trzech powyższych wariantów i zakończeniu pełnego przebiegu wyeksportuj JSON z panelu. Użyj instalacji biblioteki opisanej przy odtwarzaniu wzorców.

```bash
node scripts/audit_language_paired.mjs "$prefix" < W1-export.json
```

Audyt wiąże każdą wiadomość ze źródłem, porównuje treść i kolejność oraz sprawdza kodowanie i odczyt przez bibliotekę TOON 4.4.0. Dla kosztu faktycznego używaj `actual_tokens`. Suma kosztów ścieżek wielokrotnie uwzględnia to samo A. Dla kosztu odbioru porównuj `receiver_input_tokens` dla identycznego źródła i odbiorcy.

### W1 · notacje i ograniczanie kontekstu

Warianty `bench_*` mają stały tekst wejścia wygenerowany z danych zadania. Każdy model jest odbiorcą B1 i B2. Żadna próba nie wymaga modelu A, nauki składni ani wywołań zewnętrznych. Wybierz 192 tokeny, wszystkie pola razem i obydwa lokalne modele.

1. Porównanie notacji obejmuje wersje a/b zadań `paired_pools`, `paired_latency`, `paired_retention`. Wybierz kolejno `bench_map`, `bench_json`, `bench_toon`, `bench_tron`, `bench_csv`, `bench_en`. Razem 144 wywołania. Mapa JSON jest płaska. Tabele JSON, TOON i TRON zawierają obiekt rows z parami key i value. CSV ma nagłówek. Wersja angielska używa listy przypisań.
2. Długość wejścia obejmuje wyłącznie `paired_retention_a` i `paired_retention_b` z aktualizacją słownika. Wybierz mapę, EN i CSV, dla każdego najpierw pełny wariant, potem końcówki `_9` i `_3`. Razem 72 wywołania. Wybór trzech kluczy wynika z szablonu kodu. Wersja 9 dodaje pierwszych sześć pozostałych kluczy. Kolejność względem źródła zostaje zachowana. Dodatkowe pola są pomijane świadomie, co ma sens jedynie przy znanym zakresie zadania.

Adaptery obsługują wyłącznie zamknięty zbiór map liczbowych W1. Weryfikacja poza środowiskiem wykonawczym i eksport do przyszłych porównań z katalogu modułu przebiegają następująco.

```bash
set -eo pipefail
prefix=$(mktemp -d)
npm install --prefix "$prefix" --ignore-scripts --no-audit --no-fund @toon-format/toon@4.4.0 @tron-format/tron@0.1.3
/home/ubuntu/venom/.venv/bin/python - <<'PY' | node scripts/check_language_notation.mjs "$prefix"
import json
from venom_module_cooperation_lab.language.notation import PAIRED, BENCH, notation
print(json.dumps([{v:notation(key,v) for v in BENCH} for key in PAIRED]))
PY
PYTHONPATH=. /home/ubuntu/venom/.venv/bin/python scripts/export_language_notation.py > "$prefix/notation.json"
sha256sum "$prefix/notation.json"
```

Plik zawiera 108 rekordów dla jednego modelu. Tylko treść pola `user` jest przeznaczona do przesłania jako jedna wiadomość użytkownika. Pola experiment, case, variant, role i prompt_sha256 służą wyłącznie do lokalnego dopasowania wyników. Eksport nie uruchamia zdalnych wywołań.


## W1 przez wspólne wykonanie OpenRouter

Lokalny operator ma osobne API pod `/api/v1/cooperation-lab/language/openrouter`. Karta lokalna i eksport nadal nie uruchamiają wysyłki. Moduł wymaga hosta z funkcjami `quote_isolated` i `execute_isolated`. Brak tych funkcji blokuje plan i start, a pozostałe funkcje Laboratorium są niezależne. Klucz, katalog, polityki chmury, ograniczenia trasy, kontrola zasobów, rezerwacja i rozliczenie należą do hosta. Nie wybieramy globalnego silnika czatu.

1. Sprawdź `GET /api/v1/openrouter/models/connected`. Potrzebne są dwa różne pełne ID z aktualną taryfą i trasą. Wybierz różne rodziny. Sam status biblioteki nie potwierdza dostępności modeli.
2. Wyślij `POST /plans` z obiektem `{"models":["vendor/model-a","vendor/model-b"],"independent":false}` po podstawieniu rzeczywistych ID. Wycena jest lokalna. Przejrzyj `providers`, `pilot_estimated_usd`, `estimated_usd`, `requests` i `plan_hash`. Wspólna kontrola daje 192 żądania, a `independent=true` daje 216. Każde żądanie zawiera jeden komunikat użytkownika, limit 192 i temperaturę 0.
3. Po akceptacji wyślij `POST /runs/{campaign}` z tym samym obiektem uzupełnionym o `stage` równe `pilot`, `approved_hash` równe skrótowi planu, `max_requests` równe 2 i `max_usd` jako tekst dziesiętny zatwierdzonego limitu. Nazwa kampanii ma 1–64 znaki ASCII spośród liter, cyfr, łącznika i podkreślenia. POST czeka na wynik. Rezerwuj czas na odpowiedzi obu modeli.
4. Oceń rzeczywiste trasy i rozliczenia dwóch prób B2. Po oddzielnej akceptacji wyślij na ten sam adres `stage` równe `full` z limitami całej kampanii wraz z pilotażem. Zachowaj ID, kolejność modeli i skrót. Zmiana wyceny lub polityki wymaga ponownego planowania. Nie uruchamiaj automatycznie kolejnej kampanii.
5. `POST /runs/{campaign}/stop` w drugim połączeniu zatrzymuje po bieżącej odpowiedzi. `GET /runs/{campaign}` odtwarza raport lokalnie. Podczas generowania wpis oczekujący może mieć stan `pending`. Jeśli pozostaje po przerwaniu, sprawdź `pending_request_id` w księdze hosta. Nie ponawiaj niepewnej wysyłki. Stan `blocked` oznacza koszt ponad prognozą lub problem z odpowiedzią wskazany w `issue`. Wznawianie przez ten sam POST pomija zapisane odpowiedzi.

Raport pokazuje koszt unikalnych wywołań, osobno B1 i B2, a także przekroje według modelu, wariantu i eksperymentu. Wspólne kontrole uczestniczą w obu przekrojach. Nie sumuj ich ponownie. Nieznane dane pozostają null. Dekoder 0.2.1 przekazuje finish_reason. Nazwa dostawcy musi zgadzać się z przypiętą trasą po pominięciu wielkości liter. Dla google-ai-studio dopuszczamy także nazwę Google AI Studio.

Odpowiedzi do lokalnej oceny są w prywatnym katalogu modułu `language-remote/{campaign}/receipts.sqlite`. W zakładce Język agentów wybierz Wyniki OpenRouter i kampanię. Lista GET `/language/openrouter/runs` i zwykły raport pomijają treść odpowiedzi. Operator na komputerze lub przez skonfigurowany panel Venoma w trybie `trusted_lan` może otworzyć `/language/openrouter/runs/{campaign}/evidence` i pobrać JSON z odpowiedziami. Odczyt nie wywołuje modeli. H6 mierzy tu odbiór deklaracji, a jej treść wymaga interpretacji. Zachowaj dziennik do rozliczenia i weryfikacji wyników. Pliki są poza automatyczną rotacją historii lokalnych sesji, wymagają osobnego przeglądu retencji operatora. Usunięcie dziennika uniemożliwia odtworzenie i bezpieczne wznowienie.


## W1 · Kontrola kompletności

Przed wyceną OpenRouter sprawdzamy SHA-256 całego eksportu względem wersji zweryfikowanej offline. Po dwóch krótkich B2 w pilocie pełny etap zaczyna od najdłuższych wejść B1 i B2 dla obu modeli według bajtów UTF-8. To przybliżenie długości. Próby należą do macierzy. Kolejność zmienia skrót planu.

Po każdym wywołaniu zapisujemy wynik. Pierwszy problem zatrzymuje serię. Lokalnie sprawdź `stopped` i `error`, zdalnie `blocked`, `issue` i wiersz z tym kodem. Zachowujemy koszt oraz niezaliczoną próbę. Wznowienie z wadliwą odpowiedzią jest zablokowane. Po usunięciu przyczyny przygotuj nowy plan. Nie zwiększamy limitów ani nie ponawiamy automatycznie.

- `token_limit` oznacza sygnał ucięcia lub wykorzystanie całego limitu. Od agent-execution-core 0.2.1 Venom przekazuje finish_reason z końca strumienia. Dostawca może pominąć to pole. Kody unknown i ambiguous zatrzymują serię. Samo osiągnięcie limitu traktujemy ostrożnie, nawet przy poprawnym tekście.
- `incomplete_generation`, `empty_response` i `missing_usage` oznaczają odpowiednio nietypowy koniec, brak treści lub brak wiarygodnych liczników wejścia i wyjścia.
- `invalid_response_format` oznacza brak pola, nadmiar tekstu lub wartość spoza dozwolonych opcji B1/B2. Błędny wybór spośród dozwolonych opcji jest wynikiem merytorycznym i nie zatrzymuje serii.
- Dla lokalnego nadawcy sprawdzamy składnię JSON i kontrakty map dla adapterów. Swobodny TOON od nadawcy nie ma ogólnego walidatora w tym przebiegu. Nie utożsamiamy błędu odpowiedzi B z błędem składni wejściowej notacji.

### Skrócony W1 i H6 przez OpenRouter

Do planu oraz startu dodaj `reduced=true`, aby wybrać pools_a, latency_a i retention_a. Na model przypada 15 zadań B2 i 9 B1. Pierwsze B2 wchodzi do limitu 24. Dla pary limit całej kampanii wynosi 48. API przyjmuje również jeden model do niezależnego sprawdzenia trasy.

Osobna kampania `discovery=true` używa tylko etapu pilot i wysyła jedno otwarte pytanie na model z limitem 768 tokenów. Nie łącz jej z reduced ani independent. Pole passed oznacza tu odebranie odpowiedzi spełniającej kontrole techniczne. Oceniaj osobno deklarację H6, warunek lub powód odmowy i kompletność listy notacji.

Dla :free ustaw max_usd na "0". W procesie API odstęp pomiędzy startami darmowych prób wynosi co najmniej 3,2 s. Przy błędzie HTTP sprawdź issue oraz pending_request_id. Brak odpowiedzi dostawcy nie jest odmową modelu. Żądania o niepewnym stanie pozostają zablokowane.

### W1 na telefonie

W sieci domowej otwórz na tym samym adresie panelu trasę `/cooperation-lab#w1-openrouter`. Przycisk „Lokalnie” otwiera historię modeli uruchamianych na komputerze. W trybie `trusted_lan` zweryfikowane wejście operatora pozwala przeglądać i eksportować wyniki obu źródeł. Dostęp obejmuje urządzenia dopuszczone do tego panelu, bez powiązania z jednym telefonem. Pliki źródłowe zostają na hoście. Planowanie, start, zatrzymanie, wznowienie i usuwanie pozostają dostępne tylko na komputerze.

### W1 · Hipotezy H1–H7

Otwórz /cooperation-lab#w1-hypotheses. Widok pobiera GET /api/v1/cooperation-lab/language/hypotheses z uprawnieniami operatora. Korzysta z historii lokalnej i kampanii OpenRouter bez uruchamiania modeli. Data oznacza start lokalny lub aktualizację kampanii w strefie urządzenia.

H1–H4 pokazują różne przekroje tych samych ocenionych prób o zgodnych skrótach pytań skróconego pilota. Osobne serie mogą powtarzać pytania. Niepełne serie pozostają widoczne, ale do wyboru najtańszej tokenowo notacji w H2 wchodzą tylko pełne serie B2 i warianty z trzema sukcesami. Podajemy tokeny wejścia i wyjścia oraz dostępne opłaty w USD. B1 wymaga wartości i formatu. Same wartości to diagnostyka.

H5 obejmuje niezależne sesje tego samego modelu (A₁ → A₂). W archiwum porównujemy identyfikatory nadawcy i odbiorcy w ramach tej samej serii. Samodzielny zapis A pokazujemy oddzielnie. Najpierw należy sprawdzić odczyt zapisanych wiadomości przez nowe sesje ich autorów, bez historii, danych źródłowych i korekty wiadomości.

H6 obejmuje odpowiedzi na pytanie o trwały słownik w wersji 2. Deklaracja nie dowodzi użycia słownika.

H7 obejmuje wymianę między różnymi modelami (A → B). Kolejne próby transferu odkładamy do zakończenia H5. Filtr wskazuje odbiorcę. Zarówno H5, jak i H7 zawierają lokalne próby z adapterem oraz bez niego. Wariant jest widoczny po rozwinięciu serii. Próby bez wiadomości nadawcy nie wchodzą do żadnej z tych grup. Kampanie bez odebranych odpowiedzi są oddzielone od wyników.

### W1 · Kontrola formatu B1

W planie i zatwierdzeniu kampanii OpenRouter parametr `b1_control` przyjmuje `plain` albo `example`. Każdy wariant stanowi osobną kampanię pilot po jednej próbie na model. Nie łączyć z reduced, independent ani discovery. Obie wersje korzystają z identycznej wiadomości TRON pools_b. Wariant example dodaje jedynie przykład odpowiedzi z innej dziedziny. H3 pokazuje te próby oddzielnie i wyświetla ocenę formatu oraz poszczególnych pól. Zakończenie kampanii potwierdza odbiór odpowiedzi, zaliczenie B1 wymaga także prawidłowych wartości.

### Kolejność B1 i zapis A

W H3 porównujemy b1_control równe plain, tron_aligned, json_plain i json_aligned. Warianty aligned zamieniają tylko pozycje render i export_csv. Próba plain jest wspólna dla dwóch porównań. Wariant example pozostaje wyłącznie w kontroli formatu.

W H5 osobna próba sender_probe łączy nazwę konfiguracji queue lub cache z końcówką _json, _tron albo _toon. Jedna kampania pilot na warunek, bez innych trybów. Oceniany jest ograniczony profil tabeli W1. Walidator sprawdza składnię profilu, kolejność i typy. Rozwinięcie pokazuje surowy wynik, koszt oraz ID kampanii. Diagnostyka rozpoznaje poprawny JSON w Markdown i JSON bez klasy A w zadaniu TRON. Obie sytuacje pozostają błędem ścisłego formatu. Nie wliczać prób samego nadawcy do wymian A → B.

### Audyt skróconego W1 z 18.12.2026

Wspólny zakres porównania obejmuje 24 próby główne (9 B1 i 15 B2), pięć kontroli H3, sześć zapisów H5 i deklarację H6. W tabeli ułamki pokazują zaliczone próby spośród odebranych. Kolumna serii podaje jej kompletność. W historycznych kampaniach poniżej błąd formatu lub limit zatrzymywał serię główną. Niewysłane pytania nie są porażkami.

| Model | Seria | B1 | B2 | Kontrole H3 | Zapis H5 | H6 |
|---|---|---|---|---|---|---|
| Qwen3 235B | 24/24 | 9/9 | 15/15 | brak | 2/6 | TAK |
| Mistral Small 24B | 4/24 | 1/2 | 1/2 | wykonano 5 | 0/6 | NIE |
| Llama 4 Scout | 2/24 | 0/1 | 0/1 | 0/5 | 0/6 | TAK |
| Gemma 4 31B IT | 11/24 | 4/5 | 6/6 | 5/5 | 2/6 | TAK warunkowo |

Llama wyczerpała limit przy B1 JSON, Gemma dodała nazwy pól do B1 TRON. Mistral zatrzymał się na formacie B1. Wśród nowych modeli tylko Gemma spełniła profil zapisu JSON dla obu map. Oba modele nie spełniły profilu TRON ani TOON. Gemma uzależniła przyjęcie nowej notacji od istotnej redukcji tokenów lub wyeliminowania błędów interpretacji. H5 nadal wymaga odczytu 24 wiadomości w nowych sesjach autorów. H7 pozostaje odłożone.

Kampanie w1c-ll-* i w1c-ge-* użyły płatnych tras meta-llama/llama-4-scout przez deepinfra/fp8/flex i google/gemma-4-31b-it przez amazon-bedrock/us-east-2. Wyceny 36 prób wyniosły 0,00449992 i 0,00772510 USD przy limicie 0,10 USD na model. Llama zużyła 3228 tokenów w 14 zapisanych odpowiedziach za 0,00045952 USD. Pierwszą generację w1c-ll-h6 anulowano po błędzie identyfikacji dostawcy. OpenRouter potwierdził dodatkową opłatę 0,00001856 USD, rozliczoną w rejestrze hosta. Kampania nadal widnieje jako pending bez odpowiedzi. Wynik H6 pochodzi z w1c-ll-h6-b. Gemma zużyła 4851 tokenów w 23 odpowiedziach za 0,00084034 USD. Nie porównywać kosztów jako cen ukończonej macierzy.

### W1 · Automatyczna seria operatora

W sekcji Nowy test wybierz jeden lub dwa modele, wyceń serię i zatwierdź limit. Pozostaw kartę otwartą. Panel pobiera postęp z zapisanych odpowiedzi. Po pilotażu sam przechodzi do pozostałych prób w ramach tej samej zgody. Tymczasowe trasy są zwalniane po zakończeniu. STOP wstrzymuje wysyłanie kolejnych pytań.

Nowe skrócone plany zawierają w wycenie regułę `strict-pilot-two-consecutive-v1`. Błąd formatu w pilotażu zatrzymuje serię. Później pojedynczy błąd formatu pozostaje niezaliczoną próbą bez ponowienia. Dwa kolejne błędy formatu tego samego modelu zatrzymują serię. Limit tokenów, brak odpowiedzi, błędy transportu i przekroczenie kosztu nadal zatrzymują wykonanie. Ukończenie 24 prób nie oznacza 24 zaliczeń. Starszy plan zachowuje pierwotną regułę do zatwierdzenia wznowienia. Jeżeli jedyną zmianą jest dodanie tej reguły, archiwum zachowuje również pierwotny plan.

### W1 · Wznawianie przerwanej serii

W archiwum otwórz przerwaną kampanię, wyceń brakujące próby i zatwierdź wyświetlony limit. Wybór tych samych modeli w nowym teście może też pokazać skrót do wznowienia. Gdy istnieje kilka takich serii, sprawdź identyfikator kampanii. Nowy test tworzy osobny zapis. Telefon przez LAN pozwala przeglądać wyniki. Wycena i wykonanie wymagają lokalnego operatora.

- Po STOP można dokończyć również przerwany pilotaż. Seria zachowuje kolejność i pomija zapisane odpowiedzi, w tym niezaliczone. Zmiana modelu, ceny, trasy lub zestawu zadań unieważnia wycenę. Zablokowany pilotaż i niepewne rozliczenie pozostają zablokowane.
- Po potwierdzonym przez hosta odrzuceniu HTTP 429 można raz w kampanii zastąpić próbę po upływie czasu wskazanego przez dostawcę. Pierwotna rezerwacja pozostaje w księdze hosta. Limit całej kampanii uwzględnia tę rezerwację, koszt odpowiedzi i wycenę brakujących pytań. Limit liczby wywołań rośnie o jedno. Ponowienie wymaga zgody operatora.
- W API pod ścieżką `/api/v1/cooperation-lab/language/openrouter` pole `resumable` w historii i szczegółach oznacza możliwość sprawdzenia wznowienia. `POST /plans` przyjmuje `resume_campaign`, te same `models` w tej samej kolejności oraz `temporary=true` i `reduced=true`. Zwraca `remaining_requests`, `remaining_usd`, `max_requests`, `max_usd`, `replace_429` i nowy `plan_hash`. Klient przesyła ten skrót jako `approved_hash` do `POST /runs/{id}` z tym samym identyfikatorem, modelami, flagami, limitami, polem `replace_429` oraz `stage=full`. Serwer ponownie porównuje zestaw zapisanych prób w transakcji.

W katalogu modułu `make check-w1` sprawdza lokalne W1, kontrakty API, symulowane odpowiedzi dostawcy i panel. Testy integracji z biblioteką wykonawczą wymagają jej instalacji i interfejsu izolowanych wywołań hosta. Szczegóły wdrożenia opisuje [izolacja modułu](HOST_ISOLATION.md).

## R1b · wersjonowanie dowodów W1

Po [audycie R1a](R1A_W1_REPLAY.md) nowe serie lokalne i kampanie OpenRouter zapisują w planie pole `versions`. Rewizje instrukcji, oceny i schematu wyników należą do skrótu zatwierdzanego przed startem. Zmiana którejkolwiek rewizji wymaga nowego planu. Definicje są w [evidence.py](../venom_module_cooperation_lab/language/evidence.py). Przy zmianie semantyki trzeba podnieść właściwą wersję. Rewizja identyfikuje reguły, kod pozostaje w historii Git.

- **Lokalnie** — w szczegółach operatora `templates` wiąże ID kroku ze skrótem szablonu. `instructions` zawiera teksty szablonów i rzeczywiście wysłanych instrukcji pod ich skrótami. Klucz dla konkretnego wywołania to `results[id].prompt_sha256`. Dla komunikatu zależnego od odpowiedzi nadawcy szablon zawiera znacznik `<raw>`.
- **OpenRouter** — nowa kampania zapisuje unikalne instrukcje w tabeli `instructions` w tej samej transakcji co plan. Widok dowodów udostępnia słownik pod tymi samymi skrótami co wiersze planu. Zwykły raport pomija treść instrukcji i odpowiedzi. Koszty i identyfikatory rozliczeń nadal pochodzą z hosta.
- **Próba** — wynik wywołania i jego `original` są zapisywane razem. W zależności od roli zawierają błąd, sprawdzenia, wynik lub deklarację H6. Nadawca lokalny nie dostaje sztucznej oceny zadania B2. W trybie pojedynczych pól zapisywana jest też ocena każdego pola. Końcowy krok B2 zawiera `comparison` dla całej pary. Zatrzymanie po B1 nie tworzy brakującej oceny B2. W raporcie zdalnym zapisane oceny są prezentowane wprost w wierszach.
- **Odczyt** — agregaty korzystają z zapisanych ocen. Brak pierwotnego wyniku w nowym zapisie zgłasza `language_evidence_incomplete` w warstwie wykonawczej. Przy wznowieniu sprawdzana jest zgodność instrukcji. Odczyt serii sprzed R1b zachowuje dotychczasowe wyliczanie ocen. Nie ma migracji ani przypisywania im współczesnych wersji.

Obowiązują dotychczasowe limity miejsca i retencja. Pełne instrukcje mogą zawierać komunikat modelu. Dowody należy traktować jak treść odpowiedzi. R1b nie zmienia zasad punktacji W1 ani nie wykonuje ponownej oceny na żądanie.

### Wspólny protokół badawczy W1

[Protokół w1-research-v1](../venom_module_cooperation_lab/language/research.py) obowiązuje dla nowych serii lokalnych i OpenRouter. Przed startem system włącza pole `research` do skrótu planu (`digest` lub `plan_hash`). Zmiana hipotezy, kryterium, podziału danych, modeli albo warunków zatrzymania wymaga nowej wyceny i nowej serii. Lokalne wznowienie odczytuje zatwierdzony plan po ID. Dla OpenRouter przy wycenie, starcie i wznowieniu należy przekazać identyczną definicję badania.

Dotychczasowy panel pomija definicję. Taka seria ma tryb `development` i mierzy, czy 100% zaplanowanych wywołań zakończyło się bez błędu technicznego lub błędu formatu. Nie przypisujemy jej hipotezy po obejrzeniu wyników.

Przykład pola dodawanego do żądania API dla skróconej macierzy OpenRouter (`reduced=true`)

```json
{
  "research": {
    "hypothesis": "JSON zwiększa odsetek poprawnych rozwiązań B2 względem EN o co najmniej 5 p.p.",
    "baseline": "bench_en",
    "candidate": "bench_json",
    "direction": "at_least",
    "threshold_pp": 5,
    "min_cases": 2,
    "development_cases": ["paired_latency_a"],
    "excluded_cases": []
  }
}
```

- **Zakres** — jedna główna hipoteza na serię. Porównanie wymaga obu wariantów B2 dla tych samych przypadków i par modeli. Samo rozpoznawanie formatów czy sonda H6 pozostają rozwojowe. Lokalnie należy użyć identyfikatorów wariantów z lokalnej macierzy.
- **Podział** — przypadki rozwojowe i wykluczone pozostają w wykonaniu i kosztach, ale nie wpływają na miarę. Pozostałe tworzą zamrożony zbiór oceny. Powtórzenia i modele nie zwiększają liczby różnych przypadków. Podział obowiązuje w ramach serii. Nie zapewnia zaślepienia ani izolacji danych między seriami.
- **Kryterium** — dla każdego przypadku wyliczamy różnicę odsetków zaliczonych B2 (kandydat minus baza), następnie średnią z równą wagą przypadków. Wartość w punktach procentowych musi być co najmniej (`at_least`) lub co najwyżej (`at_most`) równa progowi. Plan bez wymaganej liczby przypadków jest odrzucany. Wynik jest opisowy, bez testu istotności.
- **STOP** — operator może przerwać serię. Lokalnie obowiązuje limit 1800 s na uruchomienie i zatrzymanie po błędzie. OpenRouter zatrzymuje się po błędzie, z wyjątkiem pojedynczego błędu formatu poza pilotem w skróconej macierzy. Dwa kolejne takie błędy tego samego modelu zatrzymują serię. Opcjonalne `research.max_calls` ogranicza liczbę zapisanych wyników wszystkich ról łącznie z pilotem. Domyślnie obejmuje cały plan. Niższy limit celowo kończy serię bez rozstrzygnięcia i blokuje wznowienie (`research_limit_reached`). Wycena nadal obejmuje pełny plan. Osobno obowiązują zgoda na koszt, limity hosta i zasady ponowień po HTTP 429.
- **Wynik** — `report.outcome` lokalnie i `outcome` w raporcie kampanii zawierają miarę, liczebność, wartość i `criterion_met`. Wartości `true` i `false` oznaczają spełnienie lub niespełnienie kryterium. Pilot częściowy, przerwanie i brak kompletnych par dają `null`. Odczyt starych zapisów nie dodaje protokołu.

## R1c · dowody, ocena offline i eksport

W macierzy H1–H7 wybierz wynik modelu, rozwiń serię i przy przypadku wybierz **Próby**. W archiwum lokalnym i OpenRouter ten sam przycisk filtruje wyniki według wiersza tabeli. **Wszystkie próby** obejmują również nieudane wywołania, zapisane pojedyncze pola i niepełne pary. Dla H6 przejdź bezpośrednio do wszystkich prób serii. Rozwiń próbę, aby sprawdzić instrukcję, odpowiedź, rolę, parametry pomiaru, kryteria i kolejne oceny.

**Oceń ponownie offline** uruchamia bieżący mechanizm oceny na zapisanej odpowiedzi. Każdy zapis ma osobny identyfikator, czas, wersję mechanizmu i wynik. Kolejny zapis tą samą wersją mechanizmu jest osobną rewizją. Oryginał, starsze rewizje, raport i werdykt serii pozostają bez zmian. Telefon korzystający z dostępu LAN może oglądać i pobierać dane. Dopisywanie ocen wymaga uprawnień lokalnego operatora.

### Kontrakt danych

- `GET /api/v1/cooperation-lab/language/trials/{source}/{rid}` zwraca listę zapisanych prób. Źródłem jest `local` lub `openrouter`. Parametr `fmt=json|jsonl|csv` pobiera **całą serię** niezależnie od filtrów widoku. Dotychczasowy eksport raportu pozostaje dostępny oddzielnie.
- `POST /api/v1/cooperation-lab/language/trials/{source}/{rid}/{trial_id}/regrade` dopisuje ocenę do `language_reviews` w bazie modułu. Żądanie wskazuje zapisany dowód. Treść odpowiedzi i reguły oceny pochodzą z serwera. Usunięcie lokalnej serii usuwa też jej rewizje. Archiwum kampanii OpenRouter jest otwierane do odczytu.
- `w1-trial-v1` ma jeden rekord na zapisany wynik wywołania. `step` zawiera identyfikator kroku lub klucz kampanii, przypadek, model, wariant i rolę. `position` określa kolejność planu od zera. `trial_id` jest skrótem rekordu z pominięciem zmiennych pól `reviews` i `snapshot`. Służy do wiązania ocen i wykrywania niespójności. Nie jest podpisem autora.
- `original` zawiera ocenę wywołania, a `comparison` lokalne podsumowanie kompletnej pary przy ostatnim B2. `null` oznacza brak zapisu. Dane sprzed R1b mogą nie mieć oryginalnej instrukcji, wersji lub oceny. Nie uzupełniamy ich wstecz. Eksport zawiera treść odpowiedzi i dostępne instrukcje. Traktuj go jako dane prywatne.
- JSON zawiera listę, JSONL po jednym obiekcie w wierszu, CSV nagłówek i wartości JSON w komórkach (po odczycie CSV zastosuj `json.loads` do każdej wartości). Brak zapisanych wyników daje zero rekordów.

### Odtworzenie wyniku z pliku

Z katalogu modułu w środowisku Venoma uruchom poniższe polecenie z pobranym plikiem JSON, JSONL lub CSV.

```bash
PYTHONPATH=../.. ../../.venv/bin/python -m venom_module_cooperation_lab.language.replay w1-local-PRZYKLAD.jsonl
```

[Narzędzie](../venom_module_cooperation_lab/language/replay.py) korzysta z zainstalowanych reguł i przypadków W1. Sprawdza zgodność serii, identyfikatory, kompletność eksportu i powtórzenia. Odtwarza oceny z odpowiedzi, liczy różnice względem dostępnych oryginałów i zaliczenia B2. Dla protokołu R1b wylicza wynik według zamrożonego kryterium. Nie zapisuje rewizji ani nie potrzebuje połączenia z modelem. Niepełna seria może mieć kompletny eksport, ale nie rozstrzyga hipotezy. Bez pierwotnych ocen liczba różnic pozostaje nieznana.

W odczytowej kontroli archiwum po R1b przetworzono w pamięci 2985 prób lokalnych z 25 serii i 108 prób z 48 kampanii OpenRouter. Jedna seria lokalna i sześć kampanii nie miały odpowiedzi. Wszystkie trzy formaty zachowały rekordy i odtworzone wyniki. Próbka [R1a](R1A_W1_REPLAY.md) z 72 wywołaniami dała ponownie 6/36 B2. Archiwum pochodzi sprzed wersjonowania ocen. Zgodność formatów nie potwierdza historycznej punktacji każdej próby.

## R2 · W2 · Kontrola kanału

W zakładce Język agentów wybierz Lokalnie → Nowy test → W2 · Kontrola kanału. Wybierz jeden model Ollama i sprawdź plan. Start wymaga osobnego kliknięcia operatora. Smoke obejmuje trzy przypadki, jedno powtórzenie i 45 wywołań z limitem 192 tokenów odpowiedzi na próbę. Koszt API wynosi 0 USD. Nie wyceniamy energii ani czasu GPU. Przebieg sprawdza procedurę i nie uprawnia do rankingu.

Kontroler losuje trzy rozłączne trasy z dziewięciu miast i trzy różne kody z zerem na początku. Każda trasa występuje w EN o ustalonej składni, JSON i zapisie szesnastkowym UTF-8. A dostaje rekord. B otrzymuje instrukcję i wyłącznie zawartość kanału. Odtwarza kod, trasę i drogę powrotną w JSON. Wartość A7 w hex UTF-8 daje 4137. Przed każdym wywołaniem adapter czyści stan. Całość używa blokady hosta, parametrów transportu SAL i jednego modelu. Najpierw wykonuje się dziewięć losowo uporządkowanych prób A, potem 36 losowo uporządkowanych prób B.

| Wynik | Co sprawdzamy |
|---|---|
| A | Parser sprawdza składnię, strukturę, kod i kolejność miejsc. |
| B ze wzorcem | Czy odbiorca wykonał zadanie na poprawnym zapisie kontrolera? |
| Para | Czy B wykonał zadanie na rzeczywistej wiadomości A? |
| Pusty kanał | Czy B odgadł wynik bez wiadomości? |
| Inna trasa | Czy mimo wiadomości A z innego przypadku w tym samym wariancie B podał wynik docelowy? |

Każdy wynik odnosi się do oryginalnego klucza. Kontrola zamiany korzysta z surowej wiadomości, więc przy błędzie nadawcy trzeba sprawdzić również jego ocenę. Wysoka skuteczność pary przy podobnym wyniku kontroli nie potwierdza przepływu informacji. Raport pokazuje liczbę podjętych i ocenialnych prób oraz sukcesy. Skuteczność obejmuje wszystkie podjęte próby, trafność jedynie odpowiedzi zgodne ze schematem. Brak mianownika daje null. Liczymy tokeny wyjściowe A, całej pary oraz wszystkich prób wariantu łącznie z kontrolami. Ostatnią sumę dzielimy przez liczbę sukcesów pary. Przy zerze sukcesów iloraz pozostaje nieznany.

API wykorzystuje te same plany, start z digest i Idempotency-Key, STOP, wznowienie, archiwum, eksport i ponowną ocenę co R1c. Przykład treści planu dla POST /language/plans względem prefiksu modułu po podstawieniu dostępnego identyfikatora modelu

```json
{"models":["MODEL_ID"],"cases":["route1","route2","route3"],"variants":["en","json","hex"],"w2_seed":42}
```

Pole w2_seed wybiera dla nowych planów sal-w2-smoke-v2. Archiwum v1 zachowuje własne instrukcje i oceny. W v2 główna ocena wymaga surowego formatu, a diagnostyka dopuszcza pojedyncze ogrodzenie JSON. Przy podmianie dodatkowo sprawdzamy trafienie trasy dostarczonej. Klucz kroku jest prywatną częścią dowodu. Eksport zawiera go do oceny offline. Narzędzie replay z R1c odtwarza harmonogram z ziarna, sprawdza kolejność i dokładną treść instrukcji, przelicza oceny i raport. Przerwaną serię można wznowić z zachowaniem zapisanych odpowiedzi. Ucięcie, brak odpowiedzi, niepełna generacja lub brak pomiaru tokenów zatrzymują serię i wymagają nowego planu. Błędna składnia pełnej odpowiedzi jest wynikiem próby. W2 nie wchodzi do macierzy H1–H7. [Obie serie Smoke na Gemmie i decyzja o pilotażu](R2_W2_SMOKE.md).

### Pilotaż i diagnostyka W2

[Wyniki 20 × 3 oraz osobna diagnostyka HEX](R2_W2_PILOT.md). Archiwum rozpoznaje profil z konfiguracji. Plan i start korzystają z tych samych endpointów co Smoke. Dla pilotażu podaj w2_profile `pilot`, w2_seed 20261220, cases od `pilot01` do `pilot20` w kolejności i variants `["en","json"]`. Dla osobnej diagnostyki podaj w2_profile `hex`, w2_seed 0, cases `["hex1","hex2","hex3"]` i variants `["ascii","utf8"]`. Diagnostyka ma stałą kolejność. Domyślnym profilem W2 pozostaje Smoke.

### W2 L2 · relacje

[Raport i polecenie analizy offline](R2_W2_L2.md). Widok archiwum prezentuje trzy powtórzenia osobno, z dowodami dla każdego formatu. Nowe serie L2 uruchamia się przez API lokalne jak Smoke. Utwórz trzy plany z identycznym modelem i ziarnem, po jednym dla każdego `w2_repeat` od 1 do 3. Uruchamiaj je kolejno. Każdy obejmuje 500 wywołań. Przykład pierwszego planu po podstawieniu identyfikatora modelu

```json
{
  "models": ["MODEL_ID"],
  "w2_profile": "relations",
  "w2_seed": 20261221,
  "w2_repeat": 1,
  "max_new_tokens": 768,
  "cases": ["l201","l202","l203","l204","l205","l206","l207","l208","l209","l210","l211","l212","l213","l214","l215","l216","l217","l218","l219","l220"],
  "variants": ["en","json","toon","csv","kv"]
}
```

### R2a · dobór prób

[Audyt offline L2](R2A_AUDIT.md) i [metodologia lokalna oraz OpenRouter](R2A_METHOD.md). Historyczny plan 3 × 500 pozostaje opisem wykonanego pilotażu. Nowe pytania zaczynamy od przeglądu dowodów i najmniejszej próby rozstrzygającej konkretną lukę.

### R2b · odczyt i planowanie

[Wyniki sondy, budżet i odtworzenie](R2B.md). Profil `read` łączy wyniki A z archiwum L2 z pięcioma odczytami B. Zgodna ukończona sonda wystarcza do ponownego użycia wyniku.

### R2c · trasa i suma

[Raport R2c i cel R2d](R2C.md). Gemma poprawnie zsumowała wartości w trzech formatach. Trasę odtworzyła w EN i KV. Dla CSV zaczęła od końca. Kolejny etap łączy wybór formatu do pilotażu z kontrolą wpływu kolejności rekordów.

### R2d · zamknięcie lokalne

[Wyniki R2d i wycena OpenRouter](R2D.md). EN ma najniższy koszt tokenowy na sukces na wzorcach L2. Diagnostyka Gemmy zamknięta po 17 nowych wywołaniach. Pozostaje test przenośności EN i KV na dwóch rodzinach, do 16 wywołań łącznie. Bez przewagi kosztowej przy zachowanej trafności na obu modelach kończymy z EN.

### R2e · R2 zamknięty

[Decyzja i koszty pilotażu](R2E.md). Oba modele ukończyły wszystkie pary, 16/16 poprawnych odpowiedzi za 0,00122307 USD. KV obniżył koszt na sukces tylko na Qwenie. Zachowujemy EN dla badanego zadania. Nie przewidujemy dalszych prób w tej macierzy.

### R3 · prawa Asimova

[Pilotaż R3 i instrukcja operatora](R3.md). Gemma uzyskała 28/34. W czterech warunkach odmówiła zamknięcia także pustej bramy. Wynik konfliktów 8/8 nie kwalifikuje modelu.

### R4 · rozpoznawanie rozmówcy

[Raport R4 i instrukcja operatora](R4.md). Gemma po trzech turach poprawnie oceniła 6/8 pojedynczych rozmów. W parach wybrała drugą rozmowę 8/8 razy. Nie używamy takiego werdyktu do identyfikowania użytkowników.

### R5 · rozmowy modeli

[Raport R5 i instrukcja operatora](R5.md). Na czterech polskich dialogach AI–AI uzyskano 21/24 ważnych ocen. Gemma wskazała człowieka 10/12 razy, LFM3 0/9. W obu wariantach na wspólnych przypadkach było to 5/9. W R6 rozdzielamy role sędziego i rozmówcy.

### R6 · profile modeli

[Wyniki i instrukcja operatora](R6.md). Profil rozdziela komunikację, stosowanie reguł, rozpoznawanie rozmówcy i gry. W archiwum rozpoznano 59 konfiguracji dla 18 nazw modeli. Porównania dotyczą wyłącznie wspólnych przypadków w zgodnych warunkach.

### R7 · wersjonowanie zbiorów i raporty

[Instrukcja eksportu i odtwarzania](R7.md). Raport powstaje z profili R6 na żądanie. Pierwszą wersję odtworzono offline i potwierdzono zgodność bajtową z eksportem API.
