"""R16. Only unresolved tasks reach local inference and partial validation."""

from . import direct_tasks
from .routing_channel import FORMATS as FORMATS
from .routing_channel import TaskChannel

PROTOCOL = "sal-r16-direct-v1"
SCORER = "direct-v1"
CASES = ["direct01"]

_channel = TaskChannel("direct", 16, PROTOCOL, CASES, direct_tasks, "repair")
solutions = _channel.solutions
schedule = _channel.schedule
freeze = _channel.freeze
render = _channel.render
score = _channel.score
