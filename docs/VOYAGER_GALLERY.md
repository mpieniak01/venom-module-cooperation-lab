# Voyager · wielowidokowa identyfikacja RGB w I09

Generator [voyager_gallery](../venom_module_cooperation_lab/perception/voyager_gallery.py) dodaje wariant multiview do [oceny I09](PERCEPTION_IDENTITY.md#i09-paired-representation-scoring-on-dev). Działa offline w Linuksie na prywatnej kopii DEV. Nie uruchamia kamer, detektorów ani treningu. Dwa wcześniejsze warianty dostarcza operator badania. Zachowaj wszystkie dane poza Git.

## Wejścia

1. Wybierz wcześniej jedną klatkę na epizod w trials.jsonl (eksport I06). Odłóż sesje rezerwowe po identyfikatorze. Rozdziel sesje zapytań i galerii. Przygotuj co najmniej dwa różne ujęcia każdego z co najmniej dwóch egzemplarzy.
2. Zapisz queries.jsonl z polami version (1), episode_id, origin_id, rgb_hex, detected_mask, tracked oraz verified_mask. Pomiń instance_id i warunki badania. Brak detekcji wymaga null i tracked=false. Maska przy tracked=false oznacza utracony tor. Maska zweryfikowana jest wymagana dla drugiego przebiegu. Nie używaj jej do generowania detekcji.
3. Każdy obraz to kolejne bajty RGB8 wierszami od lewego górnego narożnika, po dwie małe cyfry szesnastkowe na kanał, bez nagłówka i bez odstępów. Maski I09 mają width, height oraz pixels z rosnącymi indeksami od zera. Wymiary muszą odpowiadać obrazowi. Zachowaj wiązanie z oryginalnym origin_id także przy wycinkach.
4. baselines.jsonl zawiera po jednym Output v1 dla segformer_v21 i instance na tych samych klatkach. Użyj tych samych egzemplarzy i zweryfikowanych masek. Etykiety zapytań pozostają w oddzielnym labels.jsonl I09.
5. Przygotuj plan.json zgodny z klasą Plan. Zawiera version=1, partition="dev", listy dev_sessions i reserved_sessions, skróty SHA-256 dokładnych bajtów plików trials_sha256, labels_sha256, queries_sha256, baselines_sha256 oraz skróty profili w polach segformer_v21 i instance. Lista views zawiera obiekty z polami origin_id, session_id, instance_id, mask i rgb_hex. Zamroź minimum oraz margin w przedziale (0, 1] przed obejrzeniem wyników. Progi z [testu](../tests/test_perception_voyager_gallery.py) służą wyłącznie do sprawdzenia mechanizmu.

## Wywołanie

Z katalogu głównego hosta, dla nowego prywatnego katalogu D zawierającego wejścia, wykonaj oba kroki. Każdy plik wynikowy musi być nowy. Użyj oddzielnych nazw plików. Po przerwaniu zapisu może pozostać pierwszy plik.

```sh
export PYTHONPATH="$PWD/modules/venom-module-cooperation-lab:$PWD"
.venv/bin/python -B -m venom_module_cooperation_lab.perception.voyager_gallery \
  --root "$D" --plan "$D/plan.json" --trials "$D/trials.jsonl" \
  --queries "$D/queries.jsonl" --baselines "$D/baselines.jsonl" \
  --outputs "$D/outputs.jsonl" --manifest "$D/manifest.json" &&
.venv/bin/python -B -m venom_module_cooperation_lab.perception.representation_study \
  --root "$D" --manifest "$D/manifest.json" --trials "$D/trials.jsonl" \
  --labels "$D/labels.jsonl" --outputs "$D/outputs.jsonl" --output "$D/paired.json"
```

Dopiero drugi krok otwiera etykiety, sprawdza pełne sparowanie i liczy metryki. Zachowaj także plan i pliki wejściowe dla audytu. Limit wynosi 256 widoków, 100 000 par epizod–widok, 4 megapiksele na obraz, 32 MiB na trials lub labels oraz 64 MiB na plan, queries, baselines lub outputs.

## Interpretacja

Każda maska daje znormalizowany histogram czterech starszych bitów każdego kanału RGB. Dla pary obrazów sumujemy minima odpowiadających sobie koszyków. Wynik egzemplarza to średnia po jego widokach. Przy wyniku poniżej minimum lub przewadze mniejszej niż margin następuje odmowa. Profil wiąże wersję algorytmu, oba progi i galerię. Generator wykrywa powtórzone pochodzenie i identyczne bajty obrazów. Zmiana kadrowania lub kompresji może ominąć wykrywanie kopii. Niezależność sesji i perspektyw wymaga audytu.

Porównaj wrong, refusal i coverage osobno dla automatic i verified. Jednolity kolor może mylić egzemplarze, histogram pomija układ przestrzenny. Zweryfikowany przebieg podaje poprawną maskę jako aktywny tor. Latency obejmuje tylko obliczenie histogramu i decyzję po załadowaniu galerii. Peak to szczyt RSS całego procesu Linuksa w bajtach. Porównuj koszty wyłącznie przy takich samych granicach pomiaru.
