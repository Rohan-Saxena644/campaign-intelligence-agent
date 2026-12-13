"""Count shared planner calls once, including retries, even across checkpoint restarts."""
from collections import defaultdict
import json

from runtime import encode


def ledger(rt, first):
    records = []
    for ident, started, model, case_id, info in rt.db.execute(
            "SELECT id,started,model,case_id,info FROM calls WHERE id>=? ORDER BY id", (first,)):
        entry = json.loads(info) if info else {"status":"interrupted", "provider":"unknown"}
        records.append(dict(entry, id=ident, started=started, model=model, case_id=case_id))
    return records


def aggregate(calls):
    return (len(calls), *(sum(c.get(k) or 0 for c in calls) for k in ("input","output","total")),
            sum(c.get("total") is None for c in calls))


def report(rt, first, traces, directory, atomic):
    calls = ledger(rt, first)
    groups = defaultdict(list)
    for record in calls:
        groups[record["provider"], record["model"]].append(record)
    n = len(traces)
    lines = ["# Scored inference usage", "",
             f"The run covered {n} independent decisions. Figures come from the persisted API ledger, "
             "including rejected batches, repairs, superseded attempts and media inspections. "
             "Unknown usage is excluded from token sums and counted separately. Output includes "
             "all provider-reported tokens beyond the prompt.", "",
             "Provider | Model | Calls | Input | Output | Total | Tokens per case | Unknown usage | Estimated USD",
             "--- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---:"]
    for (provider, model), rows in [*sorted(groups.items()), (("All", "Combined"), calls)]:
        count, inp, out, total, missing = aggregate(rows)
        lines.append(f"{provider} | {model} | {count} | {inp} | {out} | {total} | {total/n:.2f} | {missing} | 0.00")
    media = [c for c in calls if c.get("modality") == "vision"]
    planning = {t["events"][0]["batch_call"] for t in traces}
    duplicates = sum(t["events"][0]["cache_hit"] for t in traces)
    assets = [f for t in traces for items in [*t["tools"]["visual"].values(),
              t["tools"].get("peer_visual", [])] for f in items]
    prior = {(a["hash"],str(a["windows"]),a["crop_pct"]) for a in assets
             if a["cache_hit"] and a.get("source_call",0)<first}
    lines.extend(["", "The estimate assumes the configured free tiers. Estimated total USD 0.00, "
                  "estimated per request USD 0.00. The provider responses do not verify billing. "
                  "No paid-equivalent pricing assumption is used.", "",
                  f"The accepted plans reference {len(planning)} distinct planning calls. "
                  f"{duplicates} requests reused an interpretation. Each decision used its own records. "
                  f"Vision accounted for {len(media)} calls and {aggregate(media)[3]} reported tokens. "
                  f"Of {len(assets)} asset references, {sum(bool(a['cache_hit']) for a in assets)} "
                  f"used cached observations in the final traces. {len(prior)} unique media inputs "
                  "used earlier development observations without new inference. Their original calls "
                  "are excluded from this run. The shared ledger includes fresh prefetches even if every "
                  "later read hit the cache.", "",
                  f"The ledger includes {sum(c['status']==429 for c in calls)} rate-limit responses. "
                  "Shared calls are counted once by ledger ID. Case IDs in the call log identify "
                  "the initiating request. Individual traces reference shared calls by ID."])
    atomic(directory/"usage_report.md", ("\n".join(lines)+"\n").encode())
    atomic(directory/"traces"/"calls.jsonl", "".join(encode(c)+"\n" for c in calls).encode())
