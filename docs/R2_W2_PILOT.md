# W2 · pilotaż EN i JSON oraz osobna diagnostyka HEX

**Wynik.** Oba formaty przekazały poprawnie wszystkie trasy. W tej próbie JSON zużył o 1,03% więcej tokenów na sukces z kontrolami. Dla tej prostej struktury EN pozostaje punktem odniesienia. HEX wymaga osobnego traktowania, szczególnie przy znakach spoza ASCII.

## Metoda

19 grudnia 2026, lokalny Venom i Ollama. W obu rolach `gemma4:e4b` Q4_K_M, digest `dc35e8d9c6061baa6f0fa870975ab6932e2542b579b13ea0f199fa4bb7300c9c`. Parametry porównane z [drugim Smoke](R2_W2_SMOKE.md) przed startem. Temperatura 0, top_p 1, ziarno generacji 42, kontekst 8192 i limit 192 tokenów. Oddzielny kontekst każdej próby. Bez płatnego API.

Seria `b2e5c963ed8d4c448e84e5750b44493e`, plan `c8fd2160967a1d29dcaee09b2a36f287b3b65c3f27ea6ed272d6a8816ffa4efc`. Wersje `sal-w2-pilot-v1`, `routes-pilot-v1`, `route-v2`, `w2-route-v2`. Ziarno harmonogramu 20261220. Dwadzieścia nowych tras, po trzy powtórzenia tej samej trasy w obu formatach. Wszystkie 120 wiadomości A powstało przed 480 wywołaniami B. Kolejność w obu grupach wylosowana. Podmiana pobiera wiadomość innego przypadku w tym samym formacie i powtórzeniu. W kolejnych powtórzeniach zmienia się źródło podmiany.

Główna miara w planie to różnica skuteczności pary JSON względem EN według ścisłej oceny. Dodatkowo porównujemy całkowitą liczbę tokenów na sukces pary, z kontrolami. Próby bez danych i z podmianą powinny dać zero trafień pierwotnego klucza. Osobno sprawdzamy, czy po podmianie odpowiedź odpowiada dostarczonej trasie.

## Wyniki pilotażu

Start 15:40:46 UTC. Wszystkie 600 wywołań zakończone przez `stop`. 69 000 tokenów wejściowych i 22 146 wyjściowych, razem 91 146. Suma czasów wywołań 234,76 s.

| Miara | EN | JSON |
|---|---:|---:|
| A zgodny z kluczem | 60/60 | 60/60 |
| B po wiadomości A | 60/60 | 60/60 |
| B po poprawnym wzorcu | 60/60 | 60/60 |
| B bez danych, trafienie pierwotne | 0/60 | 0/60 |
| B po podmianie, trafienie pierwotne | 0/60 | 0/60 |
| B po podmianie, trafienie dostarczone | 60/60 | 60/60 |
| Tokeny wyjściowe A | 1245 | 1437 |
| Tokeny całych wymian bez kontroli | 15 801 | 16 125 |
| Tokeny z kontrolami | 45 339 | 45 807 |
| Tokeny na sukces z kontrolami | 755,65 | 763,45 |
| Mediana czasu odpowiedzi B w parze | 0,373 s | 0,334 s |

Wszystkie odpowiedzi spełniły schemat, również te bez danych. Żadna nie wymagała usuwania Markdown. Wiadomości A były identyczne ze wzorcami, więc dodatnia kontrola powielała treść właściwej próby. Podmiana i pusty kanał razem wskazują, że odbiorca korzystał z wiadomości. W każdym formacie wszystkie trzy odpowiedzi B w parze były identyczne dla każdej z 20 tras.

Różnica skuteczności wyniosła 0 p.p. Zastosowano 10 000 losowań sparowanych całych tras z powtórzeniami, ziarno 42. Wszystkie wylosowane różnice skuteczności wynosiły zero, ponieważ w próbie nie było porażek. Nie można z tego wyprowadzać równoważności modeli ani formatów na innych danych. Dla 20/20 tras z kompletem sukcesów orientacyjny 95% przedział Wilsona wynosi 83,9–100% przy założeniu niezależności tras. Powtórzenia sprawdzają stabilność przy tych samych ustawieniach.

JSON kosztował o 2,05% więcej tokenów bez kontroli i o 1,03% więcej z kontrolami. Opisowy 95% przedział percentylowy dodatkowego kosztu z kontrolami wynosi 0,90–1,16%. Brak przesłanki do oczekiwanych 20% oszczędności w tym zadaniu. Mediany czasu są niższe dla JSON, ale na sumę czasu EN wpłynęły długie wywołania, w tym pierwsze 14,74 s oraz najdłuższe 16,64 s. Ta próba nie rozstrzyga przewagi czasowej.

## Oddzielna diagnostyka HEX

Start 15:45:17 UTC. Seria `315523cfb17f4e55b4094a296d7cd3c5`, plan `48604b108c454c7267e934ba3d8ee518d83d5ef060aee72b9e429b55705c678e`. Protokół `sal-w2-hex-diagnostic-v1`, ocena `w2-hex-v1`. Trzy pary krótkich tekstów, od pojedynczego znaku do kodu z separatorem i nazwą. Dekoder otrzymywał zawsze poprawne bajty wygenerowane programowo. Stała kolejność prób. Wszystkie 12 wywołań zakończone przez `stop`, 779 tokenów wejściowych i 93 wyjściowe, razem 872. Suma czasów wywołań 9,69 s.

| Tekst | Kodowanie do HEX | Dekodowanie z HEX |
|---|---:|---:|
| ASCII | 3/3 | 2/3 |
| UTF-8 z polskimi znakami | 0/3 | 0/3 |

Przy odczycie ASCII model zamienił separator na przecinek. Dla znaków wielobajtowych zwracał błędne bajty, gubił znaki lub fragmenty tekstu. Problemy występują w obu kierunkach, nawet przy pojedynczej literze. Do zastosowań wymagających wiernego HEX używać standardowego kodera i dekodera po stronie orkiestratora. Nie zaliczać wtedy tej operacji jako umiejętności modelu.

## Odtwarzanie i następny krok

Dla każdej serii porównano JSON, JSONL i CSV. Łącznie 612 zapisanych wywołań. Po dekodowaniu rekordy każdego formatu były zgodne. Odtworzenie instrukcji, harmonogramu, ocen i raportów dało zero różnic. Archiwum w Laboratorium pozwala przeglądać dowody po 25 prób. Zachować eksport w prywatnym miejscu przed upływem retencji modułu.

Z katalogu modułu przeliczenie kompletnego eksportu pilotażu można wykonać w środowisku Venoma bez modelu.

```bash
HOST=$(realpath ../..)
ENV_FILE=/dev/null PYTHONPATH="$HOST" "$HOST/.venv/bin/python" -m venom_module_cooperation_lab.language.pilot_analysis /ścieżka/pilot.json
```

Następny eksperyment powinien zwiększyć trudność relacji i liczbę rekordów. Warto sprawdzić, przy jakiej wielkości danych format strukturalny zaczyna zmniejszać koszt, przed rozszerzeniem macierzy modeli. Wnioski potwierdzające pozostają na etap Research.
