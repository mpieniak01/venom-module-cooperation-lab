# R2d · Zamknięcie diagnostyki lokalnej

**Decyzja.** Do próby przenośności przechodzą EN i KV. EN pozostaje domyślnym odniesieniem. Gemma nie wykazała oszczędności KV przy zachowanej skuteczności. CSV odpada z bieżącego pilotażu. Kolejnych prób lokalnych nie planujemy.

## Sześć odpowiedzi Gemmy

Seria `a57dd90e3a4d42c08d1bdab9a9213f73`, profil close, ziarno 20261222, protokół sal-w2-close-probe-v1. Parametry i rewizja gemma4:e4b Q4_K_M zgodne z [R2c](R2C.md). Wzorce z kodera, każda sesja B niezależna. Poprawna trasa S → D → X odpowiada miastom Toruń → Opole → Słupsk. Suma wynosi 20.

| Zadanie i kolejność wejścia | EN | KV | CSV |
|---|---|---|---|
| Trasa i suma S X D | ✓ 190 tok. | ✓ 202 tok. | — |
| Trasa P1 X D S | ✓ 171 tok. | — | ✗ X S D, 163 tok. |
| Trasa P2 D S X | ✗ X D S, 171 tok. | — | ✓ 163 tok. |

4/6 poprawnych, 6/6 zgodnych ze schematem. 954 tokeny wejścia i 106 wyjścia, 15,12 s w wywołaniach, w tym 13,76 s na pierwsze. Po dodaniu trasy z R2c EN uzyskał 2/3, CSV 1/3 na permutacjach tego samego przypadku. Zmiana odpowiedzi współwystępuje ze zmianą kolejności. Bez powtórzeń nie rozdzielimy wpływu kolejności i zmienności generacji. KV nie miał testu permutacji.

Łącznie R2b–d wykorzystały 17 wywołań (B 5, C 8, D 4), 2982 tokeny i 0 USD. Brak otwartych rezerwacji. Powtórny plan wymaga 0 wywołań. JSON, JSONL i CSV odtwarzają sześć identycznych rekordów oraz raport bez rozbieżności.

## Koszt poprawnego rozwiązania

Ponowne zestawienie [1500 odpowiedzi L2](R2A_AUDIT.md). Porównujemy tylko 300 odpowiedzi B na wzorcach, czyli warunek proponowany dla OpenRouter. Dla każdej notacji 20 przypadków po trzy powtórzenia. Wszystkie tokeny wejścia i wyjścia w danym warunku, także z błędów, dzielimy przez liczbę poprawnych odpowiedzi.

| Format | Sukcesy /60 | Tokeny | Tokeny na sukces |
|---|---:|---:|---:|
| EN | 42 | 11220 | 267,1 |
| CSV | 39 | 10791 | 276,7 |
| KV | 37 | 12008 | 324,5 |
| TOON | 20 | 12170 | 608,5 |
| JSON | 13 | 12006 | 923,5 |

W odrębnym warunku wiadomości generowanej przez A skuteczność B wyniosła EN 45/60, CSV 39/60 i KV 40/60. Tych mianowników nie łączymy. W R2d na pojedynczym wspólnym zadaniu złożonym KV wymagał o 12 tokenów więcej niż EN.

## Pilotaż OpenRouter · plan bez inferencji

Wycena izolowanych wiadomości przez hosta 19.12.2026 o 16:36 UTC. Obie trasy miały dostępny budżet R2 po 40 wywołań i 0,10 USD. Plan ogranicza każdą do 8 wywołań i 14 074 tokenów łącznie, maksymalnie 768 tokenów odpowiedzi na próbę. Bez ponowień i bez płatnego nadawcy A.

| Model i dostawca | Odczyt 2 prób USD | Pełne 8 prób USD |
|---|---:|---:|
| qwen/qwen4-35b-a3b · venice/fp8 | 0,00026908 | 0,00108020 |
| openai/gpt-oss-120b · google-vertex/global | 0,00072702 | 0,00292554 |
| Razem | 0,00099610 | 0,00400574 |

1. Użyć `language/pilot_quote.py` z ziarnem 20261224. Cztery klucze różnią się od danych lokalnych L2 i R2b–d. Przed startem ponowić `quote(model, store)` w zakresie trasy hosta. Zmiana oferty wymaga nowej wyceny. Użyć `remote_path.execute_step` tylko dla zatwierdzonego kroku i skrótu oferty.
2. Dla każdego modelu sprawdzić odczyt EN i KV. Zamknąć ścieżkę modelu po błędzie którejkolwiek odpowiedzi w parze. Awaria, ucięcie, niepewne rozliczenie lub zmiana trasy przerywają natychmiast.
3. Po poprawnym odczycie porównać trasę i sumę łącznie na trzech nowych przypadkach w kolejności KV/EN, EN/KV, KV/EN. Po każdej rozliczonej odpowiedzi `review(model, evidence)` weryfikuje identyfikatory, odtwarza oceny i wskazuje kolejne dozwolone żądanie. Dwie porażki w jednej parze kończą ścieżkę. CSV wyłączony.
4. Raportować tylko wspólne zakończone pary. Dla każdego modelu osobno porównać sukcesy, tokeny i USD na sukces z błędami. Przy zerze sukcesów koszt na sukces jest nieokreślony. KV kwalifikuje się do dalszej oceny tylko po ukończeniu wszystkich par na obu modelach, bez utraty trafności i z niższym kosztem na sukces na obu. W pozostałych sytuacjach zachować EN i zakończyć eksplorację. Pilotaż nie uzasadnia automatycznego przełączenia produkcji.

Wycena jest niewiążąca. Przygotowano plan i ocenę kroków, bez startu kampanii płatnej ani nowego przycisku w panelu.
