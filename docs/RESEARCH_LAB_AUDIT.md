# Audyt Research Lab · ekran operatora po R7

Przegląd kodu modułu przed przebudową nawigacji. Zakres obejmuje wejście operatora, sterowanie seriami, zapis, odtwarzanie i eksport. Obserwacje dotyczą kodu i kontraktów. Próby na prawdziwych modelach i ponowna walidacja wyników badań nie były częścią audytu. P1 oznacza ryzyko błędnej decyzji lub utraty kontroli nad trwającą pracą. P2 obejmuje utrudnienia obsługi lub skalowania.

## Wnioski i kolejność prac

| Priorytet | Obszar i miejsce w kodzie | Obserwacja i zalecenie |
|---|---|---|
| P1 | Gry · web-next/lib/evaluation-use.ts, useEvaluations | Po przeładowaniu widoku lista mogła zawierać aktywną serię przy pustym wyborze. Przycisk STOP i śledzenie zależą od wybranej serii. Poprawiono przywracanie aktywnej serii oraz jej zapisanych ustawień. Wyraźny wybór operatora zachowuje pierwszeństwo. |
| P1 | Sterowanie · web-next/page.tsx, web-next/lib/evaluation.tsx | Usuwanie rozmów i gier działa jednym kliknięciem, co jest objęte testami. Odsunąć je od startu i eksportu, pokazać identyfikator celu, utrzymać blokadę podczas operacji. W grach przeniesiono je do historii. W języku agentów istnieje odrębne potwierdzenie. |
| P1 | Telefon · venom_module_cooperation_lab/api/routes.py, access | Odczyt spoza localhost wymaga operatora i dozwolonego pochodzenia. Lista wyjątków GET nie obejmuje pełnego API ocen gier ani eksportu rozmów. W widoku zdalnym udostępniać dozwolone wyniki zbiorcze i wyjaśnić ograniczenia przed użyciem funkcji lokalnej. Nie rozszerzać uprawnień samym przełącznikiem interfejsu. |
| P1 | Diagnostyka · web-next/lib/workspace.ts, .coop-notice | Pojedynczy wiersz o wysokości 20 px i wielokropek mogą ukryć powód blokady lub zmianę budżetu. Na telefonie umożliwić zawijanie treści. Zachować widoczny stan połączenia i STOP. |
| P2 | Nawigacja · web-next/page.tsx, web-next/lib/language.tsx | Profile przekrojowe i eksport były schowane w języku agentów. Rozdzielić tworzenie prób, przegląd archiwum, porównania i wersje zbiorów. Zmiana widoku powinna zachować trwającą operację i jej identyfikator. |
| P2 | Historia · web-next/lib/use-lab.ts, language-use.ts, evaluation.tsx | Rozmowy pobierają do 100 wpisów, a historia gier prezentowała krótki identyfikator i status. Wybór powinien pokazywać model, datę, rodzaj próby i status. Wskazywać zakres dostępnych danych przy filtrach. |
| P2 | Dowody · web-next/lib/language-trials.tsx, useTrials | Szczegóły są ładowane na żądanie, ale przeglądanie stron odbywa się po pobraniu wszystkich wierszy serii. Dla kolejnych dużych badań mierzyć rozmiar odpowiedzi. Jeżeli stanie się ograniczeniem, dodać paginację po stronie API z zachowaniem pełnych eksportów. |
| P2 | OpenRouter · web-next/lib/language-router-picker.tsx, poll | GET statusu może początkowo nie mieć potwierdzenia. Obecnie błędy odpytywania podczas POST są pomijane. Po kilku błędach pokazać wiek ostatniego potwierdzenia i ID kampanii, bez automatycznego ponowienia płatnej operacji. |

## Kontrakty, które trzeba zachować

Ścieżki backendu poniżej są względne wobec venom_module_cooperation_lab.

- **Rozmowy i serie**. web-next/lib/use-lab.ts i replay.ts odtwarzają historię i sprawdzają kolejność zdarzeń. Ponowienie po zerwaniu połączenia powinno dotyczyć właściwego ID. storage.py rozdziela dostęp właściciela, eksport, usuwanie i retencję. Wiadomości operatora, recenzja i przekazywanie odpowiedzi wymagają właściwego stanu oczekiwania.
- **Gry**. web-next/lib/evaluation-use.ts sprawdza konfigurację przed startem i ponownie wykorzystuje klucz niepotwierdzonego żądania. evaluation.tsx rozróżnia ruch proponowany i faktycznie wykonany oraz blokuje usunięcie przy zajętym zasobie. Tryb wspomagany i gra samodzielna wymagają osobnych wyników.
- **W1 lokalne i płatne**. language-use.ts unieważnia plan przy edycji. language-router-picker.tsx przekazuje skrót zatwierdzonej wyceny, limit USD i liczbę wywołań. language/remote_api.py pilnuje przerwania i kolejności wykonania. Zachować osobną decyzję operatora o rozpoczęciu albo wznowieniu po wycenie.
- **R1**. language/research.py utrwala hipotezę i warunki zatrzymania. language/trials.py oraz replay.py weryfikują dowód i odtwarzają ocenę. Rozróżniać oryginał, oceny dodatkowe i brak możliwości oceny.
- **W2 i R2**. language/path_budget.py rozdziela rezerwację i rozliczenie, pilot_quote.py określa następny krok. Nie sumować powtarzanych kosztów tego samego wywołania. Pokazywać osobno odczyt, komunikację pary oraz kontrole. Uruchomienie nowej serii i analiza archiwum mają różne skutki.
- **R3–R5**. language/laws_report.py, turing_report.py i live_report.py rozdzielają zastosowanie reguł, klasyfikację nagranego dialogu i ocenę po kolejnych turach. Zachować odpowiednie mianowniki, kontrole oraz etykiety rozmówcy i sędziego. Próby AI–AI nie dają miary wykrywania ludzi.
- **R6–R7**. [Profile](R6.md) i [wersje](R7.md) mają osobne jednostki. Konfiguracja modelu nie jest wersją zbioru. Odróżniać aktualne dane od zapisanej wersji. Do porównań używać wspólnych przypadków. Udostępniać dane zbiorcze bez domyślnego ujawniania dialogów. Wycofując serię źródłową, sprawdzić także kopie eksportów.

## Stan po zmianach

- [Research Lab](http://localhost:3300/cooperation-lab#research-local) nosi na telefonie nazwę **Badania**. Lokalne W1, W2 i R3–R5 mają osobne przyciski. R1 dostarcza dowody i ocenę. R2 pozostaje etapem analizy, a jego pomiary wchodzą do profili. U góry jest nowy test, poniżej archiwum z wyszukiwaniem. Zmiana widoku zachowuje lokalną pracę. Podczas płatnej operacji nawigacja wewnątrz badań jest zablokowana.
- Archiwum OpenRouter pozwala znaleźć model, kampanię, status, błąd lub datę. Po trzech kolejnych błędach odczytu pojawia się czas od startu lub ostatniego potwierdzenia. Nadal dostępny jest STOP. Ponowienie dotyczy tylko odczytu.
- Hipotezy H1–H7 prowadzą do dowodów. Profile oferują filtrowanie i porównania tylko na dopasowanych przypadkach. Raporty oddzielają bieżący eksport od zapisanych wersji. Na połączeniu zdalnym karty profili ukrywają odsyłacze do lokalnych eksportów gier i R2e.
- Telefon ma krótsze zakładki, jedną kolumnę formularza, zawijane pytanie hipotezy i komunikaty oraz przyciski o wysokości przynajmniej 44 px w nawigacji. Usunięto powtórzenie nazwy strony.
- Pozostają do dalszej pracy paginacja dużych serii po stronie serwera, ujednolicenie historii rozmów i gier oraz oddzielenie usuwania rozmowy od pozostałych działań. Nadal obowiązują ograniczenia zdalnej obsługi rozmów i gier. Rejestr R7 jest tylko do odczytu.

## Odbiór obszarowy

W testach z zaślepkami przeszło 31 przypadków badań, 25 gier i 8 sterowania rozmowami. Sprawdzono między innymi STOP po ponownym otwarciu, zanik potwierdzeń OpenRouter bez kolejnego startu, wyszukiwanie, porównania oraz odnośniki do wersji. Kontrole TypeScript i ESLint dla sprawdzanych obszarów przeszły. Po stronie API przeszły 33 przypadki zbiorów, profili, pobierania i dostępu z telefonu.

Na lokalnym stosie sprawdzono w Chromium układy 360 × 800, 390 × 844 i 1366 × 850. Archiwum udostępniło 40 serii, w tym odczytano szczegóły R5. Profile pokazały 59 konfiguracji, dwa porównania i jedno pominięcie źródła. Rejestr zawierał dwie wersje bez pominięć. Raport z zapisanej wersji miał oczekiwany skrót z [R7](R7.md). Test szerokości ekranu nie potwierdza działania na sprzęcie fizycznym. Nie wysyłano zapytań do modeli.
