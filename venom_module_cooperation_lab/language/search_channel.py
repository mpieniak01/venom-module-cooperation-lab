"""R17. Only unresolved tasks reach local inference and partial validation."""

from . import search_tasks
from .read_probe import Record
from .routing_channel import FORMATS as FORMATS
from .routing_channel import TaskChannel

PROTOCOL = "sal-r17-search-v1"
SCORER = "search-v1"
CASES = ["search01"]

_channel = TaskChannel("search", 17, PROTOCOL, CASES, search_tasks, "adaptive")
solutions = _channel.solutions
schedule = _channel.schedule


def freeze(model: str, seed: int) -> Record:
    plan = _channel.freeze(model, seed)
    plan["qualification"]["search"] = {
        key: search_tasks.trace(key) for key in search_tasks.TASKS
    }
    return plan


render = _channel.render
score = _channel.score
