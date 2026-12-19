"""R20. Schedule only the reordered and relabeled variants of R19."""

from . import order_tasks
from .read_probe import Record
from .routing_channel import FORMATS as FORMATS
from .routing_channel import TaskChannel

PROTOCOL = "sal-r20-order-v1"
SCORER = "order-v1"
CASES = ["order01"]

_channel = TaskChannel("order", 20, PROTOCOL, CASES, order_tasks, "order")
solutions = _channel.solutions
schedule = _channel.schedule
render = _channel.render
score = _channel.score


def freeze(model: str, seed: int) -> Record:
    plan = _channel.freeze(model, seed)
    plan["qualification"]["order"] = order_tasks.qualification()
    return plan
