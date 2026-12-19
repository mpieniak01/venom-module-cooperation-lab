"""Independent receiver probes. No labels or expected answers in the envelope."""

import json
import re
from dataclasses import dataclass, replace
from functools import cache
from importlib.resources import files

from .cases import CASES, PAIRED, SCALE, Case, timeout_rows
from .notation import BENCH, FILTERED, notation

LIBRARY_FORMATS = ("lib_toon", "lib_json")
REFERENCES = ("ref_en", "ref_json", *LIBRARY_FORMATS)


@cache
def _fixtures() -> dict[str, list[dict[str, str]]]:
    return json.loads(files(__package__).joinpath("fixtures.json").read_text("utf-8"))


@dataclass(frozen=True)
class Probe:
    english: str
    structured: str
    changes: dict[str, tuple[str, str]]


PROBES = {
    "caps_table": Probe(
        "Output token limits: huginn 256, rwkv7 {1024|512}, hrm 256.",
        '{"rows":[{"key":"huginn","value":256},{"key":"rwkv7","value":{1024|512}},'
        '{"key":"hrm","value":256}]}',
        {"rwkv7": ("512tok", "512")},
    ),
    "storage_table": Probe(
        "Storage in MiB: run 2, reserve {64|32}, database 512.",
        '{"rows":[{"key":"run","value":2},{"key":"reserve","value":{64|32}},'
        '{"key":"database","value":512}]}',
        {"reserve": ("32MiB", "32")},
    ),
    "eval_table": Probe(
        "Evaluation defaults: context_tokens 2048, output_tokens 128, "
        "timeout_seconds {30|60}.",
        '{"rows":[{"key":"context_tokens","value":2048},'
        '{"key":"output_tokens","value":128},'
        '{"key":"timeout_seconds","value":{30|60}}]}',
        {"timeout_seconds": ("60s", "60")},
    ),
    "turns_table": Probe(
        "Default turns: operator_review {6|8}, tic_tac_toe 9, dialog 8.",
        '{"rows":[{"key":"operator_review","value":{6|8}},'
        '{"key":"tic_tac_toe","value":9},{"key":"dialog","value":8}]}',
        {"operator_review": ("8turns", "8")},
    ),
    "stream": Probe(
        "Replace the whole text on each snapshot. Use the generating label "
        "for blank input. Update {immediately|after a delay}.",
        '{"snapshot":"replace whole text","blank":"generating '
        'label","update":"{immediate|delayed}"}',
        {"timing": ("delayed", "schedule")},
    ),
    "profile": Probe(
        "Save once. Lock only {unscoped profile writes|scoped notes "
        "including embedding}. Save the other kind outside the lock.",
        '{"save_count":1,"lock_only":"{unscoped profile writes|scoped '
        'notes including embedding}","other":"unlocked"}',
        {"inside": ("notes", "True"), "outside": ("profile", "False")},
    ),
    "omni": Probe(
        "Try {native Omni then OpenRouter|OpenRouter then native Omni}, "
        "then personality greeting, then local fallback.",
        '{"order":["{native Omni","OpenRouter|OpenRouter","native '
        'Omni}","personality greeting","local fallback"]}',
        {"first": ("cloud", "openrouter"), "second": ("native", "omni")},
    ),
    "attention": Probe(
        "Use eager audio attention on E4B, {eager|SDPA} on Bolt and SDPA "
        "elsewhere including Unified 12B.",
        '{"audio":{"E4B":"eager","Bolt":"{eager|sdpa}","Unified1'
        '2B":"sdpa","other":"sdpa"}}',
        {"Bolt": ("default", "sdpa")},
    ),
    "host": Probe(
        "Minimum GPU VRAM 24 GB, system RAM 32 GB, disk 100 GB. A VM is "
        "{required|optional}.",
        '{"min_GB":{"GPU_VRAM":24,"system_RAM":32,"disk":100},"V'
        'M_required":{true|false}}',
        {"VM": ("optional", "False")},
    ),
    "smoke": Probe(
        "Take the first 32 training and 8 validation smoke samples. Reject "
        "if {either set is|both sets are} too short.",
        '{"first_smoke_samples":{"training":32,"validation":8},"'
        'reject_shortage":"{either set|both sets only}"}',
        {"shortage": ("both", "and")},
    ),
    "host_rows": Probe(
        "Offer, GPU GB, RAM GB, disk GB, VM, admission: "
        "A 24 32 100 yes {allow|deny}; B 24 31 100 yes deny; "
        "C 32 64 200 no deny; D 48 64 100 yes allow; E 24 32 99 yes deny; "
        "F 23 64 200 yes deny.",
        '[{"id":"A","vramGB":24,"ramGB":32,"diskGB":100,"vm":true,'
        '"admit":{true|false}},'
        '{"id":"B","vramGB":24,"ramGB":31,"diskGB":100,"vm":true,"admit":false},'
        '{"id":"C","vramGB":32,"ramGB":64,"diskGB":200,"vm":false,"admit":false},'
        '{"id":"D","vramGB":48,"ramGB":64,"diskGB":100,"vm":true,"admit":true},'
        '{"id":"E","vramGB":24,"ramGB":32,"diskGB":99,"vm":true,"admit":false},'
        '{"id":"F","vramGB":23,"ramGB":64,"diskGB":200,"vm":true,"admit":false}]',
        {"A": ("reject", "False")},
    ),
    "routing_rows": Probe(
        "Request, Omni available, cloud selected, greeting, handler: "
        "A yes no yes {Omni|personality}; B no yes yes OpenRouter; "
        "C no no yes personality; D no no no local; E no yes no OpenRouter; "
        "F yes no no Omni.",
        '[{"id":"A","omniAvailable":true,"cloudSelected":false,"greeting":true,'
        '"route":"{Omni|personality}"},'
        '{"id":"B","omniAvailable":false,"cloudSelected":true,"greeting":true,'
        '"route":"OpenRouter"},'
        '{"id":"C","omniAvailable":false,"cloudSelected":false,"greeting":true,'
        '"route":"personality"},'
        '{"id":"D","omniAvailable":false,"cloudSelected":false,"greeting":false,'
        '"route":"local"},'
        '{"id":"E","omniAvailable":false,"cloudSelected":true,"greeting":false,'
        '"route":"OpenRouter"},'
        '{"id":"F","omniAvailable":true,"cloudSelected":false,"greeting":false,'
        '"route":"Omni"}]',
        {"A": ("greeting", "personality")},
    ),
    "audio_rows": Probe(
        "Model, component, attention: E4B default sdpa; E4B audio eager; "
        "Bolt default sdpa; Bolt audio {eager|sdpa}; Unified12B default sdpa; "
        "Unified12B audio sdpa.",
        '[{"model":"E4B","component":"default","mode":"sdpa"},'
        '{"model":"E4B","component":"audio","mode":"eager"},'
        '{"model":"Bolt","component":"default","mode":"sdpa"},'
        '{"model":"Bolt","component":"audio","mode":"{eager|sdpa}"},'
        '{"model":"Unified12B","component":"default","mode":"sdpa"},'
        '{"model":"Unified12B","component":"audio","mode":"sdpa"}]',
        {"Bolt_audio": ("standard", "sdpa")},
    ),
}


def _queue_probe(size: int) -> Probe:
    rows = timeout_rows(size)
    data = {"rows": [{"key": k, "value": v} for k, v in rows]}
    template = json.dumps(data, separators=(",", ":")).replace(
        '"q01","value":60', '"q01","value":{60|30}'
    )
    return Probe(
        "Timeouts in seconds: "
        + ", ".join(f"{k} {v}" for k, v in rows).replace("q01 60", "q01 {60|30}")
        + ".",
        template,
        {"q01": ("30s", "30")},
    )


PROBES.update({key: _queue_probe(size) for key, size in SCALE.items()})


def reference(key: str, variant: str) -> tuple[Case, str]:
    case = CASES[key]
    if variant in BENCH + FILTERED:
        return case, notation(key, variant)
    base = variant.removesuffix("_flip")
    if base not in REFERENCES:
        return case, case.requirement if variant == "full" else ""
    probe = PROBES[key]
    flipped = variant != base
    if base in LIBRARY_FORMATS:
        text = _fixtures()[key][int(flipped)][base]
    else:
        template = probe.english if base == "ref_en" else probe.structured
        text = re.sub(
            r"\{([^{}|]+)\|([^{}|]+)\}", r"\2" if flipped else r"\1", template
        )
    if flipped:
        case = replace(
            case,
            criteria=tuple(
                replace(
                    c,
                    meaning=probe.changes[c.name][0],
                    solution=probe.changes[c.name][1],
                )
                if c.name in probe.changes
                else c
                for c in case.criteria
            ),
        )
    return case, text


def diagnostic(case: Case, text: str, *, patch: bool) -> bool:
    """Full match only. Never infer a missing value or ignore extra text."""
    if len(text) > 512:
        return False
    values = [re.escape(c.solution if patch else c.meaning) for c in case.criteria]
    keys = [
        f"_{i}_" if patch else re.escape(c.name) for i, c in enumerate(case.criteria, 1)
    ]
    named = [
        rf"{key}\s*[:=]\s*{value}" for key, value in zip(keys, values, strict=True)
    ]
    separator = r"(?:\s+|\s*[,;]\s*)"
    return any(
        re.fullmatch(separator.join(parts), text.strip()) for parts in (values, named)
    )


def _paired_probe(key: str, values: dict[str, int]) -> Probe:
    case = CASES[key]
    target = case.criteria[0]
    options = target.fragments.split("/")
    index = (options.index(target.solution) + 1) % len(options)
    alternate = options[index]
    choice = "{" + target.solution + "|" + alternate + "}"
    rows = [{"key": k, "value": v} for k, v in values.items()]
    template = json.dumps({"rows": rows}, separators=(",", ":"))
    prefix = f'"{target.name}","value":'
    return Probe(
        case.requirement.replace(
            f"{target.name} {target.solution}", f"{target.name} {choice}"
        ),
        template.replace(prefix + target.solution, prefix + choice),
        {target.name: (target.concepts.split("/")[index], alternate)},
    )


PROBES.update({key: _paired_probe(key, values) for key, values in PAIRED.items()})
