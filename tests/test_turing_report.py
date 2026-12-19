from venom_module_cooperation_lab.language.turing_report import report


def _run(*cases):
    steps = []
    results = {}
    for i, (language, turns, case, variant, key, answer) in enumerate(cases):
        idx = str(i)
        steps.append(
            dict(
                id=idx,
                language=language,
                turns=turns,
                case=case,
                variant=variant,
                cluster=case,
                key=key,
            )
        )
        if answer == "missing":
            continue
        decision = answer if answer in ("H", "M", "A", "B") else None
        score = dict(
            checks=dict(decision=decision),
            passed=(key == answer) if key else None,
            issue=None if decision else answer,
        )
        results[idx] = dict(
            original=score, error=answer == "timeout", input_tokens=2, output_tokens=1
        )
    return report(steps, results)


def test_turing_language_and_paired_turns():
    data = _run(
        ("pl", "3", "a", "single", "H", "M"),
        ("pl", "3", "b", "single", "M", "M"),
        ("en", "1", "a", "single", "H", "H"),
        ("pl", "1", "a", "single", "H", "H"),
        ("pl", "1", "b", "single", "M", "H"),
        ("pl", "1", "c", "single", "M", "H"),
        ("pl", "1", "a", "ab", "A", "A"),
        ("pl", "1", "a", "ba", "B", "A"),
        ("pl", "1", "b", "ab", "B", "B"),
        ("pl", "1", "b", "ba", "A", "A"),
        ("pl", "1", "c", "ab", "A", "A"),
    )
    en, one, three = data["turing"]
    assert data["complete"]
    assert data["actual_tokens"] == 33
    assert en["balanced"] is None
    assert en["hh"] == 1
    assert one["matched"] == 0
    assert one["balanced"] == 0.5
    assert one["hh"] == 1
    assert one["mh"] == 2
    assert (one["a_correct"], one["a_total"], one["b_correct"], one["b_total"]) == (
        3,
        3,
        1,
        2,
    )
    assert (one["pair_correct"], one["pair_total"]) == (4, 5)
    assert (one["both_correct"], one["pairs_complete"]) == (1, 2)
    assert three["hm"] == three["mm"] == 1
    assert three["matched"] == 2
    assert three["improved"] == three["worsened"] == 1


def test_turing_incomplete_or_unlabelled():
    data = _run(
        ("en", "1", "a", "single", "", "H"),
        ("en", "1", "b", "ab", "", "A"),
        ("en", "1", "c", "single", "M", "refusal"),
        ("en", "1", "d", "single", "H", "timeout"),
        ("en", "1", "e", "single", "M", "invalid_format"),
        ("en", "1", "f", "single", "M", "missing"),
    )
    (row,) = data["turing"]
    assert not data["complete"]
    assert row["planned"] == 6
    assert row["attempted"] == 5
    assert row["valid"] == row["unlabelled_valid"] == 2
    assert row["refusals"] == 1
    assert row["errors"] == 2
    assert row["balanced"] is None
    assert row["hh"] == row["pair_total"] == 0
