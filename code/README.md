# Implementation and execution guide

Run from the checkout root in Python 3.12. Create a local virtual environment as described in the root README. The official dataset must be obtained separately.

```sh
.venv/bin/python -m pip install -r code/requirements.txt
.venv/bin/python -m pytest -q code/tests
.venv/bin/python code/evaluation/main.py
```

The numerical comparison runs locally on all 37 worked samples. Only evaluation and regression tests read the worked answers. The original private suite used supplied evidence, synthetic mutations, real FFmpeg frame extraction and simulated network responses. This public snapshot retains dataset-independent tests only.

## Live development run

Configure credentials in the environment or root .env using code/.env.example as a template. Set the scheduling ceilings to fit the active free project. The default model is Groq GPT-OSS 120B. Use --provider gemini for Gemini Flash-Lite. The visual tool uses Gemini and can transmit selected frames when requested.

```sh
.venv/bin/python code/main.py --sample --cases case_12 case_13 case_25 case_35 case_636 --max-calls 12
.venv/bin/python code/evaluation/main.py .runs/sample/78eaa5d049f4/traces.jsonl
```

Use the directory printed by the first command if the case selection or model changes. Each successful run writes output.csv and traces.jsonl there. Selected scored development cases use --cases without --sample. Repeat a command to resume or pass --max-calls 0 to require cached results. --fresh recomputes plans while retaining reusable observations and interpretations. The single-worker SQLite ledger reserves calls before transmission. Local daily ceilings apply over a rolling 24 hours. External usage and account billing are outside the ledger.

## Scope

The planner chooses allowlisted evidence tools and extracts explicit minima and prices. The controller retrieves case-specific records through read-only SQLite, selects dated snapshots, checks eligibility and calculates monetary amounts with Decimal. Divisible allocations prioritize benefit per dollar, breaking ties by scope, ad and delivery. Fixed offers use direct comparison or subset enumeration. The model selects evidence to emphasize, can ask for another tool and can propose copy. The renderer draws numerical claims from calculated facts. Live generation can vary between runs.

The visual tool sends numbered image tiles to Gemini. It samples each served interval, records the decoded presentation timestamp and caches observations by content, interval, crop, question, model and prompt. The creative check evaluates each placement against current restrictions. An experiment can compare a wider set of variants than the eligible rollout. The assignment tool excludes contaminated refills and combines verified disjoint treatment batches. The feasibility tool prices each alternative separately and adds whole delivery and review days.

Run the evaluator on a traces.jsonl file alongside its output.csv. It checks the serialized rows against traces, reloads the case, verifies sources and time windows, recomputes arithmetic and compares allocations against a separate enumeration of feasible orders. It writes evaluation.md beside the traces. On sample runs it also checks worked allocation sets, balances, metric fields, recommendation counts and priced test fields. A pass applies to those checks. Media hashes and time bounds establish provenance. Visual interpretation, natural language quality and the completeness of parsed contract terms still require review.

The local ledger records attempts, including interrupted reservations. Each trace records calls made by that execution, with reused interpretations and observations marked separately. Local ceilings are conservative development settings. Confirm active free limits before sizing a larger run. Generated sample files and local checkpoints stay in .runs/.

## Scored run and resume

Run from the checkout root with the unmodified dataset and your own configured provider projects. Use Python 3.12 and the dependencies above.

```sh
.venv/bin/python code/score.py --prefetch
```

The command reads uncommitted credentials from the environment or root .env. It sends small batches of independent questions to Groq GPT-OSS 120B. The model chooses investigation tools and a focus per item. The controller checks tool names and dispatches against each request's isolated evidence. Numeric findings and protected edits are rendered locally. An unresolved edit gets a short, case-specific model request. Gemini 3.1 Flash-Lite inspects served frames and stills. The router reserves Gemini for vision and longer clearance decisions when capacity permits. Ambiguous matches can trigger direct inspection and a separate adjudication. Supply only free-tier keys. The software cannot verify account billing.

The default scored ceilings in routing.configure are local safety limits in RPM, TPM, RPD and TPD order. Groq uses 20, 7600, 950, 195000. Gemini uses 5, 10000, 150, 190000. Environment values can lower them. The development defaults are deliberately smaller. Only one model per provider is budgeted. Daily limits count the previous 24 hours of local reservations including unfinished calls. The server can impose tighter limits or share allocation with outside workloads. Check account limits before starting or resuming. A permanent failure or exhausted quota requires investigation before resuming. No automatic key rotation or billing changes occur.

Repeat the scored command to resume. A run with insufficient evidence or headroom exits incomplete. Keep .runs/state.sqlite across interruptions. It holds the API ledger, validated semantic batches, media observations, case-specific model results and independently audited plans. Do not run unrelated experiments against the ledger between starting and completing a scored run, as the report counts all attempts from the first scored reservation. Use --ready-only --max-calls 0 for offline validation of available results. Scored output is published only after 500 validated checkpoints survive reloading and independent evaluation in input order. The writer produces root output.csv, code/evaluation/traces/traces.jsonl, code/evaluation/traces/calls.jsonl and both evaluation reports. To independently rerun the CSV evaluator, use the matching trace and CSV pair in the local staging directory.

```sh
.venv/bin/python code/evaluation/main.py .runs/scored/traces.jsonl
```

Model sampling, available service versions and factual cache contents can affect results. Reusing a question interpretation or an asset observation never transfers a portfolio decision to another case.
