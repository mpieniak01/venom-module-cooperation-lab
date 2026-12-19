"""R15 and R16. Schedule only tasks left unresolved by the validated parser."""

import hashlib
import json
from dataclasses import dataclass
from typing import Protocol

from . import coding_channel, routing_tasks
from .read_probe import Record

PROTOCOL = "sal-r15-routing-v1"
SCORER = "routing-v1"
CASES = ["routing01"]
FORMATS = ["python"]


class TaskSet(Protocol):
    TASKS: dict[str, str]
    STAGES: dict[str, str]

    def solve(self, key: str, /) -> str | None: ...
    def validate(self, key: str, text: str, /) -> str | None: ...
    def passed(self, key: str, text: str, /) -> bool: ...


@dataclass(frozen=True)
class TaskChannel:
    profile: str
    seed: int
    protocol: str
    cases: list[str]
    tasks: TaskSet
    action: str

    def solutions(self) -> dict[str, str]:
        answers = {}
        for key in self.tasks.TASKS:
            candidate = self.tasks.solve(key)
            if candidate is not None:
                checked = self.tasks.validate(key, candidate)
                if checked is not None:
                    answers[key] = checked
        return answers

    def schedule(self, model: str, seed: int) -> list[dict[str, str]]:
        if seed != self.seed:
            raise ValueError(f"invalid_{self.profile}_seed")
        accepted = self.solutions()
        return [
            {
                "protocol": self.protocol,
                "model": model,
                "id": f"{self.cases[0]}-{task}",
                "case": self.cases[0],
                "cluster": task,
                "repeat": "1",
                "variant": FORMATS[0],
                "task": task,
                "stage": self.tasks.STAGES[task],
                "channel": "reference",
                "role": "B",
                "source": "",
            }
            for task in self.tasks.TASKS
            if task not in accepted
        ]

    def freeze(self, model: str, seed: int) -> Record:
        accepted = self.solutions()
        inputs = [
            (key, prompt, self.tasks.STAGES[key], accepted.get(key))
            for key, prompt in self.tasks.TASKS.items()
        ]
        plan = coding_channel.freeze(model, seed)
        plan.update(
            version=self.protocol,
            population={"models": [model], "cases": self.cases.copy()},
            hypothesis=f"R{self.seed}",
            baseline="algorithm",
            exploratory=["local", self.action],
            qualification={
                "tasks": list(self.tasks.TASKS),
                "exact": True,
                "algorithm": list(accepted),
                "inputs_sha256": hashlib.sha256(
                    json.dumps(inputs).encode()
                ).hexdigest(),
            },
        )
        plan["stop"]["max_calls"] = len(inputs) - len(accepted)
        return plan

    def render(self, step: Record, _message: str) -> str:
        return self.tasks.TASKS[step["task"]]

    def score(self, step: Record, receipt: Record) -> Record:
        issue = receipt.get("error")
        ok = not issue and self.tasks.passed(step["task"], receipt["text"])
        return {
            "checks": {"functional": ok},
            "passed": ok,
            "issue": issue or (None if ok else "incorrect"),
        }


_channel = TaskChannel("routing", 15, PROTOCOL, CASES, routing_tasks, "escalate")
solutions = _channel.solutions
schedule = _channel.schedule
freeze = _channel.freeze
render = _channel.render
score = _channel.score
