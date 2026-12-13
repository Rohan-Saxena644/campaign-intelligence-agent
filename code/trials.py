"""Assignment-aware experiment reconstruction and controlled follow-ups."""
from collections import defaultdict
from dataclasses import replace
from fractions import Fraction

from metrics import passes
from schemas import Comparison


def reconstruct(case, candidates):
    by_id = {c.did: c for c in candidates}
    groups = defaultdict(lambda: defaultdict(list))
    for row in case.reports["ab_tests"]:
        groups[row["comparison_id"]][row["arm_id"]].append(row)
    trials = []
    adjusted = dict(by_id)
    for cid, arms in sorted(groups.items()):
        summaries = []
        varied = set()
        rows = [row for group in arms.values() for row in group]
        observed = [by_id[x["delivery_id"]] for x in rows]
        for field, label in (("cta", "CTA"), ("media_path", "media"), ("ad_copy", "body copy")):
            if len({c.delivery[field] for c in observed}) > 1:
                varied.add(label)
        assignment = " ".join(x["assignment_method"] for x in rows).lower()
        invalid = any(x in assignment for x in ("refill delivery", "cannot clear", "unlinked roster",
                                                "repeat shoppers", "never used", "opt-in reminder"))
        for field in ("region", "channel", "audience", "language", "device", "os"):
            if len({c.scope[field] for c in observed}) > 1:
                varied.add(field)
        if any("destination" in x["changed_element"] for x in rows):
            varied.add("destination")
        for arm, blocks in sorted(arms.items()):
            members = [by_id[b["delivery_id"]] for b in blocks]
            audits = {x.audit["window_days"] for x in members if x.audit}
            clean = len(members) == 1 or (
                not invalid and len(audits) == 1 and len({c.key for c in members}) == 1 and
                any(t in assignment for t in ("disjoint subjects", "passed deduplication",
                                               "randomized share", "both treatment batches")))
            if not clean:
                for c in members:
                    c.reasons.append("unverified assignment or deduplication")
            for group in ([members] if clean else [[c] for c in members]):
                cost = sum(c.metric.spend_usd for c in group)
                counts = [c.metric.qualifying_outcomes for c in group]
                count = None if None in counts else sum(counts)
                nums = [c.metric.secondary.numerator for c in group]
                dens = [c.metric.secondary.denominator for c in group]
                n = None if None in nums else sum(nums)
                den = None if None in dens else sum(dens)
                req = case.request
                ok = passes(n, den, req.secondary_operator, req.secondary_limit_pct)
                c = group[0]
                if len(group) == 1 and c.uncertainty:
                    ok = c.uncertainty["meets_limit"]
                primary = c.metric.primary.value
                if len(group) > 1:
                    if req.objective != "cost_per_outcome":
                        raise ValueError("unsupported pooled objective")
                    primary = float(round(cost/count, 2)) if count else None
                    reasons = [x for x in c.reasons if not x.startswith("secondary ")]
                    if ok is not True:
                        reasons.append("pooled secondary failed or pending")
                    if not count:
                        reasons.append("pooled outcome unresolved")
                    adjusted[c.did] = replace(c, score=Fraction(count or 0)/Fraction(cost) if cost else Fraction(0),
                                              reasons=reasons)
                    for extra in group[1:]:
                        adjusted.pop(extra.did)
                summaries.append(dict(arm=arm, deliveries=[x.did for x in group], ad=c.key[1],
                                      spend=cost, outcomes=count, primary=primary, numerator=n,
                                      denominator=den, meets_limit=ok, assigned=clean,
                                      bounds=c.uncertainty if len(group)==1 else None,
                                      days=sorted(audits), status="pending" if any(
                                          "pending" in (x.metric.primary.status, x.metric.secondary.status)
                                          for x in group) else "confirmed" if ok is not None else "unavailable"))
        changed = list(dict.fromkeys(r["changed_element"] for r in rows if r["arm_id"] == sorted(arms)[-1]))
        if any("playback" in x for x in changed):
            varied.add("playback window")
        if any("both cup composition" in x for x in changed):
            varied.update(["cup composition", "flavor"])
        if any("language" in x.lower() for x in changed):
            varied.add("copy language")
            varied.discard("body copy")
        invalid |= any(not a["assigned"] for a in summaries)
        reason = rows[0]["assignment_method"]
        if invalid:
            inference = "Assignment is compromised. Do not pool the refill or credit the edit. " + reason
        elif any(a["status"] != "confirmed" for a in summaries):
            inference = "Wait for both arms to settle before attributing a change."
        elif len(varied) > 1:
            inference = "Compare whole delivered variants. Multiple changes preclude single-element attribution."
        else:
            inference = "The assigned comparison supports the observed contrast within this cohort."
        trials.append(dict(comparison_id=cid, arms=sorted(arms), results=summaries,
                           varied=sorted(varied) + changed, held_fixed=[rows[0]["held_fixed"]],
                           inference=inference, assignment=reason, compromised=invalid))
    return list(adjusted.values()), trials


def comparison(req, trial, visual):
    summaries = []
    for a in trial["results"]:
        n, d = a["numerator"], a["denominator"]
        rate = f"{n}/{d} ({100*n/d:.2f}%)" if n is not None and d else a["status"]
        if a.get("bounds"):
            b = a["bounds"]
            rate = f"pending, bounded at {b['lower_pct']:g}% to {b['upper_pct']:g}%"
        primary = a["primary"] if a["primary"] is not None else a["status"]
        result = "passes" if a["meets_limit"] else "fails" if a["meets_limit"] is False else "unresolved"
        count = a["outcomes"] if a["outcomes"] is not None else a["status"]
        summaries.append(f"{a['arm']} {a['ad']} ({', '.join(a['deliveries'])}): USD {a['spend']}, "
                         f"{count} qualifying, {req.objective} {primary}, {req.secondary_metric} "
                         f"{rate} {result}, {a['status']}.")
    results = trial["results"]
    if len(results) == 2 and all(a["outcomes"] is not None for a in results) and results[0]["spend"] == results[1]["spend"]:
        summaries.append(f"At equal spend, the second arm delivered "
                         f"{results[1]['outcomes']-results[0]['outcomes']:+d} qualifying outcomes.")
    differences = [visual[did] for a in results for did in a["deliveries"] if did in visual]
    return Comparison(status="analyzed", comparison_id=trial["comparison_id"], arms=trial["arms"],
                      varied=trial["varied"] + differences, held_fixed=trial["held_fixed"],
                      finding=" ".join(summaries + [trial["inference"]]))

