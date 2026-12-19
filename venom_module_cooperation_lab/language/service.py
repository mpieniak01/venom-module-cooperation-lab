"""Sequential W1 calls with isolated contexts and per-model host admission."""

import asyncio
import hashlib
import json
import time
from dataclasses import asdict, replace
from itertools import groupby
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from venom_core.services.runtime_admission import RuntimeAdmissionError

from ..adapters.base import ChatMessage, GenerationParameters, ModelAdapter
from ..errors import LabError
from ..runner import MODEL_IDENTITY_FIELDS, LabRunner
from .cases import CASES, PAIRED, SCALE
from .hybrid import delivered, paired_messages, serialize_queues
from .protocol import VARIANTS, plan, prompt, report
from .reports import local_issue
from .store import LanguageStore, State

PARAMS = GenerationParameters(
    max_new_tokens=192,
    max_context_tokens=8192,
    temperature=0,
    top_p=1,
    seed=42,
    session_protocol="sal-w1",
)


class Matrix(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    models: list[str] = Field(min_length=1, max_length=2)
    cases: list[str] = Field(min_length=1, max_length=len(CASES))
    variants: list[str] = Field(min_length=1, max_length=len(VARIANTS))

    max_new_tokens: Literal[192, 768] = 192
    single_field: bool = False

    def config(self) -> dict[str, Any]:
        return self.model_dump(exclude={"digest"}, exclude_defaults=True)

    def steps(self) -> list[dict[str, str]]:
        return plan(
            self.models, self.cases, self.variants, single_field=self.single_field
        )


class Start(Matrix):
    digest: str = Field(pattern="^[0-9a-f]{64}$")


def fingerprint(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class LanguageService:
    def __init__(self, runner: LabRunner):
        self.runner = runner
        self.store = LanguageStore(runner.store)
        self.active: State | None = None
        self.task: asyncio.Task[None] | None = None
        self.closed = False
        self.pending_cleanup: tuple[Any, ModelAdapter] | None = None

    def models(self) -> list[State]:
        return [
            {**m, "display_name": m["artifact"]}
            for m in self.runner.models()
            if m["provider"] == "ollama" and m.get("can_run", m["qualified"])
        ]

    def preview(self, matrix: Matrix) -> State:
        config = matrix.config()
        try:
            steps = matrix.steps()
        except ValueError as exc:
            raise LabError("invalid_language_matrix", 422) from exc
        catalog = {m["model_id"]: m for m in self.models()}
        if set(matrix.models).difference(catalog):
            raise LabError("model_unavailable")
        identities = {
            mid: {k: catalog[mid].get(k) for k in MODEL_IDENTITY_FIELDS}
            for mid in matrix.models
        }
        signature = {
            "protocol": "sal-w1",
            "config": config,
            "identities": identities,
            "parameters": asdict(replace(PARAMS, max_new_tokens=matrix.max_new_tokens)),
            "fixtures": fingerprint([asdict(CASES[c]) for c in matrix.cases]),
            "prompts": fingerprint([(s, prompt(s, "<raw>")) for s in steps]),
        }
        return {
            **signature,
            "digest": fingerprint(signature),
            "calls": len(steps),
            "comparisons": sum(
                s["role"] == "B2" and s.get("last", "1") == "1" for s in steps
            ),
        }

    def snapshot(self, rid: str) -> State:
        state = self.store.get(rid)
        return {**state, "report": report(state["steps"], state["results"])}

    def start(self, payload: Start, key: str) -> State:
        previous = self.store.find(key, by_key=True)
        if previous:
            if previous["digest"] != payload.digest or previous["config"] != (
                payload.config()
            ):
                raise LabError("idempotency_conflict")
            return self.snapshot(previous["id"])
        preview = self.preview(payload)
        if preview["digest"] != payload.digest:
            raise LabError("language_plan_changed")
        state = {
            **preview,
            "id": uuid4().hex,
            "created": time.time(),
            "done": 0,
            "steps": payload.steps(),
            "results": {},
        }
        return self._launch(state, key)

    def resume(self, rid: str) -> State:
        state = self.store.get(rid)
        if state["status"] not in {"stopped", "failed"}:
            raise LabError("invalid_state")
        if any(r.get("error") for r in state["results"].values()):
            raise LabError("invalid_receipt_requires_new_plan")
        if self.preview(Matrix(**state["config"]))["digest"] != state["digest"]:
            raise LabError("language_plan_changed")
        return self._launch(state, None)

    def _launch(self, state: State, key: str | None) -> State:
        if (
            self.closed
            or self.active
            or (self.runner.admission.snapshot()["status"] != "available")
        ):
            raise LabError("runtime_busy")
        state.update(status="running", error=None)
        self.store.save(state, key=key)
        self.active = state
        self.task = self.runner._own(asyncio.create_task(self._run(state)))
        return self.snapshot(state["id"])

    def stop(self, rid: str) -> State:
        if self.active and self.active["id"] == rid:
            self.active["status"] = "stopping"
            self.store.save(self.active)
        return self.snapshot(rid)

    async def close(self) -> None:
        self.closed = True
        if self.active and self.task:
            self.active["status"] = "stopping"
            await asyncio.shield(self.task)

    async def _run(self, state: State) -> None:
        deadline = time.monotonic() + 1800
        try:
            pending = (s for s in state["steps"] if s["id"] not in state["results"])
            for model, group in groupby(pending, key=lambda s: s["model"]):
                if state["status"] == "stopping" or time.monotonic() >= deadline:
                    state["status"] = "stopped"
                    break
                await self._batch(state, model, list(group), deadline)
                if state["status"] == "stopped":
                    break
            else:
                state["status"] = "completed"
        except Exception as exc:
            code = (
                exc.code
                if isinstance(exc, (LabError, RuntimeAdmissionError))
                else ("language_execution_failed")
            )
            if code in {"payload_too_large", "storage_full", "disk_space_low"}:
                # Discard only the receipt that could not be persisted.
                state = self.store.get(state["id"])
            state.update(status="failed", error=code)
        finally:
            self.active = None
            try:
                self.store.save(state)
            except LabError as exc:
                if exc.code not in {"storage_full", "disk_space_low"}:
                    raise
                self.store.fail_last(state["id"], exc.code)

    async def _batch(
        self, state: State, model: str, steps: list[dict[str, str]], deadline: float
    ) -> None:
        lease = self.runner.admission.acquire(
            owner="cooperation_lab",
            engine="ollama",
            run_id="language-" + state["id"],
            model=model,
        )
        adapter = None
        try:
            adapter = self.runner.adapter_factory(model, lease)
            try:
                await asyncio.to_thread(adapter.load, time.monotonic() + 120)
                parameters = replace(
                    PARAMS, max_new_tokens=state["parameters"]["max_new_tokens"]
                )
                for i, step in enumerate(steps):
                    if state["status"] == "stopping" or time.monotonic() >= deadline:
                        state["status"] = "stopped"
                        break
                    msg = delivered(
                        state["results"].get(step["source"], {}), step["variant"]
                    )
                    result = await asyncio.to_thread(
                        self._call, adapter, step, prompt(step, msg), parameters
                    )
                    if step["role"] == "A" and step["variant"] == "hybrid_toon":
                        result["raw_text"] = result["text"]
                        result["text"] = serialize_queues(
                            result["raw_text"], SCALE[step["case"]]
                        )
                        if not result["text"] and not result["error"]:
                            result["error"] = "invalid_queue_map"
                    if step["role"] == "A" and step["variant"] == "paired_map":
                        result["messages"], result["map_exact"] = paired_messages(
                            result["text"], PAIRED[step["case"]]
                        )
                        if not result["messages"] and not result["error"]:
                            result["error"] = "invalid_map"
                    result["error"] = local_issue(
                        step, result, parameters.max_new_tokens
                    )
                    state["results"][step["id"]] = {**result, "first_in_batch": i == 0}
                    state["done"] = len(state["results"])
                    if result["error"]:
                        state.update(status="stopped", error=result["error"])
                    self.store.save(state)
                    if result["error"]:
                        break
            finally:

                def cleanup() -> None:
                    with lease.cleanup(confirm_quiescent=adapter.is_quiescent):
                        if not adapter.close() or not adapter.is_quiescent():
                            raise LabError("runtime_not_quiescent")

                await asyncio.to_thread(cleanup)
        finally:
            if not lease.release():
                if adapter is not None:
                    self.pending_cleanup = (lease, adapter)
                raise LabError("runtime_not_quiescent")

    async def recover_quiescent(self, rid: str) -> State:
        from ..adapters.ollama import OllamaAdapter, backend_model_idle
        from ..lifecycle import _quarantine_owner_is_gone

        state = self.store.get(rid)
        admission = self.runner.admission
        runtime = admission.snapshot()
        model = runtime.get("model")
        identity = state["identities"].get(model, {})
        artifact = identity.get("artifact")
        if (
            self.active
            or self.closed
            or runtime.get("owner") != "cooperation_lab"
            or runtime.get("status") != "quarantined"
            or runtime.get("active_operations") != 0
            or runtime.get("engine") != "ollama"
            or runtime.get("run_id") != "language-" + rid
            or identity.get("provider") != "ollama"
            or not isinstance(artifact, str)
            or not artifact.strip()
        ):
            raise LabError("runtime_recovery_unavailable", 409)
        if self.pending_cleanup:
            lease, adapter = self.pending_cleanup
            if (
                not isinstance(adapter, OllamaAdapter)
                or adapter.state().get("busy")
                or not await asyncio.to_thread(adapter.reconcile_quiescence)
                or not lease.recover(confirm_quiescent=adapter.is_quiescent)
            ):
                raise LabError("runtime_quiescence_unconfirmed", 409)
            self.pending_cleanup = None
        else:

            def confirm() -> bool:
                current = admission.snapshot()
                return (
                    _quarantine_owner_is_gone(current)
                    and all(
                        current.get(k) == runtime.get(k)
                        for k in (
                            "run_id",
                            "model",
                            "owner_pid",
                            "owner_process_identity",
                        )
                    )
                    and backend_model_idle(artifact)
                )

            if not _quarantine_owner_is_gone(runtime) or not await asyncio.to_thread(
                admission.recover, confirm_quiescent=confirm
            ):
                raise LabError("runtime_quiescence_unconfirmed", 409)
        return self.snapshot(rid)

    def _call(
        self,
        adapter: ModelAdapter,
        step: dict[str, str],
        content: str,
        parameters: GenerationParameters,
    ) -> State:
        started = time.monotonic()
        adapter.reset()
        result = adapter.generate(
            "A" if step["role"] == "A" else "B",
            [ChatMessage("user", content)],
            parameters,
            started + 120,
        )
        return {
            "text": result.text,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "seconds": time.monotonic() - started,
            "generation_s": result.generation_s,
            "stop_reason": result.stop_reason,
            "prompt_sha256": fingerprint(content),
            "error": None if result.text.strip() else "empty_response",
        }
