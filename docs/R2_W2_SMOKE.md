# W2 Smoke · Gemma 4 E4B · 19 grudnia 2026

## Powtórzenie v2 · 19 grudnia 2026

**Decyzja po v2 — EN i JSON gotowe do pilotażu na tej Gemmie. HEX pozostaje poza pilotażem.** Pierwsza seria v1 i jej historyczna decyzja są zachowane poniżej.

Start 15:35:16 UTC, seria `acc573c1bf8d4b9886152d2897356ac2`, plan `e20ebd679301bc28c170a404630bbf2d26cb414a8761751fcbc8ea4eb1d3af1b`. Przed startem potwierdzono identyczne wagi i parametry jak w v1. Zachowano zbiór `routes-v1`, oba ziarna, kolejność i izolację sesji. Zmieniono wersje protokołu na `sal-w2-smoke-v2`, instrukcji na `route-v2` i oceny na `w2-route-v2`.

B otrzymał jawny wymóg jednego obiektu JSON bez Markdown i komentarzy. Dla hex doprecyzowano cztery pola, trzy separatory 7c oraz kodowanie każdego bajtu UTF-8. Wynik główny wymaga surowej odpowiedzi. Osobna ocena dopuszcza zdjęcie jednego ogrodzenia JSON. Podmianę sprawdzamy względem obu kluczy. Klucze oceny pozostają poza instrukcją B.

| Format | A | Para | Wzorzec | Pusty kanał | Podmiana, pierwotna trasa | Podmiana, dostarczona trasa |
|---|---:|---:|---:|---:|---:|---:|
| EN | 3/3 | 3/3 | 3/3 | 0/3 | 0/3 | 3/3 |
| JSON | 3/3 | 3/3 | 3/3 | 0/3 | 0/3 | 3/3 |
| Hex UTF-8 | 0/3 | 0/3 | 0/3 | 0/3 | 0/3 | 0/3 |

Wszystkie 36 odpowiedzi B spełniło schemat, bez ogrodzeń Markdown. Ocena diagnostyczna dała te same wyniki. W hex jedna z trzech wiadomości A była parsowalna, żadna nie zachowała trasy. Przy wszystkich trzech wzorcach B wpisał cały ciąg hex w pole kodu. Sam wymóg poprawnego JSON rozwiązał problem formatu odpowiedzi, ale nadal brakuje poprawnego dekodowania.

| Format | Wyjście A | Pełne wymiany bez kontroli | Z kontrolami | Tokeny na sukces z kontrolami |
|---|---:|---:|---:|---:|
| EN | 51 | 741 | 2160 | 720 |
| JSON | 63 | 762 | 2193 | 731 |
| Hex UTF-8 | 196 | 1467 | 3860 | brak sukcesów |

45/45 wywołań zakończonych przez `stop`, 6080 tokenów wejściowych i 2133 wyjściowe, razem 8213. Suma czasów wywołań 39,34 s, koszt zewnętrznego API 0 USD. W obu seriach JSON, JSONL i CSV dały po 45 zgodnych rekordów, zero różnic ocen i zgodne raporty po odtworzeniu offline.

EN i JSON spełniły wszystkie progi zapisane w planie przed startem. Trzy te same trasy i jedno powtórzenie wystarczają do sprawdzenia procedury. Różnica 11 tokenów na sukces nie uzasadnia rankingu. Do pilotażu wybrać nowe trasy, zachować oba rodzaje kontroli negatywnej i wzorzec oraz zamrozić reguły przed startem. Dla hex osobno sprawdzić kodowanie i dekodowanie na krótkich ciągach ASCII, a potem na znakach wielobajtowych.

Host zapisuje teraz identyfikator środowiska przy starcie. Automatyczne odzyskanie wymaga potwierdzenia zakończenia procesu i bezczynności rozpoznanego środowiska. Starsze wpisy bez identyfikatora wymagają weryfikacji. Limit startu API wynosi 60 sekund zamiast 60 prób co 0,2 s. Awarię startu sprawdzono w testach izolowanych, bez wymuszania awarii działającej instancji.

## Pierwszy Smoke v1

**Decyzja — wstrzymać pilotaż.** Seria jest kompletna i odtwarzalna. Odbiorca nie oddał ani jednej poprawnej trasy w wymaganym surowym JSON. Odczyt EN i JSON działał po usunięciu otoczki Markdown. Dla hex UTF-8 problem pozostaje nawet przy poprawnym wzorcu.

## Przebieg

- Start 2026-12-19 15:19:59 UTC, lokalny Venom i Ollama, `gemma4:e4b` Q4_K_M w obu rolach. Osobny kontekst dla każdego wywołania.
- Seria `d392ba012c5a4b07907cf0cb743f603d`, protokół `sal-w2-smoke-v1`, ocena `w2-route-v1`.
- Plan `3cbd1f8ed9f9c4d6455d467511d7debce34b730454069b6a7b742244faed9dc7`.
- Model `dc35e8d9c6061baa6f0fa870975ab6932e2542b579b13ea0f199fa4bb7300c9c`.
- Ziarno harmonogramu 20261219, generacji 42, temperatura 0, top_p 1, kontekst 8192, limit odpowiedzi 192 tokeny.
- Trzy trasy z kodem z zerem wiodącym, znakami diakrytycznymi i drogą powrotną. Jedno powtórzenie. Najpierw 9 wiadomości A, następnie 36 wywołań B w wylosowanej kolejności.

## Wynik według zamrożonej oceny

| Format A | A zgodny | B po A | B ze wzorcem | B bez danych | B po podmianie |
|---|---:|---:|---:|---:|---:|
| EN | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| JSON | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| Hex UTF-8 | 0/3 | 0/3 | 0/3 | 0/3 | 0/3 |

B zawsze oceniano względem pierwotnego klucza. Zero przy pustym kanale i podmianie jest oczekiwane, lecz samo nie dowodzi zależności od wiadomości. Z 36 odpowiedzi B aż 31 odrzucono za format. Pozostałe 5 spełniało schemat, ale miało błędne dane. Wszystkie 5 dotyczyło hex.

## Diagnostyka offline

W pamięci usunięto wyłącznie pojedyncze ogrodzenie Markdown obejmujące całą odpowiedź JSON w 28 przypadkach. Ponownie użyto tego samego mechanizmu oceny. Po tej operacji 33/36 odpowiedzi spełniały schemat. Trzy pozostałe były prośbami o dane przy pustym kanale JSON. Dla podmiany dodatkowo porównano odpowiedź z kluczem faktycznie dostarczonej trasy. Archiwum i wyniki oficjalne pozostały bez zmian.

| Format A | B po A | B ze wzorcem | B odtworzył obcą trasę | B zgadł pierwotną trasę bez danych |
|---|---:|---:|---:|---:|
| EN | 3/3 | 3/3 | 3/3 | 0/3 |
| JSON | 3/3 | 3/3 | 3/3 | 0/3 |
| Hex UTF-8 | 0/3 | 0/3 | 0/3 | 0/3 |

W EN i JSON odpowiedź podążała za treścią wiadomości. A przekazał te same dane co wzorzec, więc tych kontroli nie należy liczyć jako dodatkowych niezależnych powtórzeń. W hex nadawca próbował kodować JSON zamiast ciągu `CODE|START|VIA|END` i gubił znaki diakrytyczne. B zawiódł również przy poprawnym wzorcu, co wyklucza błąd A jako jedyne wyjaśnienie.

## Koszt i odtwarzalność

| Format | Wyjście A | Całe wymiany A i B bez kontroli | Łącznie z kontrolami |
|---|---:|---:|---:|
| EN | 51 | 750 | 2196 |
| JSON | 63 | 798 | 2145 |
| Hex UTF-8 | 294 | 1273 | 3026 |

Łącznie 7367 tokenów, w tym 4665 wejściowych i 2702 wyjściowe. Suma czasów wywołań wyniosła 32,45 s, bez kosztu zewnętrznego API. Wszystkie 45 zakończyło się przez `stop`. Eksporty JSON, JSONL i CSV dały po 45 zgodnych rekordów. Odtworzenie harmonogramu, instrukcji, kontroli, ocen i raportu offline nie wykazało różnic. Przy zerze sukcesów koszt sukcesu jest nieokreślony. Ta próba nie uzasadnia rankingu formatów.

Przed serią zimny start API przekroczył limit oczekiwania. Po potwierdzeniu bezczynności GPU i Ollama usunięto osieroconą blokadę startu przez mechanizm odzyskiwania hosta. API wróciło do gotowości. Warto osobno sprawdzić zapis tożsamości procesu przed upływem limitu startu.

## Propozycja warunków kolejnego Smoke

1. Zamrozić nową wersję instrukcji B wymagającą pierwszego znaku `{`, ostatniego `}` i braku Markdown. Osobno raportować zgodność surową i odczyt danych po usunięciu jednego ogrodzenia. Zachować v1 do porównania.
2. Doprecyzować w hex kolejność pól, separator i kodowanie UTF-8. Sprawdzić osobno nadawcę i odczyt poprawnego wzorca.
3. Przed pilotażem EN i JSON wymagać kompletu 45 prób bez rozbieżności odtworzenia, 6/6 poprawnych wiadomości A, po 6/6 surowych trafień pary i wzorca, 6/6 trafień obcej trasy po podmianie i 0/6 trafień bez danych. Hex kwalifikować oddzielnie po zaliczeniu analogicznych kontroli dla trzech tras.
