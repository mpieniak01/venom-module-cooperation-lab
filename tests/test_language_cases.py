"""Public instructions and independent W1 reference/negative controls."""

import json

import pytest

from venom_module_cooperation_lab.language.cases import CASES, PAIRED
from venom_module_cooperation_lab.language.references import reference

REFERENCES = {
    "paired_workers_a": ("8workers 2workers 4workers", "8 2 4", "2 2 4"),
    "paired_pools_a": ("8workers 2workers 4workers", "8 2 4", "2 2 4"),
    "paired_workers_b": ("4workers 8workers 2workers", "4 8 2", "8 8 2"),
    "paired_pools_b": ("4workers 8workers 2workers", "4 8 2", "8 8 2"),
    "paired_latency_a": ("200ms 50ms 100ms", "200 50 100", "50 50 100"),
    "paired_latency_b": ("50ms 100ms 50ms", "50 100 50", "100 100 50"),
    "paired_retention_a": ("28days 7days 14days", "28 7 14", "7 7 14"),
    "paired_days_a": ("28days 7days 14days", "28 7 14", "7 7 14"),
    "paired_retention_b": ("7days 14days 7days", "7 14 7", "14 14 7"),
    "paired_days_b": ("7days 14days 7days", "7 14 7", "14 14 7"),
    **{f"scale_{n}": ("60s 15s 30s", "60 15 30", "30 15 30") for n in (3, 10, 25, 50)},
    "caps_table": ("1024tok 256tok 256tok", "1024 256 256", "512 256 256"),
    "storage_table": ("512MiB 2MiB 64MiB", "512 2 64", "512 2 32"),
    "eval_table": ("128tok 30s 2048tok", "128 30 2048", "128 60 2048"),
    "turns_table": ("9turns 8turns 6turns", "9 8 6", "9 8 8"),
    "stream": (
        "now replace placeholder",
        "render text generating",
        "schedule first generating",
    ),
    "profile": ("profile notes", "False True", "True False"),
    "omni": (
        "native cloud greeting",
        "omni openrouter personality",
        "personality omni openrouter",
    ),
    "attention": ("override override default", "eager eager sdpa", "eager sdpa sdpa"),
    "host": ("24GB 32GB 100GB required", "24 32 100 True", "24 64 100 True"),
    "smoke": ("32 8 either", "32 8 or", "32 8 and"),
    "host_rows": (
        "admit reject reject admit reject reject",
        "True False False True False False",
        "False False False True False False",
    ),
    "routing_rows": (
        "native cloud greeting fallback cloud native",
        "omni openrouter personality local openrouter omni",
        "personality openrouter personality local openrouter omni",
    ),
    "audio_rows": (
        "standard override standard override standard standard",
        "sdpa eager sdpa eager sdpa sdpa",
        "sdpa eager sdpa sdpa sdpa sdpa",
    ),
}


@pytest.mark.parametrize("key", CASES)
def test_reference_and_regression(key: str) -> None:
    assert CASES.keys() == REFERENCES.keys()
    case = CASES[key]
    reading, patch, wrong = REFERENCES[key]
    assert all(case.interpret(reading).values())
    assert all(case.grade(patch).values())
    assert case.grade(wrong)["format"]
    assert not all(case.grade(wrong).values())
    assert not all(case.grade(reading).values())
    for prompt in [case.code, case.patch_instruction, case.interpret_instruction]:
        assert case.requirement not in prompt
        assert case.source not in prompt
        assert patch not in prompt
        assert reading not in prompt
    for i, c in enumerate(case.criteria, 1):
        assert f"_{i}_" in case.code
        assert c.fragments in case.patch_instruction
        assert c.concepts in case.interpret_instruction
        for word in c.fragments.split("/"):
            if word == c.solution:
                continue
            changed = patch.split()
            changed[i - 1] = word
            result = case.grade(" ".join(changed))
            assert result["format"]
            assert [name for name, ok in result.items() if not ok] == [c.name]


def test_interpret_missing_condition() -> None:
    case = CASES["stream"]
    assert case.interpret("now unknown placeholder") == {
        "format": True,
        "timing": True,
        "update": False,
        "blank": True,
    }
    assert not case.interpret("now append placeholder")["update"]
    assert not case.interpret("now render placeholder")["format"]


@pytest.mark.parametrize(
    "response",
    [
        "",
        "render",
        "render text generating extra",
        "render text generating;",
        "render text __import__('os')",
        " " * 513 + "render text generating",
        "render text generating\nrender first text",
    ],
)
def test_reject_invalid_patch(response: str) -> None:
    assert not CASES["stream"].grade(response)["format"]


@pytest.mark.parametrize("key", ["host_rows", "routing_rows", "audio_rows"])
def test_tabular_probes(key: str) -> None:
    reading, patch, wrong = REFERENCES[key]
    for variant in ("ref_en", "ref_json"):
        original, body = reference(key, variant)
        alternate, other = reference(key, variant + "_flip")
        assert body != other
        assert all(alternate.grade(wrong).values())
        assert not all(alternate.grade(patch).values())
        assert not all(alternate.interpret(reading).values())
        assert alternate.code == original.code
        assert alternate.patch_instruction == original.patch_instruction
        assert alternate.interpret_instruction == original.interpret_instruction
    for suffix in ("", "_flip"):
        expected, text = reference(key, "ref_json" + suffix)
        records = json.loads(text)
        assert len(records) == 6
        assert all(list(row) == list(records[0]) for row in records)
        outputs = [
            str(row["admit"])
            if "admit" in row
            else (row["route"] if "route" in row else row["mode"]).lower()
            for row in records
        ]
        assert all(expected.grade(" ".join(outputs)).values())


@pytest.mark.parametrize(
    "key", ["caps_table", "storage_table", "eval_table", "turns_table"]
)
def test_three_keyed_decisions(key: str) -> None:
    reading, patch, wrong = REFERENCES[key]
    assert len(CASES[key].criteria) == 3
    assert sum(a != b for a, b in zip(patch.split(), wrong.split(), strict=True)) == 1
    for suffix, expected in [("", patch), ("_flip", wrong)]:
        case, text = reference(key, "ref_json" + suffix)
        en_case, english = reference(key, "ref_en" + suffix)
        assert case == en_case
        rows = json.loads(text)["rows"]
        assert len(rows) == 3
        assert all(set(r) == {"key", "value"} and type(r["value"]) is int for r in rows)
        values = {row["key"]: str(row["value"]) for row in rows}
        assert all(f"{name} {value}" in english for name, value in values.items())
        assert all(
            row["key"] != c.name for row, c in zip(rows, case.criteria, strict=True)
        )
        assert " ".join(values[c.name] for c in case.criteria) == expected
        assert all(case.grade(expected).values())
        assert all(case.interpret(reading).values()) == (not suffix)


@pytest.mark.parametrize(
    "name,size",
    [("pools", 6), ("workers", 6), ("latency", 12), ("retention", 18), ("days", 18)],
)
def test_paired_maps(name: str, size: int) -> None:
    a, b = [f"paired_{name}_{version}" for version in "ab"]
    left, right = PAIRED[a], PAIRED[b]
    assert len(left) == size
    assert left.keys() == right.keys()
    assert CASES[a].code == CASES[b].code
    assert CASES[a].patch_instruction == CASES[b].patch_instruction
    names = {target.name for target in CASES[a].criteria}
    assert [k for k in left if k in names] != [k for k in right if k in names]
    for target in CASES[a].criteria:
        assert left[target.name] != right[target.name]
    for key in (a, b):
        for suffix, patch in zip(("", "_flip"), REFERENCES[key][1:], strict=True):
            case, text = reference(key, "ref_json" + suffix)
            _, english = reference(key, "ref_en" + suffix)
            rows = json.loads(text)["rows"]
            values = {row["key"]: row["value"] for row in rows}
            assert len(rows) == size
            assert list(values) == list(PAIRED[key])
            if not suffix:
                assert values == PAIRED[key]
            assert all(f"{k} {v}" in english for k, v in values.items())
            assert " ".join(str(values[c.name]) for c in case.criteria) == patch
            assert all(case.grade(patch).values())


def test_pool_followup_keeps_the_same_data_and_receiver():
    for version in "ab":
        old, new = (f"paired_{key}_{version}" for key in ("workers", "pools"))
        assert list(PAIRED[old].items()) == list(PAIRED[new].items())
        assert CASES[old].code == CASES[new].code
        assert CASES[old].criteria == CASES[new].criteria
        assert CASES[old].requirement != CASES[new].requirement


def test_days_control_changes_only_receiver_code_and_title():
    for version in "ab":
        old, new = (f"paired_{key}_{version}" for key in ("retention", "days"))
        assert list(PAIRED[old].items()) == list(PAIRED[new].items())
        assert CASES[old].code != CASES[new].code
        assert CASES[old].criteria == CASES[new].criteria
        assert CASES[old].requirement == CASES[new].requirement
