# Izolacja Laboratorium współpracy

Laboratorium działa jako opcjonalny moduł w osobnym repozytorium. Moduł dostarcza ekran, scenariusze rozmów i gier, hipotezy W1, punktację, historię oraz router pod `/api/v1/cooperation-lab`. Venom odpowiada za rejestrację, dostęp operatora, politykę zapisu, przydział zasobów, poświadczenia, ceny i rozliczenia OpenRouter.

## Instalacja i wycofanie

1. Umieść repozytorium w `modules/venom-module-cooperation-lab`. W tym katalogu wykonaj `../../.venv/bin/python -m pip install --no-deps --no-build-isolation .` w przygotowanym środowisku hosta. Pakiet zawiera również wzorce W1 w `language/fixtures.json`.
2. Dodaj `manifest:modules/venom-module-cooperation-lab/module.json` do listy `API_OPTIONAL_MODULES`, zachowując pozostałe wpisy. Ustaw `FEATURE_COOPERATION_LAB=true` i `NEXT_PUBLIC_FEATURE_COOPERATION_LAB=true`. Eksperymenty wymagają działającej usługi przydziału zasobów hosta z `RUNTIME_ADMISSION_ENABLED=true`.
3. Przed budową panelu wykonaj `npm run prepare` z katalogu hosta `web-next`. To odświeża kopię interfejsu i rejestr stron. Po zastosowaniu konfiguracji sprawdź `/cooperation-lab` i `GET /api/v1/cooperation-lab/health`. Przy wyłączonym przydziale zasobów API podaje `runtime_admission_disabled`. Start i odczyt historii nie zlecają generacji.
4. Przed wyłączeniem zakończ bieżące eksperymenty i poczekaj na zapis wyników. Ustaw obie flagi modułu na `false`, usuń tylko jego wpis z listy manifestów i ponownie zastosuj konfigurację API oraz panelu. Host powinien działać, a endpoint zdrowia modułu zwracać 404. Jeśli odłączasz też źródła, ponów przygotowanie panelu po ich odłączeniu. Bazy pozostają w przestrzeni danych hosta.

## Dane i limity

Katalog `cooperation_lab` wyznacza host przez `resolve_module_data_root`. Lista `state_files` w [manifeście](../module.json) opisuje pliki, w tym wzorce z jednym katalogiem kampanii. Uprawnienia i kontrola ścieżek obowiązują niezależnie od tego wykazu.

- `lab.sqlite3` przechowuje także lokalne W1. Przy zapisie nowej sesji W1 rotacja usuwa zakończone sesje tego właściciela starsze niż 14 dni. Limit 100 rekordów historii jest wspólny dla sesji, ewaluacji i lokalnego W1. Trwające próby są chronione.
- `language-remote/<kampania>/receipts.sqlite` przechowuje dowody wywołań i dane potrzebne do bezpiecznego wznowienia. Oddzielny limit 100 katalogów kampanii zatrzymuje tworzenie kolejnych. Potwierdzenia nie wygasają automatycznie. Przed ręczną archiwizacją trzeba uzgodnić stan rozliczeń i zachować identyfikatory kampanii. Usunięcie bazy grozi utratą ochrony przed ponownym rozliczeniem.
- Kontrola pojemności obejmuje obie przestrzenie wraz z plikami pomocniczymi SQLite. Budżet to 512 MiB z 64 MiB wymaganej rezerwy wolnego miejsca. Przed startem kampanii zdalnej moduł sprawdza miejsce z zapasem 2 MiB. Rzeczywisty przyrost bazy podczas kampanii może przekroczyć tę rezerwę. Pełny budżet pozostawia możliwość odzyskania i usunięcia lokalnych sesji.

## Zgodność i wydanie

[host-compatibility.json](../host-compatibility.json) wskazuje bazę testów CI. ABI modułów 1.0.0 i minimum środowiska 1.6.0 określają zgodność manifestu. Dodatkowo odczyt wyników z telefonu korzysta z polityki transportu hosta i kontroli źródła żądania. Poprzedni host `f4f263d1` nie zapewniał `is_same_origin_request`. Zweryfikowany host `6972a915` zapewnia tę funkcję oraz lokalne W1.

Zdalne eksperymenty wymagają rozszerzenia `venom_core.services.openrouter_chat`. Wycena i wykonanie używają `quote_isolated` oraz `execute_isolated`. Tymczasowe trasy wymagają `temporary_routes`, a weryfikacja odpowiedzi 429 wymaga `verify_isolated_rate_limit`. Brak potrzebnego interfejsu zgłasza `openrouter_host_upgrade_required`. Działanie dostawcy wymaga również skonfigurowania dostępu chmurowego, biblioteki wykonawczej i limitów po stronie hosta.

1. Dla podstawowej zgodności użyj `make check-host` i testów wymienionych w [kontroli kandydata](../.github/workflows/host-candidate.yml). Zestaw działa offline na atrapach. Przypadki integracji z biblioteką `agent_execution_core` są pomijane, gdy brakuje biblioteki lub izolowanego interfejsu hosta.
2. Przed wydaniem połączonych zmian uruchom tę kontrolę na sprawdzonym pełnym SHA hosta. Workflow wymusza obecność kontraktu W1 przez `VENOM_CANDIDATE_SHA` niezależnie od instalacji biblioteki. Ręczne uruchamianie w GitHub Actions jest dostępne po dodaniu workflow do domyślnej gałęzi. Wcześniej można wykonać sekcję testową lokalnie po zweryfikowaniu SHA i ustawieniu tej zmiennej. Przed kwalifikacją integracji uruchom też macierz w środowisku hosta z biblioteką i potwierdź brak pominięć.
3. Po scaleniu wymaganego hosta i potwierdzeniu zgodności na jego docelowym SHA zaktualizuj jednocześnie `core_sha` i `ref` w [standardowej kontroli CI](../.github/workflows/check.yml). Zapisz SHA obu repozytoriów i wyniki testów. Testy offline nie potwierdzają dostępności tras dostawcy ani jakości generacji.
