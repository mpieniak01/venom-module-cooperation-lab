# Odtwarzanie obserwacji Ridera z Looną lub Xiaomi

Wersja 1 działa offline. Funkcje w `venom_module_cooperation_lab.perception`
przyjmują metadane. Nie otwierają kamer, nie wykonują inferencji i nie sterują
robotami. [Testy z syntetycznymi epizodami](../tests/test_perception.py) zawierają
przykłady wywołań i dane obu źródeł. Z katalogu modułu uruchom je poleceniem

```sh
ENV_FILE=/dev/null PYTHONPATH=../..:. ../../.venv/bin/python -m pytest -q tests/test_perception.py
```

## Wymiana danych

Jeden rekord JSON na wiersz. Ten przykład surowej obserwacji można przekazać do
`ObservationV1.model_validate_json(line)`. Dla słownika użyj `model_validate`.

```json
{"version":1,"episode_id":"e1","source":"loona","session_id":"s","epoch":"g1","pipeline_revision":"1","frame_id":"f1","origin_id":"img1","sequence":1,"clock":"host_monotonic","time_kind":"publication","source_ms":1080,"age_floor_ms":20,"received_ms":1100,"exposure":null,"quality":"unknown","profile":null,"model_version":null,"calibration_id":null,"track_id":null,"zone":null,"features":{}}
```

`origin_id` identyfikuje oryginalny obraz także po przekodowaniu. Identyfikatory
muszą być nieprzezroczyste dla polityki. Do `features` trafiają wyłącznie cechy
obrazu. `source_ms` ma własną domenę zegara. Czas publikacji nie wyznacza
chwili ekspozycji. Po kalibracji przykładowe `exposure` ma postać
`{"min_ms":1050,"max_ms":1070,"method":"optical","uncertainty_ms":10}`.
Granice w zegarze hosta uwzględniają niepewność. Dolna granica wieku przy
odbiorze musi być zgodna z tym przedziałem.

## Wybór kamery pomocniczej

W jednym badaniu wybierz jedną parę. W `RequestV1.streams` zarejestruj
`rider` oraz `loona` lub `xiaomi`. W `Episode` podaj tablice tych samych nazw.
Przy awarii wybranej kamery podaj jej pustą tablicę. Pomiń klucz drugiej
kamery pomocniczej. `request.partner` i `comparison.partner` wskazują wybraną
kamerę. Zmiana partnera wymaga osobnej serii i osobnego podsumowania.

Dla Xiaomi eksportuj `source="xiaomi"`, `clock="host_monotonic"` oraz
`time_kind="publication"`. Publikacja musi nastąpić najpóźniej przy odbiorze.
Przy znanej ekspozycji wymagane jest `exposure.max_ms <= source_ms <= received_ms`.
Zastosuj własne sesje, rewizje, kalibracje i
identyfikatory Xiaomi. `Evidence.source` zachowuje nazwę kamery. W każdym
`timeline[].visible` wpisuj jedynie źródła z tej pary, każde najwyżej raz.
Ocena odrzuca obce etykiety, a odtwarzanie ignoruje niepowiązane klatki.

## Reguły oceny v1

1. `replay.replay(request, strategy, observations, policy)` przyjmuje jedno
   `RequestV1` i świeżą funkcję polityki dla każdego epizodu i wariantu.
   Polityka dostaje `(now_ms, None)` przy utracie, potem pojedynczy widok
   `Evidence` według czasu odbioru. Widzi wyłącznie dopuszczone strumienie.
   Przy jednakowym czasie odbioru kolejność określa krotka (źródło, numer
   klatki, identyfikator klatki). Kamera pomocnicza jest przed Riderem. Powtórki, starsze
   numery, inne sesje, epoki i rewizje są pomijane.
2. Polityka zwraca `DecisionV1` z chwilą zakończenia i przyrostem symulowanego
   kosztu albo `None` przy braku odpowiedzi. Wolno wysłać jedno `ASK`.
   `max_frames` liczy wszystkie przekazane obrazy. `max_cost` obejmuje też
   oczekiwanie i pytanie, jeśli polityka zgłosiła ich koszt. Decyzja o koszcie
   zerowym może zapaść po osiągnięciu limitu kosztu. Przekroczenie limitu
   odrzuca odpowiedź, a próba przekazania kolejnego obrazu ponad limit klatek
   kończy epizod. Wywołanie początkowe z `None` nie zużywa klatki. Termin jest włącznie,
   anulowanie od `cancelled_ms` włącznie. Pierwsze `CONFIRM` lub `ABSTAIN`
   kończy epizod. Brak wyniku pozostaje odrębnym zdarzeniem.
3. Wyłącznie `scoring.score(trace, truth)` korzysta z prywatnego `GroundTruthV1`.
   Kolejne etykiety `timeline` obowiązują od `from_ms` do następnej zmiany.
   `identity_by_origin` przypisuje faktyczną instancję kandydatowi z obrazu.
   `substitution` oznacza przedział podmiany, w którym wskazanie może należeć
   do sobowtóra. Nowy dowód po podmianie wymaga osobnego przedziału.
4. Odzyskanie wymaga zgodności instancji, strefy i każdego przywołanego obrazu.
   Liczy się dobry, skalibrowany, widoczny dowód z tego samego przedziału
   etykiety aż do decyzji, bez podmiany. Wiek przy decyzji mierzymy od
   najwcześniejszej możliwej ekspozycji po utracie. Brak identyfikacji obrazu
   lub nieznany czas wykluczają zaliczenie trafnego zgadywania. Czasy ostatniej
   potwierdzonej obserwacji Ridera i zespołu liczymy osobno na podstawie
   przywołanych dowodów. Puste pole oznacza brak takiej obserwacji.
5. `scoring.summarize(truths, strategies, traces)` wymaga dokładnie jednego
   wyniku na każdą parę epizodu i strategii. Odsetek odzyskań dotyczy epizodów
   z widocznym, rozstrzygalnym celem poza podmianą w oknie próby. Precyzja dzieli odzyskania przez
   wszystkie przyjęte potwierdzenia, również błędne i nieuzasadnione. Zerowy
   mianownik daje `None`. Wersję reguł i parametry zamroź przed porównaniem.
   Próby syntetyczne sprawdzają mechanikę oceny. Skuteczność na sprzęcie
   wymaga oddzielnych pomiarów.

## Sparowane porównanie A, B i C

`perception.paired.evaluate` odtwarza jeden epizod od utraty celu do pierwszej
końcowej decyzji lub wyczerpania limitu. [Testy porównania](../tests/test_perception_paired.py)
pokazują pełne dane syntetyczne. Z katalogu modułu uruchom
`ENV_FILE=/dev/null PYTHONPATH=../..:. ../../.venv/bin/python -m pytest -q tests/test_perception*.py`.

```python
from venom_module_cooperation_lab.perception.paired import Episode, evaluate

episode = Episode(request=request, rider=tuple(rider), loona=tuple(loona), truth=truth)
comparison = evaluate(episode, policy_factory, ask_cost=0.25, ask_ms=10, loona_limit=3)
delayed = episode.perturb("copy-01", delay_ms=200, duplicate=True)
```

Przykład z odrębnymi danymi i polityką dla Xiaomi

```python
episode = Episode(request=x_request, rider=tuple(rider), xiaomi=tuple(xiaomi), truth=x_truth)
comparison = evaluate(episode, x_factory, partner_limit=3, partner_unit_cost=1)
```

Parametry `partner_limit` i `partner_unit_cost` działają dla obu par.
Dla Loony działają nadal `loona_limit` i `loona_unit_cost`. Podanie obu nazw
tego samego parametru lub użycie nazwy Loony dla Xiaomi jest błędem.
Limit domyślny C wynosi 3. W samym `replay` domyślnie obowiązują tylko
limity żądania.

`policy_factory(request)` tworzy dla każdego wariantu nową, identyczną regułę
potwierdzania. Może załadować stan Ridera sprzed utraty. Identyfikator epizodu
służy wyłącznie do odszukania stanu. Funkcja otrzymana z fabryki przyjmuje
`(now_ms, Evidence)` i zwraca `DecisionV1` z akcją `WAIT`, `CONFIRM` lub `ABSTAIN`.
Nie przekazuj jej etykiet, ścieżek do nagrań ani wyników innych wariantów.

| Wariant | Dostęp w oknie po utracie |
| --- | --- |
| A | Wyłącznie Rider. |
| B | Oba źródła od początku okna. |
| C | Rider i jedno `ASK` w chwili utraty. Najwyżej `partner_limit` nowych obrazów kamery pomocniczej odebranych po zakończeniu pytania. |

Limit `max_frames` dotyczy obu źródeł łącznie. `comparison.runs` zawiera ślad,
ocenę i wywołania. `availability_ms` mierzy czas od utraty do odbioru,
`queued_ms` czas oczekiwania na analizę, a `execution_ms` czas wykonania.
`decision` zawiera przyczynę i koszt, również dla odmowy i odpowiedzi po
terminie. `deltas` podaje różnice B−A, C−A oraz C−B. `recovery` wynosi +1 za
zysk, −1 za stratę i 0 przy takim samym wyniku odzyskania. Ujemne `recovery_ms`
oznacza szybsze odzyskanie. Pole jest puste, jeśli choć jeden wariant nie
odzyskał celu.

`perturb` wprowadza opóźnienie odbioru lub powtórki kamery pomocniczej do kopii z `parent_id`.
Zachowuje czas ekspozycji i pochodzenie. Nie licz kopii jako niezależnej próby.
`simulated_metadata` oznacza symulację kosztu wywołań w oknie. Nie obejmuje
stałego kosztu transmisji, analizy sprzed utraty ani pomiarów sprzętowych.

`runs` i `deltas` obejmują koszt zgłoszony przez politykę tylko do zakończenia
odtwarzania danego wariantu. Osobno `monitoring_b.frames` liczy wszystkie
kwalifikowane obrazy kamery pomocniczej od utraty do terminu włącznie, z pominięciem
duplikatów i danych od chwili anulowania. `after_decision_frames` to część
odebrana po decyzji B. Opcjonalne `partner_unit_cost` ustala stałą cenę jednej
analizy na potrzeby symulacji całego okna i jego pozostałej części
(`monitoring_b.cost`, `after_decision_cost`). Bez tej ceny obie wartości są
nieznane. To osobny model kosztu, którego nie sumujemy z kosztem wywołań.
Późniejsze próbki nie zmieniają decyzji. Brak danych sprzed utraty oznacza,
że koszt monitorowania przed utratą pozostaje nieznany.

Po wyczerpaniu dostępnych klatek bez decyzji domyślny wynik to `no_decision`.
Dla polityki, która jawnie zamyka epizod odmową, `finalize_at_deadline=True`
wywoła wtedy funkcję z `(deadline_ms, None)`. Wymagana odpowiedź to bezkosztowe
`ABSTAIN` w tej samej chwili, bez odwołań do nieudostępnionych obrazów.
Przekroczenie budżetu lub terminu, anulowanie i wcześniejsze rozstrzygnięcia
pozostają bez zmian.
