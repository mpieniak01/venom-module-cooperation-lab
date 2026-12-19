"""Sequential W1 calls with isolated contexts and per-model host admission."""

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from itertools import groupby
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from venom_core.services.runtime_admission import RuntimeAdmissionError

from ..adapters.base import ChatMessage, GenerationParameters, ModelAdapter
from ..errors import LabError
from ..runner import MODEL_IDENTITY_FIELDS, LabRunner
from . import (
    adaptive,
    channel,
    close_probe,
    coding_channel,
    direct_channel,
    hex_diag,
    l2,
    laws,
    live,
    order_channel,
    path_budget,
    pool_channel,
    probe_channel,
    read_probe,
    routing_channel,
    search_channel,
    split_probe,
    turing,
)
from .cases import CASES, PAIRED, SCALE
from .evidence import versions
from .hybrid import delivered, paired_messages, serialize_queues
from .protocol import VARIANTS, plan, prompt, report
from .reports import freeze_receipt, local_issue, response_issue
from .research import LOCAL_SECONDS, Research, freeze, outcome, reached_limit
from .store import LanguageStore, State

PARAMS = GenerationParameters(
    max_new_tokens=192,
    max_context_tokens=8192,
    temperature=0,
    top_p=1,
    seed=42,
    session_protocol="sal-w1",
)


RAW_MESSAGE = "<raw>"


class Matrix(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    models: list[str] = Field(min_length=1, max_length=2)
    cases: list[str] = Field(min_length=1, max_length=len(CASES))
    variants: list[str] = Field(min_length=1, max_length=len(VARIANTS))

    max_new_tokens: Literal[192, 768] = 192
    screen: bool = False
    single_field: bool = False
    w2_profile: Literal[
        "smoke",
        "pilot",
        "hex",
        "relations",
        "read",
        "split",
        "close",
        "coding",
        "order",
        "pool",
        "probe",
        "search",
        "direct",
        "routing",
        "laws",
        "turing",
        "live",
    ] = "smoke"
    w2_repeat: int | None = Field(default=None, ge=1, le=3)
    w2_seed: int | None = Field(default=None, ge=0, le=4294967295)
    research: Research | None = None

    def config(self) -> dict[str, Any]:
        return self.model_dump(exclude={"digest"}, exclude_defaults=True)

    def protocol(self) -> str:
        return {
            "live": live.PROTOCOL,
            "turing": turing.PROTOCOL,
            "laws": laws.PROTOCOL,
            "coding": coding_channel.PROTOCOL,
            "order": order_channel.PROTOCOL,
            "pool": pool_channel.PROTOCOL,
            "probe": probe_channel.PROTOCOL,
            "search": search_channel.PROTOCOL,
            "direct": direct_channel.PROTOCOL,
            "routing": routing_channel.PROTOCOL,
            "close": close_probe.PROTOCOL,
            "split": split_probe.PROTOCOL,
            "read": read_probe.PROTOCOL,
            "relations": l2.PROTOCOL,
            "pilot": channel.PILOT,
            "hex": hex_diag.PROTOCOL,
            "smoke": channel.PROTOCOL,
        }[self.w2_profile]

    def protocol_details(self, version: str, identities: State) -> State:
        if self.w2_seed is None:
            raise ValueError("missing_channel_seed")
        if version == live.PROTOCOL:
            return live.freeze(self.models, self.w2_seed, identities)
        if version == split_probe.PROTOCOL:
            return split_probe.freeze(self.models[0], self.w2_seed, self.variants)
        return channel.freeze(self.models[0], self.w2_seed, version, self.w2_repeat)

    def _check_channel(self, relations: bool, version: str) -> None:
        cases, formats = {
            "turing": (["turing01"], turing.FORMATS),
            "laws": (["laws01"], laws.FORMATS),
            "coding": (coding_channel.CASES, coding_channel.FORMATS),
            "order": (order_channel.CASES, order_channel.FORMATS),
            "pool": (pool_channel.CASES, pool_channel.FORMATS),
            "probe": (probe_channel.CASES, probe_channel.FORMATS),
            "search": (search_channel.CASES, search_channel.FORMATS),
            "direct": (direct_channel.CASES, direct_channel.FORMATS),
            "routing": (routing_channel.CASES, routing_channel.FORMATS),
            "close": (close_probe.CASES, close_probe.FORMATS),
            "split": (split_probe.CASES, self.variants),
            "read": (read_probe.CASES, read_probe.FORMATS),
            "relations": (l2.CASES, l2.FORMATS),
            "smoke": (channel.CASES, list(channel.FORMATS)),
            "pilot": (channel.PILOT_CASES, channel.PILOT_FORMATS),
            "hex": (["hex1", "hex2", "hex3"], ["ascii", "utf8"]),
        }[self.w2_profile]
        if (
            len(self.models) != 1
            or self.cases != cases
            or self.variants != formats
            or (
                version != self.protocol()
                and not (self.w2_profile == "smoke" and version == channel.V1)
            )
            or self.research
            or self.single_field
            or self.max_new_tokens
            != (
                768
                if relations
                or self.w2_profile
                in {
                    "read",
                    "split",
                    "close",
                    "coding",
                    "routing",
                    "direct",
                    "order",
                    "pool",
                    "probe",
                    "search",
                }
                else 192
            )
        ):
            raise ValueError("invalid_channel_plan")

    def _live_steps(
        self, version: str, identities: State | None
    ) -> list[dict[str, str]]:
        if (
            version != live.PROTOCOL
            or self.cases != ["live01"]
            or self.variants != live.FORMATS
            or self.research
            or self.single_field
            or not identities
        ):
            raise ValueError("invalid_live_plan")
        return live.schedule(self.protocol_details(version, identities))

    def steps(
        self, version: str | None = None, identities: State | None = None
    ) -> list[dict[str, str]]:
        if self.screen and (
            self.w2_seed is not None
            or self.single_field
            or self.research
            or (
                self.variants != ["bench_en", "bench_json", "bench_toon", "bench_csv"]
                and not (
                    self.variants == ["bench_csv"]
                    and self.cases == ["paired_workers_b", "paired_latency_b"]
                    and len(self.models) == 1
                )
            )
        ):
            raise ValueError("invalid_screen")
        relations = self.w2_profile == "relations"
        if relations != (self.w2_repeat is not None):
            raise ValueError("invalid_channel_repeat")
        if self.w2_seed is not None:
            version = version or self.protocol()
            if self.w2_profile == "live":
                return self._live_steps(version, identities)
            self._check_channel(relations, version)
            if version == split_probe.PROTOCOL:
                return split_probe.schedule(self.models[0], self.w2_seed, self.variants)
            return channel.schedule(
                self.models[0], self.w2_seed, version, self.w2_repeat
            )
        if self.w2_profile != "smoke":
            raise ValueError("missing_channel_seed")
        return plan(
            self.models, self.cases, self.variants, single_field=self.single_field
        )


class Start(Matrix):
    digest: str = Field(pattern="^[0-9a-f]{64}$")


def fingerprint(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def instruction(step: State, message: str, root: Path) -> str:
    if step.get("protocol") == turing.PROTOCOL:
        message = turing.payload(root, step)
    if "channel" in step:
        return channel.render(step, message)
    return prompt(step, message)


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

    def _ticket_prefix(self, version: str, model: str, digest: str) -> str:
        if version == pool_channel.PROTOCOL:
            from . import validation_pilot

            prior = validation_pilot.latest(
                self.store.base, model, version=validation_pilot.POOL
            )
            if prior and not self.store.find(prior["source"]):
                return fingerprint([digest, prior["approval"]])
        return digest

    def _limits(
        self,
        version: str,
        matrix: Matrix,
        steps: list[dict[str, str]],
        done: int,
        frozen: State,
    ) -> State:
        limits: State = {}
        if version in (
            coding_channel.PROTOCOL,
            routing_channel.PROTOCOL,
            order_channel.PROTOCOL,
            pool_channel.PROTOCOL,
            probe_channel.PROTOCOL,
            search_channel.PROTOCOL,
            direct_channel.PROTOCOL,
        ):
            budget = path_budget.summary(self.store.base, "ollama", matrix.models[0])
            prefix = self._ticket_prefix(version, matrix.models[0], fingerprint(frozen))
            limits = {
                "ticket_prefix": prefix,
                "budget": budget,
                "blocked": coding_channel.blocked(
                    budget, steps[done:], PARAMS.max_context_tokens
                )
                or path_budget.used_tickets(
                    self.store.base,
                    matrix.models[0],
                    [prefix + "-" + s["id"] for s in steps[done:]],
                    provider="ollama",
                ),
            }
        return limits

    def preview(
        self,
        matrix: Matrix,
        *,
        legacy: bool = False,
        version: str | None = None,
        done: int = 0,
    ) -> State:
        version = version or matrix.protocol()
        config = matrix.config()
        catalog = {m["model_id"]: m for m in self.models()}
        if set(matrix.models).difference(catalog):
            raise LabError("model_unavailable")
        identities = {
            mid: {k: catalog[mid].get(k) for k in MODEL_IDENTITY_FIELDS}
            for mid in matrix.models
        }
        try:
            steps = matrix.steps(version, identities)
        except ValueError as exc:
            raise LabError("invalid_language_matrix", 422) from exc
        if matrix.w2_seed is not None:
            frozen = {
                "protocol": version,
                "config": config,
                "identities": identities,
                "versions": channel.versions(version),
                "parameters": asdict(
                    replace(PARAMS, max_new_tokens=matrix.max_new_tokens)
                ),
                "research": matrix.protocol_details(version, identities),
                "prompts": fingerprint(
                    [
                        (s, instruction(s, RAW_MESSAGE, self.store.base.root))
                        for s in steps
                    ]
                ),
            }
            planners: dict[
                str,
                Callable[[LanguageService, State, list[dict[str, str]], int], State],
            ] = {
                close_probe.PROTOCOL: adaptive.close_preview,
                split_probe.PROTOCOL: adaptive.split_preview,
                read_probe.PROTOCOL: adaptive.preview,
            }
            planner = planners.get(version)
            if planner:
                return planner(self, frozen, steps, done)
            limits = self._limits(version, matrix, steps, done, frozen)
            return {
                **limits,
                **frozen,
                "digest": fingerprint(frozen),
                "calls": len(steps),
                "comparisons": sum(s["role"] == "B" for s in steps),
                "api_cost_usd": 0,
            }
        signature = {
            **({} if legacy else {"versions": versions()}),
            "protocol": "sal-w1",
            "config": config,
            "identities": identities,
            "parameters": asdict(replace(PARAMS, max_new_tokens=matrix.max_new_tokens)),
            "fixtures": fingerprint([asdict(CASES[c]) for c in matrix.cases]),
            "prompts": fingerprint([(s, prompt(s, RAW_MESSAGE)) for s in steps]),
        }
        if not legacy:
            try:
                signature["research"] = freeze(
                    steps,
                    matrix.models,
                    config.get("research"),
                    policy="paired-score-format-v2"
                    if matrix.screen
                    else "local-first-error-v1",
                    timeout_seconds=LOCAL_SECONDS,
                )
            except ValueError as exc:
                raise LabError("invalid_research_protocol", 422) from exc
        return {
            **signature,
            "digest": fingerprint(signature),
            "calls": len(steps),
            "comparisons": sum(
                s["role"] == "B2" and s.get("last", "1") == "1" for s in steps
            ),
        }

    def snapshot(self, rid: str) -> State:
        state = self._snapshot(rid)
        if "campaign" in state:
            from .campaign import summary

            state["campaign_report"] = summary(state["campaign"], state)
        return state

    def _snapshot(self, rid: str) -> State:
        state = self.store.get(rid)
        self._check_scores(state)
        if state["protocol"] in (
            read_probe.PROTOCOL,
            split_probe.PROTOCOL,
            close_probe.PROTOCOL,
        ):
            state["budget"] = path_budget.summary(
                self.store.base, "ollama", state["config"]["models"][0]
            )
            if state["status"] == "completed":
                if state["protocol"] == close_probe.PROTOCOL:
                    state["decision"] = adaptive.close_decision(state)
                elif state["protocol"] == split_probe.PROTOCOL:
                    state["decision"] = adaptive.split_decision(state)
                else:
                    state["decision"] = adaptive.next_plan(state["basis"], state)
        if state["protocol"] in channel.PROTOCOLS:
            if live.can_continue_judging(state):
                state = {**state, "can_continue_judging": True}
            return {**state, "report": channel.report(state["steps"], state["results"])}
        summary = report(state["steps"], state["results"])
        if "research" in state:
            summary["outcome"] = outcome(
                state["research"],
                summary["rows"],
                completed=state["status"] == "completed",
                done=state["done"],
                errors=sum(bool(r.get("error")) for r in state["results"].values()),
            )
        return {**state, "report": summary}

    @staticmethod
    def _check_scores(state: State) -> None:
        if "versions" not in state:
            return
        if state.get("protocol") in channel.PROTOCOLS:
            if (
                state["steps"]
                != Matrix(**state["config"]).steps(
                    state["protocol"], state["identities"]
                )
                or state["versions"] != channel.versions(state["protocol"])
                or state["research"]
                != Matrix(**state["config"]).protocol_details(
                    state["protocol"], state["identities"]
                )
                or state["done"] != len(state["results"])
                or state["calls"] != len(state["steps"])
            ):
                raise LabError("language_plan_changed")
            channel.verify(state["steps"], state["results"], state["instructions"])
        for step in state["steps"]:
            result = state["results"].get(step["id"])
            if result is None:
                continue
            final = step["role"] == "B2" and step.get("last", "1") == "1"
            if "original" not in result or (final and "comparison" not in result):
                raise LabError("language_evidence_incomplete")

    def start(
        self, payload: Start, key: str, *, campaign: State | None = None
    ) -> State:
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
        if preview.get("reuse"):
            return self.snapshot(preview["reuse"])
        if preview.get("blocked"):
            raise LabError("research_limit_reached")
        state = {
            **preview,
            "id": uuid4().hex,
            "created": time.time(),
            "done": 0,
            "steps": payload.steps(identities=preview["identities"]),
            "results": {},
        }
        if campaign is not None:
            state["campaign"] = campaign
        templates = {
            s["id"]: instruction(s, RAW_MESSAGE, self.store.base.root)
            for s in state["steps"]
        }
        state["templates"] = {k: fingerprint(v) for k, v in templates.items()}
        state["instructions"] = {fingerprint(v): v for v in templates.values()}
        return self._launch(state, key)

    @staticmethod
    def _blocking_error(state: State, result: State) -> bool:
        error = result.get("error")
        return bool(error) and not (
            state["config"].get("screen") and error == "invalid_response_format"
        )

    def resume(self, rid: str) -> State:
        state = self.store.get(rid)
        if state["status"] not in {"stopped", "failed"}:
            raise LabError("invalid_state")
        if any(
            self._blocking_error(state, r) for r in state["results"].values()
        ) and not live.can_continue_judging(state):
            raise LabError("invalid_receipt_requires_new_plan")
        if reached_limit(state, state["done"]):
            raise LabError("research_limit_reached")
        matrix = Matrix(**state["config"])
        preview = self.preview(
            matrix,
            legacy="versions" not in state,
            version=state["protocol"],
            done=state["done"],
        )
        if preview.get("blocked") or preview.get("reuse"):
            raise LabError("research_limit_reached")
        if "versions" in state and "research" not in state:
            preview.pop("research")
            preview["digest"] = fingerprint(
                {
                    k: v
                    for k, v in preview.items()
                    if k not in ("calls", "comparisons", "digest")
                }
            )
        if (
            preview["digest"] != state["digest"]
            or matrix.steps(state["protocol"], state["identities"]) != state["steps"]
            or state.get("research") != preview.get("research")
        ):
            raise LabError("language_plan_changed")
        if "versions" in state:
            self._check_scores(state)
            self._verify_evidence(state, preview)
        return self._launch(state, None)

    def _verify_evidence(self, state: State, preview: State) -> None:
        templates = {
            s["id"]: fingerprint(instruction(s, RAW_MESSAGE, self.store.base.root))
            for s in state["steps"]
        }
        instructions = state["instructions"]
        required = set(templates.values()) | {
            r["prompt_sha256"] for r in state["results"].values()
        }
        if (
            state["versions"] != preview["versions"]
            or templates != state["templates"]
            or any(
                k not in instructions or fingerprint(instructions[k]) != k
                for k in required
            )
        ):
            raise LabError("language_plan_changed")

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
        deadline = time.monotonic() + LOCAL_SECONDS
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
                await self._run_steps(state, adapter, steps, deadline)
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

    @staticmethod
    def _encode_sender(step: dict[str, str], result: State) -> None:
        if step["role"] == "A" and step["variant"] == "hybrid_toon":
            result["raw_text"] = result["text"]
            result["text"] = serialize_queues(result["raw_text"], SCALE[step["case"]])
            if not result["text"] and not result["error"]:
                result["error"] = "invalid_queue_map"
        if step["role"] == "A" and step["variant"] == "paired_map":
            result["messages"], result["map_exact"] = paired_messages(
                result["text"], PAIRED[step["case"]]
            )
            if not result["messages"] and not result["error"]:
                result["error"] = "invalid_map"

    def _record(
        self,
        state: State,
        step: dict[str, str],
        result: State,
        w2: bool,
        parameters: GenerationParameters,
        content: str,
        i: int,
    ) -> None:
        if w2:
            result["error"] = response_issue(
                result["text"],
                result["stop_reason"],
                result["output_tokens"],
                parameters.max_new_tokens,
                result["input_tokens"],
            )
            result["original"] = channel.score(step, result)
        else:
            self._encode_sender(step, result)
            result["error"] = local_issue(step, result, parameters.max_new_tokens)
        state["results"][step["id"]] = {**result, "first_in_batch": i == 0}
        state["done"] = len(state["results"])
        if "versions" in state:
            state["instructions"][result["prompt_sha256"]] = content
            if not w2:
                freeze_receipt(state, step, state["results"][step["id"]])
        if self._blocking_error(state, result):
            state.update(status="stopped", error=result["error"])
        elif reached_limit(state, state["done"]):
            state.update(status="stopped", error="research_limit_reached")

    def _reserve(
        self, state: State, step: dict[str, str], parameters: GenerationParameters
    ) -> tuple[bool, str]:
        probe = state["protocol"] in (
            read_probe.PROTOCOL,
            split_probe.PROTOCOL,
            close_probe.PROTOCOL,
            coding_channel.PROTOCOL,
            order_channel.PROTOCOL,
            pool_channel.PROTOCOL,
            probe_channel.PROTOCOL,
            search_channel.PROTOCOL,
            direct_channel.PROTOCOL,
            routing_channel.PROTOCOL,
        )
        ticket = (state.get("ticket_prefix") or state["digest"]) + "-" + step["id"]
        if probe:
            default_stage = "C" if state["protocol"] == split_probe.PROTOCOL else "B"
            path_budget.reserve(
                self.store.base,
                "ollama",
                step["model"],
                step["stage"]
                if state["protocol"]
                in (
                    close_probe.PROTOCOL,
                    coding_channel.PROTOCOL,
                    order_channel.PROTOCOL,
                    pool_channel.PROTOCOL,
                    probe_channel.PROTOCOL,
                    search_channel.PROTOCOL,
                    direct_channel.PROTOCOL,
                    routing_channel.PROTOCOL,
                )
                else default_stage,
                ticket,
                parameters.max_context_tokens,
            )
        return probe, ticket

    async def _run_steps(
        self,
        state: State,
        adapter: ModelAdapter,
        steps: list[dict[str, str]],
        deadline: float,
    ) -> None:
        parameters = replace(
            PARAMS, max_new_tokens=state["parameters"]["max_new_tokens"]
        )
        for i, step in enumerate(steps):
            if state["status"] == "stopping" or time.monotonic() >= deadline:
                state["status"] = "stopped"
                break
            source = state["results"].get(step["source"], {})
            w2 = state["protocol"] in channel.PROTOCOLS
            msg = source.get("text", "") if w2 else delivered(source, step["variant"])
            if state["protocol"] == live.PROTOCOL:
                msg = live.history(step, state["results"])
            content = instruction(step, msg, self.store.base.root)
            probe, ticket = self._reserve(state, step, parameters)
            result = await asyncio.to_thread(
                self._call, adapter, step, content, parameters
            )
            self._record(state, step, result, w2, parameters, content, i)
            if (
                probe
                and result["input_tokens"] is not None
                and result["output_tokens"] is not None
            ):
                path_budget.settle(
                    self.store.base,
                    "ollama",
                    step["model"],
                    ticket,
                    result["input_tokens"] + result["output_tokens"],
                )
            self.store.save(state)
            if state["status"] == "stopped":
                break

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
