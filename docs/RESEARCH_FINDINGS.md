# When can a check miss a shared error?

In [R14](R14.md), a model and a simple search algorithm both chose `and ==` for the stopping condition of an event stream. The visible example passed, so the system accepted the model's answer without asking another model. The final evaluation tested six combinations of stream state and cursor position. **The cursor could also be past the last event.** The required condition was `and >=`.

The case illustrates a question for the [Cooperation Lab](../README.md). When several answers fit the available evidence, which observation could distinguish them? The studies below measure different parts of that problem. Each link leads to the original report in Polish.

## What survives a message handoff?

The [R2a audit](R2A_AUDIT.md) examined 1,500 recorded calls to local Gemma 4 E4B. The sender wrote a message and the receiver had to recover an ordered route and a sum. The experiment used **20 distinct cases** in five formats with three repetitions each. That produced 300 sender calls, 300 receiver calls on the sender's messages, and 900 controls with reference, missing or substituted messages. The audit made no new calls.

| Receiver outcome on the sender's message | Responses |
|---|---:|
| Correct schema, route and sum | 148 |
| Correct schema, wrong route or sum | 136 |
| Invalid schema | 16 |
| Total | 300 |

Of the 136 content errors, 130 involved a wrong route. The experiment could not isolate which step failed. For example, the sender met the strict JSON requirements in 60 of 60 trials, but the receiver solved only 14 of those 60. The sender had already received its input as JSON.

In a separate [R2e live pilot](R2E.md), a deterministic encoder supplied messages to two remote models. Both models solved all three paired route-and-sum cases in both English and key–value format. Switching to key–value reduced the recorded API cost per success by 10.57% for Qwen4 35B A3B and increased it by 0.36% for GPT-OSS 120B. Output lengths varied. This small receiver-only comparison leaves the cost of a full two-model exchange open.

## When does escalation help?

| Study | Method | Result |
|---|---|---|
| [R12](R12.md) | Offline simulation using independent responses to 16 prompts per model across two underlying tasks | Of 10 Gemma errors, a Qwen → GPT-OSS cascade would have corrected 10 with full answer checking and 6 with format checking alone. |
| [R14](R14.md) | Live calls on four short code tasks, including the stream example | A simple algorithm solved 3/4, Gemma solved 1/4, and conditional escalation raised the model result to 2/4. |
| [R15](R15.md) | One run on each of five different code tasks | A parser solved two. The validator caught all three local model errors. Remote models corrected two, for a total of 4/5. |

In R12, the full check required the answer key. Larger models received the original prompt independently, and generation limits differed across models. The simulated cascade's API charge for the ten errors was USD 0.00044705 versus USD 0.00098190 for going directly to GPT-OSS. Those historical charges exclude the cost of local inference and building the checks. R14 and R15 used different tasks, so their scores cannot isolate the effect of a routing change.

## Which test should come next?

[R19](R19.md) demonstrated a failure of a fixed candidate list. On a row-count task, only `or <` survived the initial checks. Adding operator pairs with `!=` and testing a list of four rows revealed the correct answer, `or !=`. A unique survivor can still be wrong if the list omits the right answer.

[R21](R21.md) replayed 18 known tasks from R14–R19, each with two missing operators. Starting from the initial examples, both strategies could request up to four additional observations per task. The adaptive strategy preferred the observation that split the remaining candidates as evenly as possible.

| Strategy | Tasks resolved correctly | Total additional observations |
|---|---:|---:|
| Fixed order | 15/18 | 30 |
| Adaptive order | 18/18 | 26 |

This comparison made **zero new model calls**. It relied on hand-written executable rules, finite candidate lists and some overlap between probes and final checks. Some abstract inputs may be unreachable in the application. The counts measure how the two strategies used those rules on familiar tasks.

## What remains open?

Can a system obtain useful evidence on unfamiliar software tasks when the specification is incomplete or all proposed answers are wrong? A fair comparison would give a single agent and a team the same tools and budget, keep final tests hidden, and report incorrect approvals alongside correct solutions, deferrals and the engineering time spent preparing checks.
