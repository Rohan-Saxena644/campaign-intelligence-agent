# Campaign Intelligence Agent

An evidence-grounded, multimodal decision agent for marketing budget allocation. Built for HackerRank Orchestrate, December 2026, with AI-assisted development using Codex and ChatGPT.

The agent interprets client objectives, retrieves historical campaign evidence, inspects creative assets when needed, and recommends supported allocations and experiments under financial and operational constraints.

## Architecture

```mermaid
flowchart TD
    A[Marketing requests] --> B[Groq: batched semantic planning]
    B --> C[Scoped SQLite retrieval and temporal resolution]
    C --> D[Deterministic metrics and eligibility]
    D --> E[Gemini vision and domain tools]
    E --> F[Constrained allocation]
    F --> G[Grounded recommendation synthesis]
    G --> H[Validation and persistent checkpoints]
    H --> I[Independent evaluator]
    I --> J[CSV and audit reports]
```

### Engineering features

- **Evidence retrieval:** parameterized, read-only SQLite access with case isolation and historical cutoff enforcement.
- **Hybrid reasoning:** model-selected allowlisted tools and creative interpretation; deterministic monetary calculations, eligibility and output validation.
- **Optimization:** greedy marginal-benefit ranking for supported divisible allocations, with stable tie-breaking; exhaustive subset evaluation for small fixed-offer portfolios.
- **Multimodal analysis:** timestamped video frames and image contact sheets, with content-addressed observation caching.
- **Experiment analysis:** assigned-arm reconstruction, confounding checks, and budget and deadline feasibility.
- **Reliability:** persistent request/token ledger, bounded retries, cache integrity checks and restart-safe checkpoints.
- **Evaluation:** separate allocation oracle, evidence and arithmetic checks, and sample comparison tooling.

## Recorded competition run

| Metric | Recorded value |
| --- | ---: |
| Scored requests processed | 500/500 |
| Local evaluator passes | 500/500 |
| Original regression suite | 43/43 |
| Worked sample allocation agreement | 37/37 |
| Worked sample metric agreement | 270/270 |
| Model call attempts | 277 |
| Reported inference tokens | 319,413 |
| Processing time | approximately 39.3 minutes |
| Rate-limit responses | 0 |
| Estimated free-tier charges | $0 (billing unverified) |

These are historical development-run measurements, not independently reproduced results for this public snapshot or official hidden-test scores. Token usage was about 59% below the initial forecast of 783,264 tokens. The run reused 13 media inputs from development; their earlier inference calls were not counted. Checkpoint replay reproduced the submitted artifacts byte for byte; fresh inference can vary.

## Quick start

Requires Python 3.12 and the original challenge dataset for end-to-end execution. Obtain the data separately from the [official challenge repository](https://github.com/interviewstreet/hackerrank-orchestrate-december26), subject to its terms, and place the `dataset/` folder at this repository's root. The dataset, third-party media, predictions, per-case reports, runtime traces and private development transcript are intentionally not redistributed here.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r code/requirements.txt
python -m pytest -q code/tests
```

The public snapshot retains only dataset-independent regression tests from the original suite. The original release-specific tests and their case assertions are kept private. The sample evaluator remains available with the original dataset:

```bash
python code/evaluation/main.py
```

For live inference, create a root configuration file:

```bash
cp code/.env.example .env
```

Set your own Groq and Gemini API keys privately. Confirm account quotas and billing before starting. Model names are configurable; the models used during the historical run were `openai/gpt-oss-120b` and `gemini-3.1-flash-lite`.

```bash
# Small sample run (requires the official dataset and credentials)
python code/main.py --sample --max-calls 12
# Full competition-format run; consumes substantial inference quota
python code/score.py --prefetch
```

Repeat the scored command to resume. Keep `.runs/state.sqlite` locally. For detailed execution settings and limitations, see [implementation documentation](code/README.md).

## Code map

| Module | Responsibility |
| --- | --- |
| `score.py`, `main.py` | Execution, checkpoints and publication |
| `routing.py`, `agent.py`, `tools.py` | Semantic planning and bounded investigation |
| `evidence.py`, `metrics.py` | Historical evidence and numerical calculations |
| `allocation.py` | Divisible and fixed-offer optimization |
| `creative.py`, `media.py` | Creative eligibility and multimodal observations |
| `trials.py`, `benchmark.py`, `feasibility.py` | Comparisons and experiment planning |
| `compact.py`, `findings.py`, `recommend.py` | Evidence-grounded synthesis |
| `runtime.py`, `usage.py` | Caching, quota reservations and usage tracking |
| `validation.py`, `evaluation/` | Output checks and independent evaluation |

All modules above are under `code/`.

## Limitations

The implementation is tailored to the challenge schema and small allocation problems, not a general production advertising platform. Greedy allocation is not universally optimal for arbitrary overlapping constraints. Fixed-offer enumeration grows exponentially. Visual interpretation and ambiguous natural-language requirements remain uncertain, and automated evaluation cannot establish hidden-label accuracy. The local quota ledger cannot verify provider billing or external account consumption.

## Attribution

Challenge and original starter materials: [HackerRank Orchestrate — December 2026](https://github.com/interviewstreet/hackerrank-orchestrate-december26). This is an AI-assisted participant implementation, not an official HackerRank product. No license is asserted for third-party challenge materials; consult the applicable terms before redistribution.
