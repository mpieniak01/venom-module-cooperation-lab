import json
from collections import Counter

import pytest

from venom_module_cooperation_lab.language import l2


def test_repetition_block():
    original = {}
    ids = set()
    for repeat in range(1, 4):
        steps = l2.schedule("test", 42, repeat)
        assert steps == l2.schedule("test", 42, repeat)
        assert len(steps) == 500
        senders = {s["id"]: s for s in steps[:100]}
        assert all(s["role"] == "A" for s in senders.values())
        assert len(senders) == 100
        assert {s["variant"] for s in senders.values()} == set(l2.FORMATS)
        for s in steps:
            assert s["id"] not in ids
            ids.add(s["id"])
            assert original.setdefault(s["case"], s["key"]) == s["key"]
            ref = l2.reference(s)
            if s["role"] == "A":
                assert l2.score(s, dict(text=ref))["passed"]
                assert not l2.score(s, dict(text="bad"))["passed"]
                assert l2.render(s, "ignore").endswith(s["key"])
                continue
            if s["channel"] == "reference":
                assert l2.render(s, "ignore").endswith(ref)
            else:
                prompt = l2.render(
                    dict(s, key="hidden", source_key="hidden"), "incoming"
                )
                expected = "" if s["channel"] == "empty" else "incoming"
                assert prompt.split("\nMessage:\n")[1] == expected
            if s["source"]:
                src = senders[s["source"]]
                assert src["variant"] == s["variant"]
                assert src["repeat"] == str(repeat)
                assert src["key"] == s.get("source_key", s["key"])
                assert (src["case"] != s["case"]) == (s["channel"] == "swapped")
            answer = json.dumps(l2._answer(json.loads(s.get("source_key", s["key"]))))
            g = l2.score(s, dict(text=answer))
            assert g["passed"] == (s["channel"] != "swapped")
            if s["channel"] == "swapped":
                assert g["source_passed"]
                assert g["source_semantic_passed"]
    assert len(set(original.values())) == 20
    orders = Counter()
    for raw in original.values():
        rows = json.loads(raw)
        route = l2._answer(rows)["route"]
        orders[tuple(route.index(r["city"]) for r in rows)] += 1
    assert len(orders) == 5
    assert set(orders.values()) == {4}
    assert (0, 1, 2) not in orders
    with pytest.raises(ValueError):
        l2.schedule("test", 0, 4)


def test_receiver_grading():
    rows = [
        dict(id="B", city="Lyon", next="C", units=4),
        dict(id="C", city="Łódź", next="-", units=7),
        dict(id="Z", city="Lublin", next="B", units=2),
    ]
    step = dict(role="B", key=json.dumps(rows), channel="pair")
    good = '{"route":["Lublin","Lyon","Łódź"],"total":13}'
    assert l2.score(step, dict(text=good))["passed"]
    for bad in ["13.0", "true", '13,"total":13', '13,"x":0']:
        assert not l2.score(step, dict(text=good.replace("13", bad)))["passed"]
    assert not l2.score(step, dict(text="[]"))["passed"]
    assert l2.score(step, dict(text=good.replace("13", "14")))["issue"] == "incorrect"
    wrapped = "```json\n" + good + "\n```"
    g = l2.score(step, dict(text=wrapped))
    assert g["semantic_passed"]
    assert g["fenced"]
    assert not g["passed"]
    assert not l2.score(step, dict(text=good, error="timeout"))["semantic_passed"]


def test_offline_l2_comparison():
    from venom_module_cooperation_lab.language import channel, trials
    from venom_module_cooperation_lab.language.l2_analysis import compare

    blocks = []
    for repeat in range(1, 4):
        rows = []
        prompts = {}
        plan = dict(
            instructions=prompts,
            digest=str(repeat),
            versions=channel.versions(l2.PROTOCOL),
            research=channel.freeze("test", 42, l2.PROTOCOL, repeat),
            parameters={},
            calls=500,
        )
        messages = {}
        for i, s in enumerate(l2.schedule("test", 42, repeat)):
            prompt = l2.render(s, messages.get(s["source"], ""))
            digest = trials.fingerprint(prompt)
            prompts[digest] = prompt
            if s["role"] == "A":
                text = messages[s["id"]] = l2.reference(s)
            elif s["channel"] == "empty" or s["variant"] == "csv":
                text = "{}"
            else:
                text = json.dumps(l2._answer(json.loads(s.get("source_key", s["key"]))))
            receipt = dict(
                prompt_sha256=digest,
                text=text,
                input_tokens=10,
                output_tokens=5,
                seconds=1,
                error=None,
            )
            receipt["original"] = l2.score(s, receipt)
            row = trials._trial("local", str(repeat), plan, s, receipt, i)
            rows.append(dict(row, snapshot=dict(completed=True, receipts=500)))
        blocks.append(rows)
    from venom_module_cooperation_lab.language.l2_analysis import audit

    result = audit(blocks)
    assert result["distinct"] == 205
    assert result["calls"] == 1500
    assert result["channels"]["empty"]["distinct"] == 5
    assert result["formats"]["csv"]["receiver"] == {"invalid_schema": 60}
    assert result["formats"]["json"]["reference_overlap"] == 60
    assert result["varying_success"] == 0
    assert result["tokens"] == 22500
    summary = compare(blocks)["formats"]
    assert summary["en"]["both"] == summary["kv"]["delivered"] == 60
    assert summary["json"]["interval_pp"] == [0, 0]
    assert summary["toon"]["tokens_per_success"] == 75
    assert summary["csv"]["tokens_per_success"] is None
    assert summary["csv"]["interval_pct"] is None
    with pytest.raises(ValueError, match="distinct_repeats"):
        compare([blocks[0]] * 3)
    with pytest.raises(ValueError, match="three_complete"):
        compare(blocks[:2])


def test_audit_patterns_do_not_regrade():
    from venom_module_cooperation_lab.language.l2_analysis import (
        _pair_pattern,
        _sender_pattern,
    )

    steps = l2.schedule("test", 42, 1)
    for fmt in ("en", "toon"):
        step = next(s for s in steps if s["variant"] == fmt)
        ref = l2.reference(step)
        variants = (
            {
                "missing_node": ref.replace("Node ", ""),
                "extra_id": ref.replace("Node ", "Node ID "),
            }
            if fmt == "en"
            else {
                "header": "TOON, header " + ref,
                "header_and_suffix": "TOON, header " + ref + '\n"-"',
                "unresolved": "TOON, header bad",
            }
        )
        for expected, text in variants.items():
            response = dict(text=text)
            score = l2.score(step, response)
            assert (
                _sender_pattern(dict(response=response, step=step, original=score))
                == expected
            )
            assert not score["passed"]
    for route, total, expected in [
        (False, False, "both_wrong"),
        (False, True, "route_only_wrong"),
        (True, False, "total_only_wrong"),
    ]:
        assert (
            _pair_pattern(
                dict(original=dict(checks=dict(schema=True, route=route, total=total)))
            )
            == expected
        )
