import pytest

from venom_module_cooperation_lab.language.l2_formats import (
    FORMATS,
    encode,
    hint,
    parse,
)

ROWS = [
    dict(id="A", city="Łódź", next="B", units=3),
    dict(id="B", city="Bielsko-Biała", next="C", units=1),
    dict(id="C", city="Zürich", next="-", units=9),
]


@pytest.mark.parametrize("fmt", FORMATS)
def test_round_trip(fmt):
    assert hint(fmt)
    text = encode(fmt, ROWS)
    assert parse(fmt, text) == ROWS
    assert parse(fmt, encode(fmt, ROWS[::-1])) == ROWS[::-1]
    for wrong in (
        "",
        f"```{fmt}\n{text}\n```",
        text + "!",
        text.replace("Łódź", "Łódź 2"),
    ):
        with pytest.raises(ValueError):
            parse(fmt, wrong)


def test_toon_440_reference():
    # @toon-format/toon 4.4.0, encode({rows: ROWS})
    reference = (
        "rows[3]{id,city,next,units}:\n  A,Łódź,B,3\n"
        '  B,Bielsko-Biała,C,1\n  C,Zürich,"-",9'
    )
    assert encode("toon", ROWS) == reference
    assert parse("toon", reference.replace('"-"', "-")) == ROWS
    for wrong in (reference.replace("[3]", "[4]"), reference.replace("  ", " ")):
        with pytest.raises(ValueError):
            parse("toon", wrong)


def test_strict_json_and_shape():
    text = encode("json", ROWS)
    for wrong in (
        text.replace('"id":', '"id":"X","id":'),
        text.replace(":3", ":true"),
        text.replace(":3", ":3.0"),
        "{}",
        "[" * 2000,
    ):
        with pytest.raises(ValueError):
            parse("json", wrong)
    with pytest.raises(ValueError):
        encode("unknown", ROWS)
    with pytest.raises(ValueError):
        encode("csv", ROWS[:2])
