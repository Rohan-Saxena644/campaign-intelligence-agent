import argparse
import csv
import os
from decimal import Decimal
from tempfile import NamedTemporaryFile

from agent import run
from evidence import Store, requests
from runtime import MODELS, RUNS, Runtime, digest, encode, version
from schemas import Plan
from validation import validate


def write_results(directory, traces):
    directory.mkdir(exist_ok=True, parents=True)
    for filename in ("traces.jsonl", "output.csv"):
        with NamedTemporaryFile("w", encoding="utf8", dir=directory, newline="", delete=False) as f:
            if filename.endswith(".csv"):
                writer = csv.DictWriter(f, fieldnames=list(Plan.model_fields), lineterminator="\n")
                writer.writeheader()
                for trace in traces:
                    row = {k: encode(v) if k.endswith("_json") else v
                           for k, v in trace["plan"].items()}
                    row["unallocated_budget_usd"] = format(Decimal(str(row["unallocated_budget_usd"])), ".2f")
                    writer.writerow(row)
            else:
                for trace in traces:
                    f.write(encode(trace) + "\n")
        os.replace(f.name, directory / filename)


def main():
    parser = argparse.ArgumentParser(description="Investigate sample requests or selected development cases.")
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--provider", choices=MODELS, default="groq")
    parser.add_argument("--max-calls", type=int, default=12)
    parser.add_argument("--fresh", action="store_true", help="Recompute plans while retaining factual caches")
    args = parser.parse_args()
    if not args.cases and not args.sample:
        parser.error("Select development cases or use --sample")
    rows = [r for r in requests(args.sample) if not args.cases or r.case_id in args.cases]
    if args.cases and len(rows) != len(set(args.cases)):
        parser.error("unknown case for this split")
    store = Store()
    runtime = Runtime(max_calls=args.max_calls)
    build = version(args.sample)
    config = [args.provider, runtime.model(args.provider), runtime.model("gemini")]
    traces = []
    for req in rows:
        case = store.fetch(req)
        key = digest([build, config, req.model_dump(mode="json")])
        cached = None if args.fresh else runtime.get(key)
        if cached:
            try:
                validate(case, cached)
            except (ValueError, KeyError, TypeError):
                cached = None
        trace = cached or run(case, runtime, args.provider)
        plan = validate(case, trace)
        trace.update(version=build, validation="passed", checkpoint_hit=bool(cached))
        if not cached:
            runtime.put(key, trace)
        traces.append(trace)
        print(req.case_id, "cached" if cached else "validated", "remaining USD", plan.unallocated_budget_usd, flush=True)
    split = "sample" if args.sample else "development"
    directory = RUNS / split / digest([config, [r.case_id for r in rows]])[:12]
    write_results(directory, traces)
    print(directory, "fresh calls", len(runtime.calls), "reported tokens",
          sum(c.get("total") or 0 for c in runtime.calls))


if __name__ == "__main__":
    main()
