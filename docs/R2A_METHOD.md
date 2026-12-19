# R2a · ile pytań potrzeba do wyboru formatu

R2a porządkuje analizę istniejących danych i projekt przyszłych prób rozwojowych. Obowiązuje rozdzielenie wyników historycznych od diagnoz offline. Tabele poniżej opisują planowanie przyszłych kampanii. Sam dokument nie uruchamia prób i nie wdraża nowych zabezpieczeń wykonawczych OpenRouter.

W [pilotażu L2](R2_W2_L2.md) nadawca A poprawnie zapisał 60/60 komunikatów JSON. Odbiorca B rozwiązał 14/60 zadań na tych wiadomościach i 13/60 na wzorcach. Wciąż nie wiadomo, ile błędów wynikało z odczytu pól, ile z przechodzenia po łańcuchu, a ile z konstrukcji odpowiedzi. Kolejne pytanie ma rozdzielić te przyczyny. Ponowienie całej macierzy mierzyłoby ich łączny efekt.

## Najpierw dowody dostępne bez modelu

1. Zapisać decyzję, którą zmieni wynik. Przykład — czy dla tabel z trzema wierszami można przekazywać CSV bez dodatkowego parsera naprawczego.
2. Sprawdzić istniejące eksporty, wersje danych, instrukcji i ocen, model, parametry, rolę, warunek oraz kompletność. Odtworzyć ocenę pierwotną. Zgodny dowód zamyka pytanie, brak dowodu pozostawia je otwarte. Odmienne zadanie lub zmieniona instrukcja stanowią osobną serię. Nie przenosić wyniku między rodzinami ani dostawcami.
3. Przeprowadzić kodowanie i dekodowanie wzorców bez strat. Zmierzyć rozmiar, narzut nagłówków, instrukcji, słownika oraz wpływ liczby rekordów i powtarzalności kluczy. Do porównania użyć tego samego zestawu danych. Podawać identyfikator lokalnego tokenizera, a przy jego braku liczbę bajtów UTF-8. Oddzielić szacunki od rozliczonych tokenów.
4. Zaklasyfikować odchylenia na podstawie zapisanego tekstu i klucza. Oznaczyć pominięte pola, nadmiarowy nagłówek, zmianę wartości, kolejności lub typu, błędną trasę i sumę niezależnie. Podawać liczebność i przykład z identyfikatorem próby. Przykład poprawiony programowo pozostaje diagnozą. Zachować pierwotny werdykt. Nie przypisywać modelowi motywów.

## Budżet eksploracji jednego modelu

| Etap | Lokalnie | OpenRouter | Co zmienia wynik |
|---|---:|---:|---|
| A · archiwum i kodery | 0 | 0 | Lista luk oraz koszt ich rozstrzygnięcia |
| B · rozpoznanie kompetencji | do 14 | do 14 | Które formaty i role warto połączyć |
| C · porównanie wymian | do 30 | do 12 lub 18 | Czy źródłem trudności jest wielkość danych albo operacja |
| D · diagnoza konkretnej luki | do 30 | do 8 | Czy zmiana jednej reguły lub przykładu pomaga |
| E · rozszerzenie lokalne | do 120 | poza planem | Czy granica wykryta w C utrzymuje się na nowych danych |
| Łączny pułap | **194** | **40 i 0,10 USD** | STOP po wyczerpaniu dowolnego limitu |

Limity dotyczą całej zaplanowanej ścieżki dla danego modelu. Zmiana etapu, wznowienie lub nowa wersja instrukcji w tej ścieżce nie zerują wydatków. Zwykła ścieżka lokalna B+C to najwyżej 44 wywołania. OpenRouter B+C to najwyżej 26 albo 32. Niewykorzystany limit nie jest powodem do zadania kolejnego pytania. Na lokalnej Gemmie można od razu użyć zgodnych dowodów L2 w zakresie zapisu, kontroli i zadań złożonych.

### B · osobno zapis, odczyt i rozumowanie

- Jedno pytanie o znane notacje, tylko gdy badamy deklaracje modelu. Samo wymienienie nazwy nie zalicza umiejętności.
- Pięć niezależnych prób A po jednej na EN, JSON, TOON, CSV i KV. Te same dane wejściowe w neutralnej tabeli pól, ustalona kolejność i diakrytyka. Oddzielnie ocenić składnię, kompletność i wartości.
- Pięć niezależnych prób B na wzorcach kodera. Zwrócić wskazane pola w kolejności wejścia bez sortowania i obliczeń. Użyć prostego, wspólnego kontraktu odpowiedzi. Błąd kontraktu raportować oddzielnie. Wzorzec izoluje odbiór od błędów A.
- Jeden przypadek bazowy z poleceniem logicznym w EN i dwie kontrole B na wydzielonych przypadkach — pusta wiadomość i podmiana. Przy podmianie zachować klucz pierwotny i dostarczony. Zweryfikować izolację każdego promptu programowo. Trafienie niedostępnego klucza wstrzymuje porównanie do wyjaśnienia.

Razem 1 + 5 + 5 + 1 + 2 = 14. Rozróżniać samą nazwę, regułę oraz przykład. Zmiana zakresu podpowiedzi to nowy warunek. Brak danych po pominięciu sondy oznacza „nie sprawdzono”. Jedna próba służy wyłącznie do wyboru dalszego kroku.

### C · gęstsza gradacja lokalna

Zachować EN jako punkt odniesienia dla skuteczności B. Do ścieżki automatycznego parsowania wybrać najwyżej dwa formaty, dla których A zachował kontrakt i B odczytał wzorzec. Kryterium rozstrzygające przy nadmiarze kandydatów to niższy koszt wymiany na tych samych danych, a przy remisie ustalona z góry kolejność identyfikatorów. Niespełniony warunek kieruje do diagnozy roli w D. Przy braku kandydatów pominąć C. Na podstawie L2 pierwszymi kandydatami do sprawdzenia prostego odczytu są CSV i KV.

| Poziom | Zadanie B | Co porównujemy |
|---|---|---|
| 1 | Odtworzyć pola jednego rekordu | Podstawowa wierność |
| 2 | Odtworzyć pola trzech przetasowanych rekordów w kolejności wejścia | Wpływ objętości |
| 3 | Na tych samych trzech rekordach podać trasę po odsyłaczach | Relacje bez dodawania |
| 4 | Na tych samych rekordach podać wyłącznie sumę | Dodawanie bez przechodzenia po trasie |
| 5 | Na tych samych rekordach podać trasę i sumę | Łączenie operacji |

Na poziom przypada maksymalnie jeden przypadek × trzy formaty × dwie role, razem do 30 wywołań. Jeśli instrukcja A, parametry i materiał są identyczne na poziomach 2–5, wykorzystać tę samą wiadomość A z identyfikatorem źródła w nowych, niezależnych sesjach B. Wtedy wystarczy 3 × (2 + 1 + 4) = 21 wywołań. W rachunku faktycznym liczyć A raz, w symulacji pojedynczej wymiany doliczyć pełny koszt A i jawnie opisać oba mianowniki. Zależne odpowiedzi należą do jednego klastra.

Po błędzie na poziomie 2 najpierw wyjaśnić odczyt w D. Poziomy 3 i 4 są niezależnymi gałęziami. Do poziomu 5 przejść po zaliczeniu obu. Nie zaliczać pominiętych poziomów. Porównywać wyłącznie wspólne ukończone przypadki, wykazując odpadające formaty. E pozwala dodać do czterech nowych przypadków na poziom, maksymalnie 4 × 5 × 3 × 2 = 120 wywołań. Rozszerzać tylko poziomy, których rozstrzygnięcie ma wpływ na wybór formatu.

### C · krótka ścieżka OpenRouter

Przed wyceną wybrać jedno zadanie na podstawie największej luki po B. Użyć trzech nowych sparowanych przypadków tego samego poziomu. EN i jeden kandydat wymagają 3 × 2 × 2 = 12 wywołań, EN i dwóch kandydatów 3 × 3 × 2 = 18. Nie odtwarzać całej lokalnej drabiny. Jeśli odpowiedź wymaga izolacji jednej roli, wybrać tylko tę rolę w D. Wynik płatnego modelu dotyczy jego konkretnej trasy i wersji.

### D · jedna zmiana naraz

Przed próbą zapisać przewidywaną przyczynę błędu i wynik, który podważy tę interpretację. Przykład dla TOON — porównać opis nagłówka i dosłowny wzór nagłówka na dwóch nowych przypadkach. Dwie instrukcje × dwa przypadki × tylko A to cztery wywołania. Dodatkowe cztery B mają sens, jeśli zmiana zapisu może poprawić odczyt. W EN oceniać osobno literalny wzorzec i zachowanie danych. W JSON zacząć od prostego odczytu. Nowa instrukcja z przykładem sprawdza adaptację w kontekście. Trwałość wymaga osobnego sprawdzenia w świeżej sesji.

## Warunki wykonania i zatrzymania

- Stosować [wspólne wersjonowanie, orkiestrację i archiwum](SYNTHETIC_AGENT_LANGUAGE.md). Przed startem utrwalić decyzję, wariant bazowy, przypadki, kolejność i ziarno, progi, reguły przejścia, limity wywołań, tokenów wejścia i wyjścia, czasu oraz kosztu. Dopasować limity do danych i modelu. Nie rozpoczynać przy brakującym limicie. Nowa gałąź wymaga osobnego zamrożonego planu zgodnego z decyzją poprzedniej. Nie modyfikować uruchomionej serii.
- Wykorzystać hosta do kontroli zasobów, osobnych sesji, identyfikacji wag, ofert, rezerwacji i rozliczenia. Lokalnie respektować limit 1800 s na uruchomienie. Przed płatną gałęzią wycenić maksymalny koszt wszystkich jej prób, w tym instrukcji, odpowiedzi, dodatkowych opłat i dopuszczonych ponowień. Sprawdzić, czy suma kosztu rozliczonego, otwartych rezerwacji i nowej wyceny mieści się w 0,10 USD. Unikać podwójnego liczenia tej samej rezerwacji. Przy nieznanej cenie, zmianie trasy lub nierozliczonym żądaniu bez pewnej rezerwacji wstrzymać start.
- Liczyć każde wysłane żądanie modelowe, także kontrolne, nieudane i ponowione. Sam limit zapisanych wyników `research.max_calls` nie zapewnia kontroli prób transportowych. Sprawdzić pozostałe limity przed każdą wysyłką. Gdy host nie gwarantuje granicy, pozostawić etap w planie. Obowiązują też ostrzejsze limity i zgody hosta. Brak automatycznego przejścia na płatną trasę.
- Zatrzymać po ucięciu, awarii, braku pomiaru, naruszeniu izolacji lub decyzji operatora. Zachować surowy dowód. Błędna składnia pełnej odpowiedzi jest wynikiem. Nie ponawiać do uzyskania sukcesu. Respektować wcześniejsze zatrzymanie narzucone przez runner. Wznawiać tylko brakujące i bezpiecznie rozliczone kroki. Przy rozstrzygnięciu pytania zakończyć gałąź.

## Karta decyzji

Dla każdej notacji podać model, wersję, warunek podpowiedzi, identyfikatory dowodów, poziom i liczbę różnych przypadków. Osobno pokazać plan, wykonanie, braki, składnię A, zachowanie danych, prosty odczyt B, relacje, sumę, wynik obu ról oraz kontrolę. Podać sukcesy wśród wszystkich podjętych prób i trafność wśród ocenialnych, czas, tokeny i USD na sukces z błędami. Przy zerowym mianowniku stosować `null`. Wskazać dominujący błąd, wyjątki i decyzję — użyć, sprawdzić konkretny warunek, odrzucić dla danego zadania albo pozostawić otwarte.

Małe i adaptacyjnie wybrane próby dają opis diagnostyczny. Do potwierdzenia hipotezy potrzebny jest odrębny plan Research z analizą mocy, nowymi danymi i zamrożonym kryterium. Nie łączyć wyników po zmianie instrukcji z pierwotną próbą. Powtórzenie przy identycznych ustawieniach uzasadnia osobne pytanie o stabilność.
