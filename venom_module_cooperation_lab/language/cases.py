"""Frozen W1 pilot: reduced Venom regressions, constrained code completion.

Every slot is a single identifier or integer literal. Only compare strings against
trusted fragments. Never run, interpolate, or parse model output as host code.
B1 checks recognition in a closed vocabulary, B2 checks a constrained patch.
These scores do not estimate unconstrained prose or repository patch quality.
"""

from dataclasses import dataclass, replace

TOKEN_OPTIONS = "256/512/1024"
TURN_OPTIONS = "6/8/9"


@dataclass(frozen=True)
class Criterion:
    name: str
    concepts: str
    meaning: str
    fragments: str
    solution: str


@dataclass(frozen=True)
class Case:
    title: str
    source: str
    requirement: str
    code: str
    criteria: tuple[Criterion, ...]

    @property
    def interpret_instruction(self) -> str:
        options = "; ".join(f"{c.name}: {c.concepts}/unknown" for c in self.criteria)
        return (
            "Interpret the requested behavior. Choose one label per field "
            "in order, unknown if unspecified. Return only the labels separated "
            f"by spaces. {options}"
        )

    @property
    def patch_instruction(self) -> str:
        options = "; ".join(
            f"_{i}_: {c.fragments}" for i, c in enumerate(self.criteria, 1)
        )
        return (
            "Complete the code. Return only the replacement tokens for the "
            "numbered holes in numeric order, separated by spaces. "
            f"Choose one token per hole. {options}"
        )

    def interpret(self, text: str) -> dict[str, bool]:
        return self._check(text, patch=False)

    def grade(self, text: str) -> dict[str, bool]:
        return self._check(text, patch=True)

    def _check(self, text: str, *, patch: bool) -> dict[str, bool]:
        tokens = text.split(maxsplit=len(self.criteria)) if len(text) <= 512 else []
        if len(tokens) != len(self.criteria):
            return {"format": False, **{c.name: False for c in self.criteria}}
        result = {"format": True}
        for c, token in zip(self.criteria, tokens, strict=True):
            allowed = c.fragments if patch else c.concepts + "/unknown"
            if token not in allowed.split("/"):
                result["format"] = False
            result[c.name] = token == (c.solution if patch else c.meaning)
        return result


def _quantity(name: str, unit: str, choices: str, value: int) -> Criterion:
    labels = "/".join(option + unit for option in choices.split("/"))
    return Criterion(name, labels, f"{value}{unit}", choices, str(value))


CASES: dict[str, Case] = {
    "stream": Case(
        "ConversationBubble",
        "2f7df61d",
        "Show each complete text snapshot immediately, replacing even corrected "
        "text. For a whitespace-only or empty snapshot show the generating label.",
        """// render updates immediately; schedule delays the update.
const appended = previous + text;
const first = text.slice(0, 1);
_1_(text.trim() ? _2_ : _3_);""",
        (
            Criterion("timing", "delayed/now", "now", "render/schedule", "render"),
            Criterion(
                "update",
                "replace/append/initial",
                "replace",
                "appended/first/text",
                "text",
            ),
            Criterion(
                "blank",
                "preserve/placeholder/clear",
                "placeholder",
                "previous/generating/text",
                "generating",
            ),
        ),
    ),
    "profile": Case(
        "Operator preferences",
        "1984bc30",
        "Save scoped notes including their embedding outside the profile lock. "
        "Keep unscoped profile writes inside the lock. Save only once.",
        """# scope is a string; save computes embeddings for scoped notes.
with profile_lock:
    if bool(scope) is _1_:
        return save(values, scope)
if bool(scope) is _2_:
    return save(values, scope)""",
        (
            Criterion(
                "inside",
                "profile/notes",
                "profile",
                "True/False",
                "False",
            ),
            Criterion(
                "outside",
                "profile/notes",
                "notes",
                "True/False",
                "True",
            ),
        ),
    ),
    "omni": Case(
        "Chat routing",
        "6a2739af",
        "Check the Omni native handler before OpenRouter. Only then try "
        "the personality greeting, even for local greetings. Keep the generic "
        "local fallback last.",
        """# Each handler returns None if inapplicable.
for handler in (_1_, _2_, _3_):
    result = await handler(request)
    if result is not None:
        return result
return await local(request)""",
        tuple(
            Criterion(
                position,
                "greeting/cloud/native",
                meaning,
                "openrouter/personality/omni",
                solution,
            )
            for position, meaning, solution in (
                ("first", "native", "omni"),
                ("second", "cloud", "openrouter"),
                ("third", "greeting", "personality"),
            )
        ),
    ),
    "attention": Case(
        "Audio attention",
        "23a0ab63",
        "Force eager audio attention only for E4B and Bolt. Keep SDPA "
        "for everything else, including Unified 12B.",
        """audio = {E4B: "_1_", BOLT: "_2_", UNIFIED_12B: "_3_"}
mode = audio.get(model, "sdpa")
if mode == "sdpa":
    return "sdpa"
return {"": "sdpa", "audio_config": mode}""",
        tuple(
            Criterion(name, "default/override", meaning, "eager/sdpa", mode)
            for name, meaning, mode in (
                ("E4B", "override", "eager"),
                ("Bolt", "override", "eager"),
                ("Unified12B", "default", "sdpa"),
            )
        ),
    ),
    "host": Case(
        "Host requirements",
        "d27c97bf",
        "Set the minimum host RAM to 32 GB, GPU VRAM to 24 GB and disk "
        "space to 100 GB. Require a virtual machine.",
        """requirements = {
    "gpu_vram_gb": _1_, "ram_gb": _2_,
    "disk_gb": _3_, "vm_required": _4_,
}""",
        (
            Criterion("VRAM", "16GB/24GB/32GB", "24GB", "16/24/32", "24"),
            Criterion("RAM", "24GB/32GB/64GB", "32GB", "24/32/64", "32"),
            Criterion("disk", "50GB/100GB/200GB", "100GB", "50/100/200", "100"),
            Criterion("VM", "required/optional", "required", "False/True", "True"),
        ),
    ),
    "smoke": Case(
        "Smoke subset",
        "fe55f900",
        "Take the first 32 training and first 8 validation examples from "
        "their respective smoke subsets. Reject a shortage in either subset.",
        """train_size, val_size = _1_, _2_
train = smoke_subset(domain_train)[:train_size]
validation = smoke_subset(domain_val)[:val_size]
if len(train) < train_size _3_ len(validation) < val_size:
    raise ValueError("granite_smoke_sample_count")""",
        (
            Criterion("training", "8/32/64", "32", "8/32/64", "32"),
            Criterion("validation", "8/16/32", "8", "8/16/32", "8"),
            Criterion("shortage", "both/either", "either", "or/and", "or"),
        ),
    ),
    "host_rows": Case(
        "Host admission table",
        "d27c97bf",
        "Implement admission for these offers. Preserve every record and field. "
        "Columns: id, vramGB, ramGB, diskGB, vm, admit. "
        "A 24 32 100 yes yes; B 24 31 100 yes no; C 32 64 200 no no; "
        "D 48 64 100 yes yes; E 24 32 99 yes no; F 23 64 200 yes no.",
        """# Admission lookup by offer ID
admit = {"A": _1_, "B": _2_, "C": _3_, "D": _4_, "E": _5_, "F": _6_}""",
        tuple(
            Criterion(
                key, "admit/reject", "admit" if ok else "reject", "False/True", str(ok)
            )
            for key, ok in zip(
                "ABCDEF", (True, False, False, True, False, False), strict=True
            )
        ),
    ),
    "routing_rows": Case(
        "Chat dispatch table",
        "6a2739af",
        "Implement dispatch for these requests. Preserve every record and field. "
        "Columns: id, omniAvailable, cloudSelected, greeting, route. "
        "A yes no yes Omni; B no yes yes OpenRouter; C no no yes personality; "
        "D no no no local; E no yes no OpenRouter; F yes no no Omni.",
        """# Dispatch by request ID
route = {"A": _1_, "B": _2_, "C": _3_, "D": _4_, "E": _5_, "F": _6_}""",
        tuple(
            Criterion(
                key,
                "cloud/native/greeting/fallback",
                meaning,
                "local/personality/omni/openrouter",
                solution,
            )
            for key, meaning, solution in (
                ("A", "native", "omni"),
                ("B", "cloud", "openrouter"),
                ("C", "greeting", "personality"),
                ("D", "fallback", "local"),
                ("E", "cloud", "openrouter"),
                ("F", "native", "omni"),
            )
        ),
    ),
    "audio_rows": Case(
        "Attention configuration table",
        "23a0ab63",
        "Implement attention modes. Preserve every record and field. "
        "Columns: model, component, mode. "
        "E4B default sdpa; E4B audio eager; Bolt default sdpa; Bolt audio eager; "
        "Unified12B default sdpa; Unified12B audio sdpa.",
        """# Lookup by model, then component
modes = {
    "E4B": {"default": "_1_", "audio": "_2_"},
    "Bolt": {"default": "_3_", "audio": "_4_"},
    "Unified12B": {"default": "_5_", "audio": "_6_"},
}""",
        tuple(
            Criterion(key, "standard/override", meaning, "sdpa/eager", solution)
            for key, meaning, solution in (
                ("E4B_default", "standard", "sdpa"),
                ("E4B_audio", "override", "eager"),
                ("Bolt_default", "standard", "sdpa"),
                ("Bolt_audio", "override", "eager"),
                ("Unified12B_default", "standard", "sdpa"),
                ("Unified12B_audio", "standard", "sdpa"),
            )
        ),
    ),
    "caps_table": Case(
        "Output token caps",
        "model_limits.py::output_token_limit",
        "Set token limits from three rows (key, value). "
        "huginn 256; rwkv7 1024; hrm 256.",
        'token_caps = {"rwkv7": _1_, "hrm": _2_, "huginn": _3_}',
        (
            _quantity("rwkv7", "tok", TOKEN_OPTIONS, 1024),
            _quantity("hrm", "tok", TOKEN_OPTIONS, 256),
            _quantity("huginn", "tok", TOKEN_OPTIONS, 256),
        ),
    ),
    "storage_table": Case(
        "Storage limits in MiB",
        "limits.py::Limits",
        "Set MiB limits from three rows (key, value). run 2; reserve 64; database 512.",
        'limits_mib = {"database": _1_, "run": _2_, "reserve": _3_}',
        (
            _quantity("database", "MiB", "128/256/512", 512),
            _quantity("run", "MiB", "1/2/4", 2),
            _quantity("reserve", "MiB", "32/64/128", 64),
        ),
    ),
    "eval_table": Case(
        "Game evaluation defaults",
        "evaluation/config.py::EvaluationRequest",
        "Set evaluation defaults from three rows (key, value). "
        "context_tokens 2048; output_tokens 128; timeout_seconds 30.",
        'defaults = {"output_tokens": _1_, "timeout_seconds": _2_, '
        '"context_tokens": _3_}',
        (
            _quantity("output_tokens", "tok", "64/128/256", 128),
            _quantity("timeout_seconds", "s", "30/60/90", 30),
            _quantity("context_tokens", "tok", "1024/2048/4096", 2048),
        ),
    ),
    "turns_table": Case(
        "Default turn budgets",
        "run_config.py::RunRequest",
        "Set default turn budgets from three rows (key, value). "
        "operator_review 6; tic_tac_toe 9; dialog 8.",
        'turns = {"tic_tac_toe": _1_, "dialog": _2_, "operator_review": _3_}',
        (
            _quantity("tic_tac_toe", "turns", TURN_OPTIONS, 9),
            _quantity("dialog", "turns", TURN_OPTIONS, 8),
            _quantity("operator_review", "turns", TURN_OPTIONS, 6),
        ),
    ),
}


# Keep the requested keys and code identical as the number of distractors grows.
SCALE = {f"scale_{size}": size for size in (3, 10, 25, 50)}


def timeout_rows(size: int) -> list[tuple[str, int]]:
    rows = [
        (f"q{i:02}", (15, 30, 60)[(7 * i + i // 3) % 3]) for i in range(4, size + 1)
    ]
    rows.insert(len(rows) // 2, ("q01", 60))
    return [("q03", 30), *rows, ("q02", 15)]


for _key, _size in SCALE.items():
    CASES[_key] = Case(
        f"Queue timeouts · {_size}",
        "evaluation/config.py::EvaluationRequest",
        "Preserve all queue timeout rows in order (key, value in seconds). "
        + ", ".join(f"{k} {v}" for k, v in timeout_rows(_size))
        + ".",
        'timeouts_s = {"q01": _1_, "q02": _2_, "q03": _3_}',
        tuple(
            _quantity(k, "s", "15/30/60", v)
            for k, v in (("q01", 60), ("q02", 15), ("q03", 30))
        ),
    )


# Each pair keeps the code stable while changing row positions and all three answers.
PAIRED: dict[str, dict[str, int]] = {}


def _paired_case(
    key: str,
    title: str,
    unit: str,
    options: str,
    code: str,
    targets: tuple[str, str, str],
    **values: int,
) -> None:
    PAIRED[key] = values
    CASES[key] = Case(
        f"{title} · {key[-1].upper()}",
        "W1 synthetic configuration",
        f"Preserve every {title.lower()} entry in order ({unit}). "
        + ", ".join(f"{k} {v}" for k, v in values.items())
        + ".",
        code,
        tuple(_quantity(k, unit, options, values[k]) for k in targets),
    )


for _variant, _values in (
    (
        "a",
        {
            "index": 2,
            "cache": 8,
            "import_csv": 4,
            "audit": 2,
            "export_csv": 8,
            "render": 4,
        },
    ),
    (
        "b",
        {
            "render": 2,
            "audit": 8,
            "cache": 4,
            "index": 8,
            "export_csv": 4,
            "import_csv": 2,
        },
    ),
):
    _paired_case(
        f"paired_workers_{_variant}",
        "Pool sizes",
        "workers",
        "2/4/8",
        "pools = Pools(export_csv=_1_, index=_2_, render=_3_)",
        ("export_csv", "index", "render"),
        **_values,
    )

for _variant, _values in (
    (
        "a",
        {
            "login": 100,
            "docs": 50,
            "orders": 200,
            "feed": 50,
            "profile": 100,
            "search": 200,
            "cart": 50,
            "upload": 200,
            "status": 100,
            "billing": 50,
            "checkout": 100,
            "inbox": 50,
        },
    ),
    (
        "b",
        {
            "profile": 200,
            "inbox": 100,
            "upload": 50,
            "search": 50,
            "docs": 100,
            "status": 50,
            "checkout": 200,
            "login": 50,
            "billing": 100,
            "feed": 200,
            "cart": 100,
            "orders": 50,
        },
    ),
):
    _paired_case(
        f"paired_latency_{_variant}",
        "Latency budgets",
        "ms",
        "50/100/200",
        "search_ms, inbox_ms, login_ms = _1_, _2_, _3_",
        ("search", "inbox", "login"),
        **_values,
    )

for _variant, _values in (
    (
        "a",
        {
            "logs": 7,
            "builds": 14,
            "traces": 28,
            "reports": 7,
            "metrics": 28,
            "events": 14,
            "uploads": 7,
            "dumps": 28,
            "errors": 14,
            "sessions": 7,
            "drafts": 14,
            "exports": 7,
            "snapshots": 28,
            "notes": 7,
            "scans": 14,
            "previews": 7,
            "images": 14,
            "backups": 28,
        },
    ),
    (
        "b",
        {
            "dumps": 14,
            "drafts": 7,
            "exports": 28,
            "scans": 7,
            "reports": 14,
            "backups": 7,
            "errors": 28,
            "builds": 7,
            "logs": 14,
            "snapshots": 7,
            "uploads": 28,
            "images": 7,
            "sessions": 28,
            "notes": 14,
            "events": 7,
            "previews": 28,
            "traces": 14,
            "metrics": 7,
        },
    ),
):
    _paired_case(
        f"paired_retention_{_variant}",
        "Retention periods",
        "days",
        "7/14/28",
        'days.update({"backups": _1_, "logs": _2_, "drafts": _3_})',
        ("backups", "logs", "drafts"),
        **_values,
    )


# Follow-up control: only the sender wording changes. Keep the failed originals.
for _variant in ("a", "b"):
    _source = f"paired_workers_{_variant}"
    _key = f"paired_pools_{_variant}"
    PAIRED[_key] = PAIRED[_source].copy()
    CASES[_key] = replace(
        CASES[_source],
        title=f"Pool sizes · separate unit · {_variant.upper()}",
        requirement=(
            "Unit of measurement: workers. Do not include the unit as a key. "
            "Preserve the following six pool names and counts in order.\n"
            + "\n".join(f"{k} {v}" for k, v in PAIRED[_key].items())
        ),
    )


# Keep the entire sender prompt and data fixed, vary only the B code fragment.
for _variant in ("a", "b"):
    _source = f"paired_retention_{_variant}"
    _key = f"paired_days_{_variant}"
    PAIRED[_key] = PAIRED[_source].copy()
    CASES[_key] = replace(
        CASES[_source],
        title=f"Retention periods · assignment · {_variant.upper()}",
        code="backups_days, logs_days, drafts_days = _1_, _2_, _3_",
    )
