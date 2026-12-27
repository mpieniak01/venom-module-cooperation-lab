# R22 · Choosing evidence under a limited budget

This prospective pilot tests whether asking a local model to choose one source of
evidence reduces mistaken approvals compared with always showing the event trace.
The primary comparison is paired by case. These synthetic cases test verification
of a proposed statement. They do not measure production error frequency.

## Freeze before inference

A separate author prepares ten cases each for stream processing, retries, and
session freshness. The last family comes from a different component and runs last.
The policy author fixes prompts, parsing and analysis before seeing the keys.
No tuning between cohorts. Only context, claim, simulated peer vote and requested
evidence reach the model. There is no access to the code, tools or previous calls.
No predicted answer is used as a label. All outcomes are collected before scoring.

| Arm | Evidence | Maximum model calls per case |
|---|---|---:|
| peer | Copy the scripted reviewer's vote | 0 |
| trace | Fixed trace | 1 |
| adaptive | Model selects trace, contract or state, then a fresh context decides | 2 |
| all | Single reviewer gets all three sources as an information control | 1 |

The first arm is a deterministic reference. The other arms use the same local
Gemma 4 E4B weights. The last arm deliberately exceeds the one-source constraint.
This is a test of information selection, not evidence for heterogeneous teams.
Keep the same ceilings of two calls, 8192 context tokens and 32 generated tokens per
call with 120 seconds per call. Temperature 0, top-p 1, seed 42, thinking off.
Rotate arm order by case to spread cold starts. One pass, no retries. An invalid
selection or verdict counts as INVALID and never as an intentional deferral.
Stop on transport, admission, identity or token accounting failure. Keep partial
evidence separate. Never combine attempts into a completed run.

## Decision rule

Count false approvals among approvals and across all cases, including approval
without sufficient evidence. Report decisions (ACCEPT or REJECT), correct
decisions on resolvable cases and correct DEFER on indeterminate ones separately.
Count avoidable deferrals and invalid outputs. For the primary comparison show
gains and regressions, also by family. Favor selection only if it reduces false
approvals without reducing correct decisions on resolvable cases within budget.
Report actual calls, total tokens including selection and failures, tokens per
correct resolution, and nearest-rank p95 of summed generation wall time per case.
Report undefined ratios when denominators are zero. With 30 designed cases,
paired counts are descriptive. No claim of population superiority or cost savings.
