# When the model and the algorithm agree on the wrong answer

In [R14](R14.md), Gemma 4 E4B and a simple search both chose equality
as part of a stream termination condition. A check on the only visible
example accepted it. This replay shows which additional observation
rules out that answer and why finding an error does not settle the repair.

## Run locally

From the repository root with Python 3.12 or later, run

```sh
python3 -S -m venom_module_cooperation_lab.language.r14_replay
```

The command uses the standard library only. It needs no host application,
model, database, network access or credentials. The [replay](../venom_module_cooperation_lab/language/r14_replay.py)
uses the two operators reported for Gemma in R14 and recomputes the algorithm's
choice, visible validation and final grading. It exits with an error if the
key decisions no longer reproduce.

Expected output

```text
Gemma 4 E4B (recorded) and algorithm (recomputed) agree: and ==
R14 example (terminal, 7/7, end) accepts and ==
No further evidence -> abstain (8 candidates)
Add (terminal, 8/7, end) -> reject and == (6 candidates)
Add (terminal, 6/7, continue) -> select and >= (1 candidate)
R14 final check: and == fails, and >= passes
```

## Read the evidence

The [reduced task](../venom_module_cooperation_lab/language/coding_tasks.py)
asks for two operators in `terminal _ position _ last_seq`. The output shows
`position/last_seq`. The task permits positions beyond the last event.

| Evidence available | What follows |
| --- | --- |
| The run is terminal and the cursor is at event 7 of 7. End. | Eight of ten operator pairs fit. R14 selected the first passing pair. The alternative policy abstains until a unique pair remains. |
| Also end at 8 of 7. | Equality fails. The other six pairs include all five `or` variants because the run is terminal. |
| Continue at 6 of 7. | All five `or` variants fail. Only `and >=` remains. |

The two extra observations are **hand-specified** from the task contract.
They demonstrate a counterfactual check. R14 only used the first example
for acceptance and never escalated this answer. The replay filters the
[ten pairs](../venom_module_cooperation_lab/language/search_tasks.py) before
calling the original six-case grader. That grader covers the same boundary
relations with a different threshold, so this is a reproducibility check
on a known case. It cannot establish generalization to new tasks.

The [API](../venom_module_cooperation_lab/api/routes.py) also checks the
cursor before loading events. A cursor already beyond the stored sequence
at that point triggers `resync_required`. The replay evaluates the isolated
termination condition and makes no claim about a failure in a running service.
