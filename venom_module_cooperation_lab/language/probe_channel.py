"""R18. Share local answers for both limits using the one-probe schedule."""

from . import probe_tasks
from .read_probe import Record
from .routing_channel import FORMATS as FORMATS
from .routing_channel import TaskChannel

PROTOCOL = "sal-r18-probe-v1"
SCORER = "probe-v1"
CASES = ["probe01"]

_channel = TaskChannel("probe", 18, PROTOCOL, CASES, probe_tasks, "adaptive")
solutions = _channel.solutions
schedule = _channel.schedule
render = _channel.render
score = _channel.score


def freeze(model: str, seed: int) -> Record:
    plan = _channel.freeze(model, seed)
    plan["qualification"]["probe"] = {
        key: [
            {
                "limit": limit,
                "trace": probe_tasks.trace(key, limit),
                "solution": probe_tasks.solve(key, limit),
            }
            for limit in (1, 2)
        ]
        for key in probe_tasks.TASKS
    }
    return plan
