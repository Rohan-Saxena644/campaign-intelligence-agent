"""Phase 7. Atomic publish only after complete, ordered, independently checked coverage."""
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import os
from tempfile import NamedTemporaryFile
from time import monotonic

from agent import run
from evidence import Store, requests, ROOT, DATA
from evaluation.audit import audit
from main import write_results
from routing import configure, prepare, signature
from runtime import digest, encode, RUNS, version
from validation import validate, require


STAGE = RUNS / "scored"
EVAL = Path(__file__).parent / "evaluation"


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def checkpoint(rt, case, build):
    req = case.request
    key = digest(["scored", build, rt.model("groq"), rt.model("gemini"), req.model_dump(mode="json")])
    trace = rt.get(key)
    if trace:
        try:
            validate(case, trace)
            audit(case, trace)
            return trace, False
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    trace = run(case, rt, "groq")
    validate(case, trace)
    result = audit(case, trace)
    trace.update(version=build, validation="passed", audit=result)
    rt.put(key, trace)
    return trace, True


def verify(directory, rows):
    data = (directory / "output.csv").read_bytes()
    require(b"\r" not in data, "expected LF")
    with (directory / "output.csv").open(encoding="utf8", newline="") as f:
        csv_rows = csv.DictReader(f)
        require(csv_rows.fieldnames == (DATA/"output.csv").read_text().strip().split(","), "header")
        seen = []
        for row in csv_rows:
            seen.append(row["case_id"])
            for name, v in row.items():
                if name.endswith("_json"):
                    items = json.loads(v)
                    require(isinstance(items, list) and all(isinstance(i, dict) for i in items), "array of objects")
                    require(encode(items) == v and "\n" not in v, "compact JSON")
    require(len(seen) == 500 and seen == [r.case_id for r in rows], "scored coverage")


def publish(rt, rows, traces, first):
    from evaluation.main import review
    from usage import report
    write_results(STAGE, traces)
    verify(STAGE, rows)
    path = STAGE / "traces.jsonl"
    require(not review(path), "independent CSV audit")
    report(rt, first, traces, EVAL, atomic)
    atomic(EVAL / "traces" / "traces.jsonl", path.read_bytes())
    atomic(EVAL / "evaluation.md", (STAGE/"evaluation.md").read_bytes())
    atomic(ROOT / "output.csv", (STAGE/"output.csv").read_bytes())


def execute(rt, rows, build, first):
    store = Store()
    traces, failures = [], {}
    start = monotonic()
    fresh = 0
    for r in rows:
        if not rt.get(signature(rt, r)):
            continue
        try:
            trace, new = checkpoint(rt, store.fetch(r), build)
        except (ValueError, KeyError, RuntimeError, TypeError, IndexError, ArithmeticError) as error:
            message = type(error).__name__ + " " + str(error).splitlines()[0][:170]
            failures[r.case_id] = message
            if len(failures) <= 12:
                print(r.case_id, message, flush=True)
            continue
        traces.append(trace)
        fresh += new
        if len(traces) % 25 == 0:
            print(datetime.now().isoformat(timespec="seconds"), len(traces), "validated", fresh, "fresh",
                  len(rt.calls), "calls", sum(c.get("total") or 0 for c in rt.calls), "tokens", flush=True)
    state = dict(build=build, elapsed=round(monotonic()-start, 3), fresh=fresh,
                 validated=[t["plan"]["case_id"] for t in traces], failures=failures,
                 waiting_for_planning=len(rows)-len(traces)-len(failures))
    atomic(STAGE/"progress.json", encode(state).encode())
    print("validated", len(traces), "fresh", fresh, "deferred/errors", len(failures),
          "awaiting plan", state["waiting_for_planning"], "elapsed", state["elapsed"], flush=True)
    if len(traces) == len(rows):
        publish(rt, rows, traces, first)
        return True
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefetch", action="store_true", help="Batch approved stills and peer references")
    parser.add_argument("--max-calls", type=int, default=280)
    parser.add_argument("--ready-only", action="store_true", help="Use available planner results only")
    parser.add_argument("--first-call", type=int, help="Include earlier scored attempts from this ledger row")
    args = parser.parse_args()
    rt = configure(args.max_calls)
    rows = requests()
    build = version(False)
    run_id = digest(["first", [r.model_dump(mode="json") for r in rows]])
    first = rt.get(run_id) or args.first_call or rt.db.execute("SELECT coalesce(max(id),0)+1 FROM calls").fetchone()[0]
    rt.put(run_id, first)
    if not args.ready_only:
        prepare(rt, rows)
    if args.prefetch and rt.remaining:
        from media import prefetch
        store = Store()
        prefetch(rt, (store.fetch(r) for r in rows if rt.get(signature(rt, r))))
    if not execute(rt, rows, build, first):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
