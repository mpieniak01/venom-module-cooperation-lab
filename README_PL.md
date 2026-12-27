# Venom Cooperation Lab

[English version](README.md)

Opcjonalne laboratorium współpracy i samoorganizacji sesji modeli AI w Venomie.

## Wyniki badań

**Kiedy kontrola przepuszcza wspólny błąd?** W [R14](docs/R14.md) model i prosty algorytm wskazały ten sam błędny warunek zakończenia strumienia zdarzeń. Obie odpowiedzi pasowały do jawnego przykładu. Dopiero osobny test wykazał błąd po przekroczeniu numeru ostatniego zdarzenia.

W [badaniu komunikacji](docs/R2A_AUDIT.md) 136 z 300 odpowiedzi odbiorcy miało poprawny schemat i błędną treść. W [R21](docs/R21.md) porównaliśmy dwie strategie wyboru testów na 18 znanych zadaniach. [Angielski przegląd badań](docs/RESEARCH_FINDINGS.md) rozróżnia pomiary z udziałem modeli i analizy wcześniejszych wyników.

[Odtwórz błąd R14 bez dostępu do sieci](https://github.com/mpieniak01/venom-module-cooperation-lab/blob/ba76add4995c01e7ee855abe175d421a0789a821/docs/R14_REPLAY.md) · [Zobacz wyniki pilotażu R22 na 30 przypadkach](https://github.com/mpieniak01/venom-module-cooperation-lab/blob/8bc01fb9852f5f2bdaac6fa4bfa4b561acb64342/docs/R22.md)

## Odbiór pierwszego wydania

W ramach kwalifikacji GPU C0/L2 i odbioru L1–L5 sprawdziliśmy wyłączenie modułu, układ ekranu, tłumaczenia, strumień zdarzeń, zatrzymanie eksperymentu, eksport i usuwanie danych. Wszystkie 30 prób zakończyło się technicznie, a 12/12 kontroli komunikacji potwierdziło dostarczenie wiadomości. **Reguły strict-v1 nie pozwoliły ocenić żadnej z 30 prób**. Wartość `accuracy=null` oznacza brak pomiaru trafności.

[Raport odbioru](docs/RELEASE_ACCEPTANCE.md) opisuje scalenie [L5 PR #13](https://github.com/mpieniak01/venom-module-cooperation-lab/pull/13) i [poprawki w Venomie #553](https://github.com/mpieniak01/Venom/pull/553). Po błędzie HTTP 400 moduł zwolnił zasoby. Brak treści odpowiedzi w starszym czacie opisuje [zgłoszenie #554](https://github.com/mpieniak01/Venom/issues/554).

## Dokumentacja

- [Plan i kolejność PR](docs/PLAN.md)
- [Zadania GitHub i PR planu](docs/ISSUES.md)
- [Instalacja, wyłączenie, dane W1 i zgodność z hostem](docs/HOST_ISOLATION.md)
- [Kontrakty](docs/CONTRACTS.md)
- [Kwalifikacja modeli](docs/MODEL_QUALIFICATION.md)
- [Ewaluacja gier L7 — obsługa, pamięć i ograniczenia](docs/GAME_EVALUATION.md)
- [Język agentów W1 — lokalny pilotaż, API i interpretacja wyników](docs/SYNTHETIC_AGENT_LANGUAGE.md)
- [Serie gier i pamięć poprzednich partii](docs/GAME_SERIES.md)
- [HRM-Text i Huginn: wdrożenie lokalne, użycie i ograniczenia](docs/HF_RESEARCH_MODELS.md)
- [Odbiór](docs/ACCEPTANCE.md)
- [Wyniki odbioru i jawne ograniczenia](docs/RELEASE_ACCEPTANCE.md)
- [Przegląd luk](docs/GAP_REVIEW.md)
- [Źródła](docs/SOURCES.md)

Core zapewnia kontrakty hosta. Własny ekran nie zastępuje Council, Academy, Inspector ani THE HIVE. Wyłączenie modułu ma zwalniać jego zasoby i nie blokować core. MVP nie obejmuje treningu i płatnej infrastruktury.

C0 oraz L1–L5 oznaczają etapy implementacji. Status kodu, odbioru i scalenia opisują osobne dowody.

## Fundament L1

Opcjonalny pakiet i niezależny ekran pozostają domyślnie wyłączone. Implementację, testy i ograniczenia opisuje [FOUNDATION](docs/FOUNDATION.md). `make check HOST=/home/ubuntu/venom` korzysta z istniejącego stosu hosta, bez pobierania modeli.

## Rozszerzone laboratorium (L6)

Formularz laboratorium pokazuje
rzeczywiste modele katalogu Venoma, również modele bez funkcji treningu.
Wybierz **Silnik**, potem **Model** i od razu **Rozpocznij eksperyment**.
Zainstalowane modele Ollamy z szablonem completion nie wymagają dodatkowego testu.
**Sprawdź model (opcjonalnie)** to odrębna diagnostyka dwóch krótkich odpowiedzi;
anulowanie jej nie blokuje zwykłego START. Działa wspólny STOP i historia. Sam wybór modelu
lub odświeżenie nie uruchamia obliczeń ani nie przełącza globalnego chatu.

Silniki bez adaptera Lab pozostają widoczne z powodem blokady. Nie pobieramy modeli.
Szczegółowy [zakres lokalnego PR i dowody](docs/prs/L6-shared-model-catalog-local.md).
Pełny [zakres wydania L6, dowody i ograniczenia](docs/RELEASE_L6.md).
Opis historycznego wydania powyżej dotyczy scalonych L1–L5.
