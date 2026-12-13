"""Development evaluation. Worked examples stay outside the prediction path."""
import csv
import json
from pathlib import Path
import sys
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from allocation import optimize
from evidence import DATA, Store, requests
from metrics import calculate
from evaluation.audit import audit
from validation import validate
from schemas import Plan


def review(path):
    """Reload release data and the serialized CSV independently of the runtime."""
    store = Store()
    requests_by_id = {r.case_id: r for r in requests(True) + requests()}
    csv_path = path.with_name("output.csv")
    if b"\r" in csv_path.read_bytes():
        raise ValueError("expected LF")
    with csv_path.open(encoding="utf8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != list(Plan.model_fields):
            raise ValueError("invalid header")
        rows = list(reader)
    traces = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    if not rows or len({r["case_id"] for r in rows}) != len(rows) or len(rows) != len(traces):
        raise ValueError("invalid or incomplete CSV/trace coverage")
    verdicts = []
    for row, trace in zip(rows, traces):
        cid = row["case_id"]
        try:
            case = store.fetch(requests_by_id[cid])
            parsed = {k: json.loads(v) if k.endswith("_json") else v for k, v in row.items()}
            plan = validate(case, trace)
            if Plan.model_validate(parsed) != plan:
                raise ValueError("CSV diverged from trace")
            result = audit(case, trace)
            verdict = "REVIEW" if "review" in result else "PASS"
            tools = trace["tools"]
            steps = [f"{len(case.deliveries)} delivery snapshots at {case.request.as_of}",
                     f"{len(plan.comparisons_json)} comparisons"]
            if tools["clearance"]:
                steps.append(f"{sum(d['allowed'] for d in tools['clearance'].values())} cleared units")
            if tools.get("benchmark"):
                steps.append("reference " + tools["benchmark"]["reference"])
            if tools.get("test_cost"):
                steps.append(f"test USD {tools['test_cost']['estimated_cost_usd']}")
            steps.extend([result, f"USD {plan.unallocated_budget_usd} held"])
            verdicts.append(f"{cid} | {verdict} | " + ", ".join(steps))
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as error:
            verdicts.append(f"{cid} | FAIL | {str(error).splitlines()[0][:140]}")
    report = ["# Whole-agent evaluation", "",
              f"{sum('| PASS |' in v for v in verdicts)} of {len(verdicts)} passed the checks below. "
              "A pass means the CSV matches the plan and the selected evidence, calculations, comparisons, "
              "clearance provenance and allocation satisfy the automated checks. This does not measure "
              "hidden accuracy or independently label pixels and free-text interpretations.", "",
              "Each case ID identifies its entry in traces/traces.jsonl. Inspect evidence for the report "
              "IDs and blockers, tools for signed clearances and experiment calculations, and plan for "
              "the checked recommendation.", "", "Case | Verdict | Checks", "--- | --- | ---", *verdicts]
    path.with_name("evaluation.md").write_text("\n".join(report)+"\n", encoding="utf8")
    print("\n".join(verdicts))
    return any("| FAIL |" in v for v in verdicts)


def placements(rows):
    return sorted((x["scope"]["scope_id"], x["ad_variant_id"], Decimal(str(x["allocation_usd"])))
                  for x in rows)


def compare_metrics(expected, actual):
    errors = []
    index = {(x["scope"]["scope_id"], x["ad_variant_id"]): x for x in actual}
    for row in expected:
        key = row["scope"]["scope_id"], row["ad_variant_id"]
        if key not in index:
            errors.append((key, "missing"))
            continue
        for kind in ("primary", "secondary"):
            for field in ("name", "value", "status", "unit", "meets_limit", "operator", "limit"):
                if row[kind].get(field) != index[key][kind].get(field):
                    errors.append((key, kind, field))
    return errors


def evaluate(path=None):
    store = Store()
    samples = {r.case_id: r for r in requests(True)}
    with (DATA / "sample_output.csv").open() as f:
        expected = {x["case_id"]: x for x in csv.DictReader(f)}
    if path:
        traces = [json.loads(line) for line in path.read_text().splitlines()]
        plans = {x["plan"]["case_id"]: x["plan"] for x in traces}
        if not traces or len(plans) != len(traces):
            raise ValueError("empty or duplicate cases")
    else:
        plans = {}
        for req in samples.values():
            case = store.fetch(req)
            candidates = [calculate(case, d) for d in case.deliveries.values()]
            allocations, _ = optimize(req, candidates)
            plans[req.case_id] = dict(allocations_json=[a.model_dump() for a in allocations],
                                      decision_metrics_json=[c.metric.model_dump() for c in candidates],
                                      unallocated_budget_usd=req.budget_usd - sum(a.allocation_usd for a in allocations))
    errors = {}
    count = 0
    for cid, plan in plans.items():
        ref = expected[cid]
        metrics = json.loads(ref["decision_metrics_json"])
        count += len(metrics)
        problems = compare_metrics(metrics, plan["decision_metrics_json"])
        if placements(json.loads(ref["allocations_json"])) != placements(plan["allocations_json"]):
            problems.append("allocation")
        if Decimal(ref["unallocated_budget_usd"]) != Decimal(str(plan["unallocated_budget_usd"])):
            problems.append("balance")
        if path:
            for name in ("creative_recommendations_json", "comparisons_json"):
                if len(plan[name]) != len(json.loads(ref[name])):
                    problems.append(name)
            for test in plan["comparisons_json"]:
                for field in ("estimated_cost_usd", "available_for_test_usd", "fits_budget"):
                    if not any(other.get(field) == test.get(field) for other in json.loads(ref["comparisons_json"])):
                        problems.append(field)
        if problems:
            errors[cid] = problems
    print("trace" if path else "numerical baseline", len(plans), "cases,", count, "metrics, differences", errors)
    return errors


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    failed = review(path) if path else False
    if not path or path.parent.parent.name == "sample":
        failed |= bool(evaluate(path))
    sys.exit(failed)
