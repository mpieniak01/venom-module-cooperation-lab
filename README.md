# Venom Cooperation Lab

[Wersja polska](README_PL.md)

Cooperation Lab is an optional [Venom](https://github.com/mpieniak01/Venom) module for studying how AI model sessions coordinate, communicate and organize their work. Two sessions can use the same model weights while keeping separate histories and state.

## Research findings

**When can a check miss a shared error?** In [R14](docs/R14.md), a model and a simple algorithm chose the same wrong stopping condition for an event stream. Both passed the visible example. A separate test exposed the error when the cursor moved past the last event.

The [English research overview](docs/RESEARCH_FINDINGS.md) covers this case, a message-passing study in which 136 of 300 receiver responses followed the schema but gave a wrong answer, and a comparison of fixed and adaptive tests. It separates live model runs from offline analyses of earlier tasks.

[Replay the R14 error offline](https://github.com/mpieniak01/venom-module-cooperation-lab/blob/ba76add4995c01e7ee855abe175d421a0789a821/docs/R14_REPLAY.md) · [Read the 30-case R22 pilot](https://github.com/mpieniak01/venom-module-cooperation-lab/blob/8bc01fb9852f5f2bdaac6fa4bfa4b561acb64342/docs/R22.md)

## Run an experiment

1. Follow the [host setup and isolation guide](docs/HOST_ISOLATION.md) to enable the module. The package and panel are off by default.
2. Open **Cooperation Lab** at `/cooperation-lab`. Choose an engine, then a model from the Venom catalog. The catalog includes models without training support. If an engine lacks a Lab adapter, the panel explains why it is unavailable.
3. Start the experiment. Installed Ollama models with a completion template can run immediately. The optional model check requests two short responses. Cancelling it leaves the start action available.
4. Follow the live events, use **STOP** to interrupt a run, or open the history to inspect and export results.

Selecting a model or refreshing the page leaves global chat unchanged. The module uses Venom’s resource controls and does not download models or start experiments on startup. The initial scope excludes training and paid infrastructure.

## Initial release checks

The C0/L2 GPU qualification and the L1–L5 release checks covered module shutdown, browser layout, localization, event streaming, cancellation, export and deletion. All 30 runs completed and all 12 communication checks passed. **The strict-v1 rubric could not score any of the 30 runs**, so accuracy is `null`. These results establish that the experiment ran and messages arrived. They do not measure model quality or learning.

The [L5 merge](https://github.com/mpieniak01/venom-module-cooperation-lab/pull/13) and [host cleanup](https://github.com/mpieniak01/Venom/pull/553) are documented in the [acceptance report](docs/RELEASE_ACCEPTANCE.md). Cleanup succeeded after an HTTP 400 response. Missing legacy chat output is tracked in [Venom #554](https://github.com/mpieniak01/Venom/issues/554).

## Development

Run `make check HOST=/home/ubuntu/venom` from this repository, adjusting the path to your existing host. The checks use the host environment without downloading models. See the [foundation](docs/FOUNDATION.md), [contracts](docs/CONTRACTS.md) and [host compatibility record](host-compatibility.json).

## Further reading

The detailed guides include Polish documentation.

- **Models** · [Qualification](docs/MODEL_QUALIFICATION.md) · [HRM-Text and Huginn](docs/HF_RESEARCH_MODELS.md) · [Shared catalog](docs/prs/L6-shared-model-catalog-local.md) · [L6 release](docs/RELEASE_L6.md)
- **Experiments** · [Game evaluation](docs/GAME_EVALUATION.md) · [Memory across games](docs/GAME_SERIES.md) · [Synthetic agent language](docs/SYNTHETIC_AGENT_LANGUAGE.md)
- **Project** · [Plan](docs/PLAN.md) · [Issues](docs/ISSUES.md) · [Acceptance criteria](docs/ACCEPTANCE.md) · [Gap review](docs/GAP_REVIEW.md) · [Sources](docs/SOURCES.md)
