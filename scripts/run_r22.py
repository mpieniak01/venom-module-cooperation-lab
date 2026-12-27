"""Explicit offline R22 experiment with the host's runtime admission and storage."""

import json
import math
import os
import tempfile
import time
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from venom_module_cooperation_lab.adapters.base import (
    ChatMessage,
    GenerationParameters,
    ModelSpec,
)
from venom_module_cooperation_lab.adapters.ollama import (
    OllamaAdapter,
    backend_model_idle,
)
from venom_module_cooperation_lab.language.blind_cases import cases
from venom_module_cooperation_lab.language.blind_policy import Receipt
from venom_module_cooperation_lab.language.blind_study import collect, score

DIGEST = "dc35e8d9c6061baa6f0fa870975ab6932e2542b579b13ea0f199fa4bb7300c9c"
SPEC = ModelSpec(
    model_id="ollama-c8bb6d0afb0c3669acdd2037b8651056a4bf08aecbe0b4e9c6a335e50d1cbf0e",
    architecture="gemma4",
    provider="ollama",
    artifact="gemma4:e4b",
    revision=DIGEST,
    digest=DIGEST,
    tokenizer_hash="bundled-in-gguf-covered-by-model-digest",
    template_hash="b507b9c2f6ca642bffcd06665ea7c91f235fd32daeefdf875a0f938db05fb315",
    runtime="ollama==0.40.14",
    quantization="Q4_K_M",
)
PARAMS = GenerationParameters(
    max_new_tokens=32,
    max_context_tokens=8192,
    temperature=0,
    top_p=1,
    seed=42,
    session_protocol="sal-w1",
)


def generate(adapter: OllamaAdapter, prompt: str) -> Receipt:
    adapter.reset()
    result = adapter.generate(
        "B", [ChatMessage("user", prompt)], PARAMS, time.monotonic() + 120
    )
    if (
        result.stop_reason != "stop"
        or not result.quiescent
        or type(result.input_tokens) is not int
        or result.input_tokens <= 0
        or type(result.output_tokens) is not int
        or not 0 < result.output_tokens <= 32
        or result.input_tokens + result.output_tokens > 8192
        or not math.isfinite(result.generation_s)
        or not 0 <= result.generation_s <= 120
    ):
        raise RuntimeError("incomplete or out-of-budget generation")
    return Receipt(
        result.text, result.input_tokens, result.output_tokens, result.generation_s
    )


def experiment(admission, run_id: str) -> dict:
    if not admission.enabled or not admission.claim_offline_host():
        raise RuntimeError("requires exclusive offline admission")
    lease = admission.acquire(
        owner="cooperation_lab", engine="ollama", run_id=run_id, model=SPEC.model_id
    )
    try:
        if not backend_model_idle(SPEC.artifact):
            raise RuntimeError("requires empty Ollama daemon")
        adapter = OllamaAdapter(SPEC, lease)
        try:
            if (
                adapter.load(time.monotonic() + 120)["quantization"]
                != SPEC.quantization
            ):
                raise RuntimeError("model quantization mismatch")
            items = cases()
            run = collect(items, lambda prompt: generate(adapter, prompt))
        finally:
            # The adapter enters the lease cleanup context itself.
            if not adapter.close() or not adapter.is_quiescent():
                raise RuntimeError("runtime cleanup failed")
    finally:
        if not lease.release():
            raise RuntimeError("lease release failed")
    return {
        "model": asdict(SPEC),
        "parameters": asdict(PARAMS),
        "case_hash": sha256(
            json.dumps([asdict(c) for c in items], sort_keys=True).encode()
        ).hexdigest(),
        "summary": score(items, run),
        "observations": {
            k: {arm: asdict(obs) for arm, obs in row.items()} for k, row in run.items()
        },
    }


def save_report(path: Path, report: dict) -> None:
    # Publish only a complete, private report, without replacing an earlier run.
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".r22-", delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, allow_nan=False)
            handle.close()
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    from venom_core.core.module_data_policy import (
        ensure_module_mutation_allowed,
        resolve_module_data_root,
    )
    from venom_core.services.runtime_admission import get_runtime_admission

    ensure_module_mutation_allowed(
        module_id="cooperation_lab", operation_name="r22_report"
    )
    folder = Path(resolve_module_data_root(module_id="cooperation_lab")) / "reports"
    if folder.is_symlink() or not folder.is_dir():
        raise RuntimeError("requires existing local reports directory")
    run_id = "language-" + uuid4().hex
    report = experiment(get_runtime_admission(), run_id)
    path = folder / f"r22-{run_id}.json"
    save_report(path, report)
    print(path.name)
    print(json.dumps(report["summary"]["total"], indent=2))


if __name__ == "__main__":
    main()
