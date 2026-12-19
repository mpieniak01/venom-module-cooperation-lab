# R2a · co dało 1500 wywołań Gemmy

**Decyzja.** Wstrzymać powtarzanie pełnej macierzy L2. Najpierw zbadać odczyt bez rozumowania. Dla Gemmy wystarczy na początek pięć prób B, po jednej na każdy format, na tych samych trzech rekordach z nowego przypadku. A zastąpić sprawdzonym koderem. Nie powtarzać testu pustego kanału dla każdego rekordu. W R2a nie wysłano żadnego żądania do modeli.

## Podstawa i kontrola jakości

Analiza po zakończeniu [L2 z 19.12.2026](R2_W2_L2.md) na lokalnym `gemma4:e4b` Q4_K_M. Te same trzy identyfikatory serii i wersje podano w raporcie L2. Odczyt archiwum SQLite w trybie tylko do odczytu. Zweryfikowano zgodność skrótu wag, parametrów, harmonogramów, powiązań A → B i wyników wszystkich 1500 prób. Bez zmiany ocen, parserów i danych. Jednostką jest 20 przypadków, każdy ma 3 powtórzenia. Łącznie 269 670 tokenów.

| Rola lub warunek | Wywołania | Różne instrukcje z danymi | Tokeny |
|---|---:|---:|---:|
| A zapisuje | 300 | 100 | 51 087 |
| B czyta wiadomość A | 300 | 100 | 58 382 |
| B czyta wzorzec | 300 | 100 | 58 195 |
| B bez wiadomości | 300 | 5 | 43 620 |
| B czyta podmianę | 300 | 100 | 58 386 |
| Łącznie po usunięciu powtórzeń treści wejścia | 1500 | **245** | 269 670 |

Liczby różnych instrukcji nie sumują się. Podmiana przekazywała B tę samą treść co zwykła wymiana innego przypadku. W JSON, CSV i KV treść dla B z wzorca była identyczna z treścią od A w 180/180 porównań. Różnice tych ocen nie mierzą poprawy dzięki koderowi. Kontrole zajęły 900 wywołań i 160 201 tokenów. Bez wiadomości i przy podmianie było po 0/300 trafień pierwotnego klucza.

Na 245 różnych wejść w 23 wystąpiło więcej niż jedno brzmienie odpowiedzi. Dla 6 ze 140 różnych niepustych wejść B zmieniał się sukces względem **dostarczonych** danych. Przy podmianie wykorzystano odrębną ocenę `source_passed`. Dlatego 1255 powtórzeń treści nie oznacza 1255 bezwartościowych prób. Powtórzenie mierzy zmienność, a niezależna kontrola może wykryć wyciek. Nie kopiować werdyktów między kluczami ani symulować niezależnej kontroli z pamięci podręcznej.

## Co się nie udało

Poniższe kategorie B są rozłączne. Najpierw sprawdzany jest schemat. Tylko dla zgodnych odpowiedzi rozróżniamy pomyłki merytoryczne. „Stabilne” oznacza ten sam wynik binarny we wszystkich trzech powtórzeniach, także trzy porażki.

| Format | A ścisły /60 | B poprawny /60 | Zły schemat B | Tylko trasa błędna | Tylko suma błędna | Obie błędne | Stabilne /20 |
|---|---:|---:|---:|---:|---:|---:|---:|
| EN | 0 | 45 | 0 | 12 | 3 | 0 | 20 |
| JSON | 60 | 14 | 10 | 24 | 3 | 9 | 19 |
| TOON | 0 | 10 | 6 | 28 | 0 | 16 | 19 |
| CSV | 60 | 39 | 0 | 12 | 0 | 9 | 20 |
| KV | 60 | 40 | 0 | 13 | 0 | 7 | 18 |
| Razem | 180 | 148 | 16 | 89 | 6 | 41 | 96/100 |

W 130 ze 136 błędnych odpowiedzi o poprawnym schemacie wystąpiła zła trasa. Tylko sześć miało wyłącznie błędną sumę. Nie wiemy, czy przyczyną jest odczyt identyfikatorów, znalezienie początku, czy śledzenie odsyłaczy. Nie ma pomiaru samego odczytu, znajomości notacji bez podpowiedzi ani uczenia się.

- **EN.** W 42 wiadomościach brakowało „Node” w każdym wierszu, w 18 wystąpiło „Node ID” zamiast „Node”. Po uwzględnieniu tych dwóch odmian wszystkie wartości były zgodne. Pozostawić EN jako odniesienie dla B.
- **TOON.** 60 razy nadmiarowy prefiks „TOON, header ”, w tym 45 razy także osobny końcowy wiersz `"-"`. Po zdjęciu dokładnie tych elementów dotychczasowy parser odczytał 60/60 zestawów identycznych ze źródłem. Sprawdzić instrukcję A osobno. Nie wiadomo, jak B odpowiedziałby na poprawione wiadomości.
- **JSON.** Prawidłowy zapis 60/60 przy źródle już w JSON. B miał najwięcej błędów schematu. Rozdzielić odczyt i rozumowanie, nie odrzucać JSON jako transportu na podstawie zadania relacyjnego.
- **CSV i KV.** Oba mają komplet prawidłowych zapisów A i schematów odpowiedzi B. CSV zużył mniej tokenów, KV dał o jedno poprawne rozwiązanie więcej. Zachować oba do próby odczytu.

Reguły diagnostyczne dobrano po obejrzeniu danych. Odzyskanie danych z EN i TOON nie zalicza historycznej próby ani nie potwierdza skuteczności naprawy na nowych rekordach.

## Ile można zobaczyć w mniejszej próbie

Retrospektywnie z pierwszej serii wzięto pierwszy przypadek według ID dla każdej permutacji wejścia względem trasy (`l201, l202, l203, l205, l206`). Tylko A i B, bez kontroli. Wszystkie formaty dały 50 wywołań i 9130 tokenów. EN 5/5, CSV i KV po 4/5, JSON 2/5, TOON 0/5. Dla samego EN, CSV i KV to 30 wywołań i 5288 tokenów. Próba wykrywa problem, lecz zawyża wynik EN i ukrywa sukcesy TOON. Jest ilustracją doboru sond, a nie niezależną walidacją progów czy obietnicą oszczędności na API.

## Powtórzenie audytu

Z katalogu modułu na trzech eksportach, w dowolnej kolejności, bez dostępu do modelu

```bash
HOST=$(realpath ../..)
ENV_FILE=/dev/null PYTHONPATH="$HOST" "$HOST/.venv/bin/python" -m venom_module_cooperation_lab.language.l2_analysis --audit l2-1.json l2-2.json l2-3.json
```

[Metodologia lokalna i OpenRouter](R2A_METHOD.md). Przed uruchomieniem nowej ścieżki trzeba wdrożyć i sprawdzić egzekwowanie łącznego budżetu przez wszystkie jej etapy. Obecny raport i audyt niczego nie uruchamiają.
