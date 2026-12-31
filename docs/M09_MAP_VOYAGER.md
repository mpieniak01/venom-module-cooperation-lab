# M09 — ocena map w rozpoznawaniu wspólnej przestrzeni

SMX-15 rozszerza niezależny offline M08. Ewaluator działa na zamrożonych
wejściach i sam nie uruchamia kamer, Vision ani modelu. Wynik UNIT/fixture
pozostaje BLOCKED bez zmierzonych danych i kwalifikacji geometrii.

## Dane wejściowe

- Manifest v1 określa rozłączne sesje DEV/TEST, pochodzenie fixture/measured,
  SHA-256 plików wejścia, prawdy, baseline i raportu M08, kwalifikowane
  mapy i kalibracje źródeł, progi czasu, niepewności, bonus rankingu i
  amortyzowany pełny koszt mapowania. Zamrozić przed TEST.
- Inputs JSONL zawiera identyczne przypadki dla A–D, hash capture, czas
  decyzji i deadline, eligible candidates z wynikiem appearance i
  opcjonalnym sygnałem przestrzennym, koszt baseline oraz koszt wspólnej
  ścieżki przestrzennej B/C (włącznie z kosztami pozyskania i inferencji,
  przed amortyzacją mapowania). Dodatkowe widoki zawierają koszt pełny
  pojedynczego dodatkowego pozyskania i utility obliczone przed pozyskaniem.
- Baseline JSONL zawiera wyłącznie zamrożone decyzje, hash capture, koszt,
  sesję, przypadek, modality. Ewaluator weryfikuje tożsamość z Inputs.
- Truth JSONL: zmierzone fizyczne ID lub null i resolvable=false dla
  negatywu/niejednoznaczności. Prawda służy wyłącznie do punktacji.
- Geometry report: niezmienny TEST z geometry_study, co najmniej dwa
  źródła z potwierdzoną geometrią. Konserwatywnie p95 ≤ 0,15 m,
  pokrycie deklarowanej niepewności ≥ 90%, poprawność stref ≥ 90%,
  pokrycie znanych stref ≥ 80%, zero błędnych i niezweryfikowanych
  twierdzeń o położeniu/strefie/relacji. Raport musi dotyczyć
  dokładnie jednej kwalifikowanej rewizji mapy i zawierać metryki
  każdego zadeklarowanego źródła (klucze h40, quest, usb, rgbd, rider, loona, xiaomi)
  wraz z identycznym hashem kalibracji
  użytej w niezależnych próbach. Starszy raport bez tych hashy wymaga
  ponownego replay M08; dodatkowe mapy wymagają odrębnych kampanii.
  P95 i pokrycie niepewności są oceniane dla zweryfikowanych twierdzeń
  o położeniu. Próg pokrycia znanych przypadków dotyczy stref.

Każda obserwacja spatial ma jawny capture SHA, czas, rewizję mapy
identyfikowaną hashem, hash kalibracji, status tracking, uncertainty i
compatible/conflict/unknown. Brak lub stara referencja, utracony tracking
albo przekroczenie czasu/niepewności powodują unknown. Osobne modality
rgb, ir, rgb_ir dla tego samego przypadku i prawdy. Dane operator led,
weryfikowane fizycznie, pozostają w lokalnym storage.

Identyfikator `source` pozostaje zgodny z Vision M07 i raportem M08.
`usb` oznacza źródło bez potwierdzonej metrycznej głębi, `rgbd` źródło
zarejestrowane w Vision jako RGB-D. Nie zamieniaj tych identyfikatorów,
nawet jeśli oba urządzenia korzystają ze złącza USB. Deklarowana zdolność
sensora nie kwalifikuje pomiaru: M08 wymaga osobnych metryk i dokładnego
skrótu kalibracji dla zadeklarowanego źródła. Nieznany identyfikator
pozostaje błędem kontraktu M09. `modality` opisuje wejście rozpoznawania
RGB, IR lub ich parę i pozostaje niezależna od rodzaju pomiaru geometrii.
Jeśli źródło RGB-D dostarcza kolor i głębię, ale brak zarejestrowanego IR,
pełna ablacja pozostaje BLOCKED. Nie zastępuj IR głębią ani pustą ramką.


## Uruchomienie

```bash
python -m venom_module_cooperation_lab.perception.map_voyager_study \
  --root /path/to/private-study --manifest manifest.json \
  --inputs inputs.jsonl --truth truth.jsonl --baseline baseline.jsonl \
  --geometry-report geometry-test.json --partition test --output m09-result.json
```

Ścieżki plików muszą prowadzić do katalogu roboczego lub wskazanego
lokalnego storage. Raport tworzony jest tylko raz. Szczegóły typów JSON
są w modelach Manifest, Input, Truth i Baseline.

## Warianty

- A: zaakceptowana zamrożona decyzja bez mapy.
- B: ranking eligible candidates z kwalifikowaną zgodnością przestrzenną.
- C: B z odrzuceniem udokumentowanej sprzeczności fizycznej;
  całość unknown zachowuje A, remis i niepewna nowa asocjacja abstenują.
- D: C, a przy abstencji wybór istniejącego sensora na podstawie
  utility i następnie jego zamrożony, przyczynowo dostępny wynik.
  Brak dodatkowego widoku nie powoduje ruchu robota.

GO wymaga measured TEST, ≥3 niezależne sesje, ≥36 pozytywnych
i ≥18 negatywnych niezależnych sytuacji, kompletnej ablacji
RGB/IR/para, kwalifikacji M08, zero nowych błędnych oraz zero
utraconych poprawnych asocjacji A. Wymagany wzrost poprawnych ID
≥5 pp albo oszczędność pełnego zmierzonego kosztu ≥20%, także przy
identycznych decyzjach ID. Raport pokazuje wyniki łączne,
per-session i per-modality, niezależne od aktywacji produkcyjnej.
Dopiero po fizycznej kwalifikacji i F1/W1/F2 można rozważyć SMX-16.

## OC16 — replay katalogu obiektów

Opcjonalny manifest `catalog` zawiera SHA-256 zamrożonego snapshotu,
wersję mapowania kategorii, SHA-256 polityki oraz limit wieku placement.
Przekaż plik przez `--catalog-snapshot catalog.json`. Snapshot zawiera
wersję schematu, wersję mapowania i placementy z ID kandydata, kategorią,
rewizją obiektu, hashem placement, mobilnością i czasem rejestracji.
Wszystkie użyte placementy muszą odpowiadać temu snapshotowi.

Wejście może zawierać źródło, obserwowaną kategorię oraz dane placement
kandydata. Sygnał przestrzenny wymaga zgodnego hasha placementu.
Przeterminowany placement oraz konflikt położenia dla obiektu ruchomego
lub o nieznanej mobilności skutkują stanem unknown.

Raport dzieli wyniki A–D również według źródeł i pokazuje oddzielne
porównania catalog-only, manual-link i oracle. Koszty ręcznego powiązania
i oracle pochodzą z zamrożonych danych. Automatyczny GO wymaga kompletu
zakwalifikowanych źródeł i poprawnego snapshotu. Porównania pomocnicze
nie wpływają na decyzję GO.
