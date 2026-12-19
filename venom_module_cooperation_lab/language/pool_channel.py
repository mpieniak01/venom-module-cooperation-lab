"""R19. Schedule the two response formats only for unresolved guards."""

from . import pool_formats
from .read_probe import Record
from .routing_channel import FORMATS as FORMATS
from .routing_channel import TaskChannel

PROTOCOL = "sal-r19-pool-v1"
SCORER = "pool-v1"
CASES = ["pool01"]

_channel = TaskChannel("pool", 19, PROTOCOL, CASES, pool_formats, "adaptive")
solutions = _channel.solutions
schedule = _channel.schedule
render = _channel.render
score = _channel.score


def freeze(model: str, seed: int) -> Record:
    plan = _channel.freeze(model, seed)
    plan["qualification"]["pool"] = pool_formats.qualification()
    return plan
