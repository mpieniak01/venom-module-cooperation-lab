"""Offline demonstration of the reduced R14 stream_stop task."""

from . import coding_tasks
from .search_tasks import CANDIDATES, remaining

TASK = "stream_stop"
RECORDED_GEMMA = "and =="  # Published answer from docs/R14.md, no model call.


def replay() -> str:
    """Check the historical decision and two counterfactual observations."""
    algorithm = coding_tasks.baseline(TASK)
    accepted = coding_tasks.validate(TASK, RECORDED_GEMMA)
    if algorithm != RECORDED_GEMMA or accepted != algorithm:
        raise ValueError("R14 agreement and acceptance did not reproduce")

    # Use the ten R14 choices and its visible example. Keep the final grader
    # out of candidate selection. Unobserved behavior leaves the choice open.
    visible = tuple(c for c in CANDIDATES if coding_tasks.validate(TASK, c) == c)
    if len(visible) != 8:
        raise ValueError("Expected eight-way ambiguity with the visible example")

    # Manually specified reference outcomes, expressed as
    # (terminal, position - last_seq, should_end).
    beyond = remaining(visible, ((True, 1, True),))
    if accepted in beyond or len(beyond) != 6:
        raise ValueError("Expected a counterexample leaving six candidates")
    before = remaining(beyond, ((True, -1, False),))
    if len(before) != 1:
        raise ValueError("Expected a unique replacement after both observations")
    replacement = before[0]

    if coding_tasks.passed(TASK, accepted) or not coding_tasks.passed(
        TASK, replacement
    ):
        raise ValueError("R14 six-case grade changed")
    return "\n".join(
        (
            f"Gemma 4 E4B (recorded) and algorithm (recomputed) agree: {algorithm}",
            f"R14 example (terminal, 7/7, end) accepts {accepted}",
            f"No further evidence -> abstain ({len(visible)} candidates)",
            f"Add (terminal, 8/7, end) -> reject {accepted} ({len(beyond)} candidates)",
            f"Add (terminal, 6/7, continue) -> select {replacement} (1 candidate)",
            f"R14 final check: {accepted} fails, {replacement} passes",
        )
    )


if __name__ == "__main__":
    print(replay())
