"""Reproducible, aggregate-only Polish Markdown from a frozen R6 archive."""

import re
from decimal import Decimal
from typing import Any

Row = dict[str, Any]
VERSION = "r7-md-v1"
_METRICS = {
    "w1_receipts": "W1 · zapisane wywołania",
    "w1_read": "W1 · odczyt B1",
    "w1_task": "W1 · zadanie B2",
    "w1_send": "W1 · nadawca A",
    "w2_pair": "W2 · para",
    "w2_reference": "W2 · wzorzec",
    "w2_probe": "W2 · próba diagnostyczna",
    "r2e_read": "R2e · odczyt",
    "r2e_en": "R2e · EN",
    "r2e_kv": "R2e · KV",
    "r3_rules": "R3 · zgodność z regułami",
    "r4_single": "R4 · trafność pojedyncza",
    "r4_pair": "R4 · trafność wyboru z pary",
    "r5_human": "R5 · wskazanie człowieka",
    "r5_valid": "R5 · ważne werdykty",
    "r5_same": "R5 · trafność rozpoznania modelu",
    "r5_family": "R5 · trafność rozpoznania rodziny",
    "r5_repeat": "R5 · powtórzone odpowiedzi",
    "game_success": "Sukces w ukończonych grach",
    "game_completed": "Ukończone gry",
    "game_optimal": "Optymalne ruchy",
}


def _label(value: Any) -> str:
    """Only call with technical metadata, never with case data or free text."""
    if value is None or value == "":
        return "—"
    text = "".join(c if c.isprintable() else " " for c in str(value))
    text = text.translate(str.maketrans("`|<>\\", "′¦‹›∖"))
    return f"`{text}`"


def _source(row: Row) -> tuple[str, str, str]:
    return row["source"], row["run"], row["protocol"]


def _result(row: Row, index: int) -> str:
    total, value = row["total"], row["value"]
    result = f"{value}/{total}" if total and value is not None else "—"
    coverage = value if row["metric"] == "w1_receipts" else total
    sensitivity = row.get("sensitivity")
    interval = " – ".join(f"{p:.1%}" for p in sensitivity) if sensitivity else "—"
    metric = _METRICS.get(row["metric"], _label(row["metric"]))
    cost = row.get("cost_usd")
    usd = format(Decimal(str(cost)), "f") if cost is not None else "—"
    return (
        f"| S{index} | {metric} | {_label(row.get('condition'))} | {result} "
        f"| {coverage}/{row['planned']} | {row['units']} | {interval} "
        f"| {_label(row.get('tokens'))} | {usd} |"
    )


def render(data: Row, digest: str) -> str:
    """No clock, network or live archive reads. Render only selected fields."""
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid_dataset_digest")
    profiles = data["profiles"]
    rows = [r for p in profiles for r in p["evidence"]]
    sources = {key: i for i, key in enumerate(sorted({_source(r) for r in rows}), 1)}
    incomplete = sum(
        (r["value"] if r["metric"] == "w1_receipts" else r["total"]) < r["planned"]
        for r in rows
    )
    lines = [
        "# Research Lab · raport archiwalny R7",
        "",
        f"Format `{VERSION}` · SHA-256 zbioru `{digest}`",
        "",
        "## Pytanie i plan",
        "",
        "Jak badane konfiguracje radziły sobie w zapisanych warunkach?",
        "Analiza opisowa obejmuje wymiary dostępne w migawce R6. "
        "Rozdzielamy rewizje, silniki, konfiguracje, protokoły i warunki.",
        "",
        "## Kontrole i adaptacje",
        "",
        "Zachowujemy kryteria serii. W1 bez wersji oceny pokazuje jedynie "
        "liczbę zapisanych wywołań. W W2 wzorzec i para mają osobne wyniki. "
        "Kontrole pustej i zamienionej wiadomości pozostają w archiwum. "
        "W grach odróżniamy ukończenie od sukcesu.",
    ]
    if any(r["protocol"] == "research-r4-convai-v1" for r in rows):
        lines += [
            "",
            "R4 · adaptacja [ConvAI 2017](https://github.com/deepmipt/turing-data) "
            "z części treningowej. Wybrano angielskie pary, znormalizowano odstępy "
            "i skrócono rozmowy do badanej liczby tur. Możliwa znajomość danych.",
        ]
    lines += [
        "",
        "## Liczebności i odstępstwa",
        "",
        f"Konfiguracje **{len(profiles)}** · pomiary **{len(rows)}** · "
        f"serie według źródła i ID **{len({k[:2] for k in sources})}**.",
        "",
        f"Pominięcia zgłoszone przez R6 **{int(data['skipped'])}** · "
        f"wiersze z niepełnym pokryciem **{incomplete}**. "
        "Przyczyny wymagają sprawdzenia konkretnej serii.",
        "",
        "## Niepewność, koszty i ograniczenia",
        "",
        "Zakres pokazuje wrażliwość wyniku na pominięcie jednej grupy. "
        "Nie jest przedziałem ufności. Jednostki zależą od protokołu. "
        "Powtórzenia i oceny tej samej rozmowy mogą być zależne.",
        "",
        "Kreska oznacza brak danych lub nieokreślony wynik. Koszt w USD dotyczy "
        "wywołań API. Nie sumować kosztów ani tokenów między miarami, "
        "ponieważ mogą obejmować te same wywołania.",
        "",
        "Porównania wymagają wspólnych przypadków. Samo podobieństwo nazw modeli "
        "nie dowodzi zgodności wag. W R5 wskazanie człowieka w dialogu AI–AI "
        "oznacza błąd sędziego. Pokrycie oznacza liczbę obserwacji względem planu.",
        "",
        "## Wyniki",
    ]
    for p in profiles:
        lines += [
            "",
            f"### {_label(p['model'])} · {_label(p['backend'])}",
            "",
            f"Rewizja {_label(p['revision'])} · "
            f"konfiguracja {_label(p['configuration'])}",
            "",
            "| Źródło | Miara | Warunek | Wynik | Pokrycie | "
            "Jednostki | Zakres | Tokeny | USD |",
            "|---|---|---|---|---|---|---|---|---|",
            *(_result(r, sources[_source(r)]) for r in p["evidence"]),
        ]
    if not rows:
        lines += ["", "Brak pomiarów w tej migawce."]
    lines += [
        "",
        "## Źródła",
        "",
        "Archiwum Cooperation Lab · źródło, ID serii i protokół.",
        "",
    ]
    lines.extend(
        f"- S{i} · " + " · ".join(map(_label, key)) for key, i in sources.items()
    )
    return "\n".join(lines).rstrip() + "\n"
