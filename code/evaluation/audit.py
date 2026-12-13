"""Independent trace audit. Use release records and a separate allocation oracle."""
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from itertools import permutations
from math import ceil
from datetime import date, timedelta
import hashlib
import re

from media import asset_path
from runtime import digest
from schemas import Plan
from validation import require


def numeric(value):
    return Decimal(str(value))


def check_media(case, tools, funded):
    if "placement approval requires" in case.request.question.lower():
        require(all(k in tools["clearance"] for k,d in case.deliveries.items() if
                    case.scopes[d["scope_id"]]["eligible"]), "unverified client placement clause")
    for row in case.limits:
        if row["reason"].startswith("Signed trafficking handoff"):
            delivered = [did for did, d in case.deliveries.items()
                         if d["ad_id"] == row["ad_id"] and d["scope_id"] == row["scope_id"]]
            require(all(did in tools["clearance"] for did in delivered), "missing placement inspection")
    if case.reference:
        ref = case.reference["delivery"]
        benchmark = tools["benchmark"]
        require(benchmark["reference"] == ref["delivery_id"], "wrong benchmark")
        if ref["ad_source"] == "peer":
            media = tools["peer_visual"]
            require([x["path"] for x in media] == ref["media_path"].splitlines(), "foreign peer creative")
            for x in media:
                require(hashlib.sha256(asset_path(x["path"]).read_bytes()).hexdigest() == x["hash"], "peer image")
        if benchmark["comparable"]:
            client = benchmark["client_report"]
            reference = next((x for x in case.reference["reports"] if x["event"] == client["event"]), None)
            require(reference and client["event"] == "outbound_click" and
                    "partial" not in reference["measurement_definition"].lower(), "incompatible peer metric")
    for did, items in tools["visual"].items():
        d = case.deliveries[did]
        paths = d["media_path"].splitlines()
        require({x["path"] for x in items} == set(paths), "missing or foreign carousel card")
        spans = sorted((r["segment_start_ms"], r["segment_end_ms"]) for r in
                       case.reports["video_segment_metrics"] if r["delivery_id"] == did)
        for fact in items:
            path = asset_path(fact["path"])
            require(hashlib.sha256(path.read_bytes()).hexdigest() == fact["hash"], "asset hash")
            require(fact["points"] and all(x["detail"].strip() for x in fact["points"]), "empty media evidence")
            if path.suffix == ".mp4":
                times = [x["ms"] for x in fact["points"]]
                require(all(isinstance(t, int) and t >= 0 for t in times), "missing timestamps")
                if spans:
                    require(all(any(a <= t < b for t in times) for a, b in spans)
                            and all(any(a <= t < b for a, b in spans) for t in times), "playback window")
    for did, verdict in tools["clearance"].items():
        d = case.deliveries[did]
        if (d["scope_id"], d["ad_id"]) in funded:
            require(verdict["allowed"], "creative clearance")
        reason = verdict["rule"]
        require(reason in case.request.question or any(reason in x["reason"] and x["ad_id"] == d["ad_id"]
                and x["scope_id"] == d["scope_id"] for x in case.limits), "unsupported creative rule")
        if verdict["allowed"]:
            if d["media_path"] and "body copy" not in reason:
                require(did in tools["visual"], "missing signed media evidence")
                points = [p for x in tools["visual"][did] for p in x["points"]]
                require(verdict["points"] and all(0 <= i < len(points) and
                        points[i]["detail"] in tools["cues"][did] for i in verdict["points"]), "cue provenance")
            if "exactly one image" in reason:
                require(len(d["media_path"].splitlines()) == 1, "single image inventory")
            if "Swipe inventory" in reason:
                require(len(d["media_path"].splitlines()) > 1, "carousel inventory")
            if "caption-only" in reason:
                require(not d["media_path"], "text-only placement")
            if "top 76%" in reason:
                require(any(x["crop_pct"] == 76 for x in tools["visual"][did]), "missing approved crop")
            if "body copy" in reason:
                require(("Telugu" in reason) == bool(re.search(r"[\u0c00-\u0c7f]", d["ad_copy"])), "language")


def check_experiments(case, plan, tools, records):
    assignments = case.reports["ab_tests"]
    expected = {a["comparison_id"] for a in assignments}
    analyzed = [x for x in plan.comparisons_json if x.status == "analyzed"]
    require({x.comparison_id for x in analyzed} == expected, "missing experiment")
    for comparison in analyzed:
        rows = [x for x in assignments if x["comparison_id"] == comparison.comparison_id]
        require(set(comparison.arms) == {x["arm_id"] for x in rows}, "arm IDs")
        trial = next(x for x in tools["trials"] if x["comparison_id"] == comparison.comparison_id)
        require(sorted(did for a in trial["results"] for did in a["deliveries"]) ==
                sorted(x["delivery_id"] for x in rows), "incomplete or duplicated assignment")
        if len({case.deliveries[x["delivery_id"]]["cta"] for x in rows}) > 1:
            require("CTA" in comparison.varied, "hidden CTA change")
        for row in rows:
            require(row["delivery_id"] in comparison.finding, "missing arm delivery")
        for summary in trial["results"]:
            ids = summary["deliveries"]
            assigned = [r for r in rows if r["arm_id"] == summary["arm"]]
            require(set(ids) <= {x["delivery_id"] for x in assigned}, "unassigned delivery")
            if len(ids) > 1:
                require(all("Refill delivery" not in x["assignment_method"] for x in assigned), "invalid pooling")
            require(sum(numeric(case.deliveries[k]["spend_usd"]) for k in ids) == numeric(summary["spend"]),
                    "arm spend")
            for key in ("outcomes", "numerator", "denominator"):
                values = [records[x][key] for x in ids]
                expected_value = None if None in values else sum(values)
                require(summary[key] == expected_value, "arm " + key)
            if summary["outcomes"] and case.request.objective == "cost_per_outcome":
                ratio = numeric(summary["spend"]) / summary["outcomes"]
                require(float(round(ratio, 2)) == summary["primary"], "pooled cost")
            if summary["numerator"] is not None and summary["denominator"]:
                rate = Fraction(100*summary["numerator"], summary["denominator"])
                limit = case.request.secondary_limit_pct
                ok = rate <= limit if case.request.secondary_operator == "<=" else rate >= limit
                require(summary["meets_limit"] == ok, "pooled secondary verdict")
    cost = tools.get("test_cost")
    proposed = [x for x in plan.comparisons_json if x.status == "proposed"]
    if cost:
        require(len(proposed) == 1, "priced proposal missing")
        p = proposed[0]
        terms = next((r["reason"] for r in case.limits if r["limit_id"] == cost["source_id"]),
                     case.request.question)
        require(str(int(p.estimated_cost_usd)) + " total" in terms or
                (f"{int(p.media_per_arm_usd)}" in terms and
                 (not p.setup_usd or f"{int(p.setup_usd)}" in terms)), "missing pricing evidence")
        require(p.estimated_cost_usd == 2*p.media_per_arm_usd+p.setup_usd, "test price")
        require(p.available_for_test_usd == plan.unallocated_budget_usd and
                p.fits_budget == (p.estimated_cost_usd <= p.available_for_test_usd), "test funds")
        if p.start:
            require(p.fits_capacity == (p.available_per_arm >= p.required_per_arm), "arm capacity")
            days = ceil(p.required_per_arm/p.daily_per_arm) + p.review_days
            result = date.fromisoformat(p.start) + timedelta(days=days)
            require(result.isoformat() == p.result_on and (p.result_on <= p.deadline) == p.fits_deadline,
                    "settlement deadline")
            require(not any(x["feasible"] and (not p.feasible or x["required_per_arm"] > p.required_per_arm)
                            for x in p.options), "larger feasible slot")
    for p in proposed:
        require(p.comparison_id is None and len(p.varied) == 1 and p.decision_rule and
                case.request.secondary_metric in p.decision_rule and case.request.success_event in p.decision_rule,
                "uncontrolled or incomplete test")
        if tools["clearance"]:
            require(any("clearance" in x for x in p.held_fixed), "test drops placement restrictions")
        if tools.get("peer_idea"):
            require(not re.search(r"\bfree delivery\b|\d+% off", " ".join(p.varied), re.I),
                    "unauthorized peer offer")


def latest(rows):
    applicable = []
    for row in rows:
        note = (row.get("measurement_definition") or row.get("reason") or "").lower()
        if note.startswith(("operational dashboard", "planning deck", "dashboard placeholder", "next-cycle")):
            continue
        signed = note.startswith(("signed ", "final ", "updated operations"))
        applicable.append((signed, row.get("effective_on", ""), row["reported_on"], row))
    return max(applicable, key=lambda x: x[:3])[-1] if applicable else None


def portfolio_oracle(case, funded):
    """Compare the two mutually exclusive interpretations of a bundled booking."""
    q = case.request.question
    prices = [numeric(x) for x in re.findall(r"\$(\d+) on ", q)]
    counts = list(map(int, re.findall(r"for (\d+)(?= qualifying orders|\. The bundle)", q)))
    cohorts = [(int(n), int(d)) for d, n in re.findall(r"from (\d+) installs with (\d+)", q)]
    cohorts += [tuple(map(int, x)) for x in re.findall(r"(\d+) (?:uninstall )?from (\d+) [\w ]+? installs", q)]
    locations = re.findall(r"on (ad_\d+) in (.*?) for", q)
    require(len(prices) == len(counts) == len(cohorts) == 4 and len(locations) == 2, "signed portfolio terms")
    keys = [(next(k for k, s in case.scopes.items() if s["region"] == region and s["eligible"]), ad)
            for ad, region in locations]
    market_limit = re.search(r"(\d+)% uninstall cap in every funded market", q)
    feasible = [(0, {})]
    for subset in ((0,), (1,), (0, 1), (2, 3)):
        plan = {keys[i % 2]: prices[i] for i in subset}
        if sum(plan.values()) > case.request.budget_usd:
            continue
        caps = []
        for key, value in plan.items():
            limit = latest([r for r in case.limits if (r["scope_id"], r["ad_id"]) == key])
            caps.append(value <= numeric(case.scopes[key[0]]["max_spend_usd"]) and
                        (not limit or value <= numeric(limit["max_spend_usd"])))
        if not all(caps):
            continue
        if market_limit and any(100*cohorts[i][0] > int(market_limit[1])*cohorts[i][1] for i in subset):
            continue
        n, d = (sum(x) for x in zip(*(cohorts[i] for i in subset)))
        if 100*n <= case.request.secondary_limit_pct*d:
            feasible.append((sum(counts[i] for i in subset), plan))
    require(funded == max(feasible, key=lambda x: x[0])[1], "suboptimal or incompatible portfolio")


def check_optimum(case, funded, options, blocks):
    """Enumerate feasible orderings for the small divisible problems, independently of agent ranking."""
    req = case.request
    if "fixed booking options" in req.question:
        portfolio_oracle(case, funded)
        return "optimal fixed portfolio"
    names = re.search(r"shared cap covers (ad_\d+) and (ad_\d+)", req.question)
    joint = set(names.groups()) if names else set()
    caps = [(day, numeric(amount)) for day, amount in re.findall(
        r"published and effective on ([\d-]+) (?:is|was) \$(\d+)", req.question) if day <= str(req.as_of)]
    shared = max(caps)[1] if caps else req.budget_usd
    require(set(funded) <= options.keys(), "ineligible funding")
    require(all(0 < v <= options[k][0] for k, v in funded.items()), "spend cap")
    require(sum(v for k, v in funded.items() if k[1] in joint) <= shared, "joint cap")
    for scope in case.scopes.values():
        used = sum(v for k, v in funded.items() if k[0] == scope["scope_id"])
        if scope["max_spend_usd"] is not None:
            require(used <= numeric(scope["max_spend_usd"]), "market cap")
    if any(w in req.question.lower() for w in ("no partial blocks", "full-budget alternatives", "one more $")):
        require(len(funded) <= 1 and all(v == blocks[k][0] for k, v in funded.items()), "indivisible block")
        best = max([0] + [val for k, (price, val) in blocks.items() if k in options and price <= options[k][0]])
        require(sum(blocks[k][1] for k in funded) == best, "suboptimal booking")
        return "optimal whole booking"
    best = Fraction(0)
    for order in permutations(options):
        available, remaining = req.budget_usd, shared
        used, value = defaultdict(Decimal), Fraction(0)
        for key in order:
            cap, rate = options[key]
            market = case.scopes[key[0]]["max_spend_usd"]
            room = numeric(market)-used[key[0]] if market is not None else available
            amount = min(cap, room, available, remaining if key[1] in joint else available)
            value += Fraction(amount) * rate
            used[key[0]] += amount
            available -= amount
            if key[1] in joint:
                remaining -= amount
        best = max(best, value)
    actual = sum(Fraction(amount)*options[k][1] for k, amount in funded.items())
    require(actual == best, "suboptimal feasible plan")
    return "optimal under verified eligibility"


def audit(case, trace):
    req, tools = case.request, trace["tools"]
    plan = Plan.model_validate(trace["plan"])
    require(trace["request"] == req.model_dump(mode="json") and plan.case_id == req.case_id
            and trace["brief_hash"] == digest(case.brief), "wrong brief or request")
    funded = {(a.scope.scope_id, a.ad_variant_id): a.allocation_usd for a in plan.allocations_json}
    require(len(funded) == len(plan.allocations_json) and
            sum(funded.values()) + plan.unallocated_budget_usd == req.budget_usd, "budget")
    require(len(trace["evidence"]) == len(case.deliveries) == len(plan.decision_metrics_json), "coverage")
    check_media(case, tools, funded)
    ids = {x.source_id for x in plan.evidence_refs_json}
    require(set(trace["support"]) <= case.deliveries.keys(), "unknown support")
    records, options, blocks = {}, {}, {}
    minimum = re.search(r"at least (\d+) confirmed outcomes", req.question, re.I)
    for d, row, metric in zip(case.deliveries.values(), trace["evidence"], plan.decision_metrics_json):
        did = d["delivery_id"]
        key = d["scope_id"], d["ad_id"]
        scope = case.scopes[key[0]]
        require(row["delivery"] == d and row["scope"] == scope and
                key == (metric.scope.scope_id, metric.ad_variant_id), "retrieval")
        outcome = latest([x for x in case.reports["outcome_reports"] if x["delivery_id"] == did
                          and x["stage"] == "outcome" and x["event"] == req.success_event
                          and ("signed seven-day reconciliation" not in req.question.lower()
                               or (x["measurement_definition"] or "").lower().startswith("signed seven-day reconciliation"))])
        review = latest([x for x in case.reports["secondary_reports"] if x["delivery_id"] == did
                         and x["metric"] == req.secondary_metric])
        limit = latest([x for x in case.limits if key == (x["scope_id"], x["ad_id"])])
        require((row["outcome"], row["audit"], row["limit"]) == (outcome, review, limit), "authority")
        require({did, key[0]} <= ids and all(x["report_id"] in ids for x in (outcome, review) if x)
                and (not limit or limit["limit_id"] in ids), "citation")
        count = outcome["count"] if outcome else None
        n = review["numerator"] if review else None
        den = review["denominator"] if review else None
        records[did] = dict(outcomes=count, numerator=n, denominator=den)
        spend = numeric(d["spend_usd"])
        sec = metric.secondary
        require(metric.spend_usd == spend and metric.qualifying_outcomes == count and
                (sec.numerator, sec.denominator) == (n, den), "wrong cohort")
        approved = None
        if n is not None and den:
            rate = Fraction(n*100, den)
            approved = rate <= req.secondary_limit_pct if req.secondary_operator == "<=" else rate >= req.secondary_limit_pct
            require(sec.value == round(float(rate), 2) and sec.meets_limit == approved, "secondary rate")
        else:
            require(sec.value is None, "invented rate")
            unresolved = re.search(r"records (\d+) misroutes among the (\d+) adjudicated", req.question)
            if unresolved and den and "at most one" in req.question:
                known, reviewed = map(int, unresolved.groups())
                approved = 100*(known + den-reviewed) <= den*req.secondary_limit_pct
                best = 100*known <= den*req.secondary_limit_pct
                expected_flag = approved if approved == best else None
                require(sec.meets_limit is expected_flag, "fixed cohort bound")
                records[did]["bounded_pass"] = expected_flag
        if "zero live-mode" in req.question.lower():
            extra = latest([x for x in case.reports["secondary_reports"] if x["delivery_id"] == did
                            and x["metric"] == "live_mode_misrouting_rate"])
            require(row.get("extra_audit") == extra and (not extra or extra["report_id"] in ids),
                    "missing live-mode review")
            approved = approved and extra and extra["denominator"] and extra["numerator"] == 0
        if count is None or not spend:
            require(metric.primary.value is None, "invented result")
            continue
        unit = req.outcome_value_usd
        benefit = count
        if req.objective == "net_value":
            if unit is None and row["unit_value"] is not None:
                unit = numeric(row["unit_value"])
            if unit is None:
                continue
            benefit = unit * count - spend
        primary = benefit
        if req.objective == "cost_per_outcome":
            primary = spend/count if count else None
        require(metric.primary.value == (float(round(primary, 2)) if primary is not None else None), "primary metric")
        if not scope["eligible"] or not approved or count < (int(minimum[1]) if minimum else 1) or benefit <= 0:
            continue
        if not tools["clearance"].get(did, {}).get("allowed", True):
            continue
        cap = req.budget_usd
        if limit and limit["max_spend_usd"] is not None:
            cap = min(cap, numeric(limit["max_spend_usd"]))
        if limit and limit["remaining_capacity"] is not None:
            cap = min(cap, (spend*limit["remaining_capacity"]/count).quantize(Decimal(".01"), rounding="ROUND_DOWN"))
        if scope["max_spend_usd"] is not None:
            cap = min(cap, numeric(scope["max_spend_usd"]))
        price = numeric(limit["max_spend_usd"]) if limit and "indivisible" in limit["reason"] else req.budget_usd
        units = int(Fraction(price)*count/Fraction(spend))
        blocks[key] = price, units * unit - price if unit is not None else units
        options[key] = cap, Fraction(benefit)/Fraction(spend)
    check_experiments(case, plan, tools, records)
    for trial in tools["trials"]:
        for arm in trial["results"]:
            d = case.deliveries[arm["deliveries"][0]]
            key = d["scope_id"], d["ad_id"]
            if len(arm["deliveries"]) == 1 and arm["numerator"] is None:
                require(arm["meets_limit"] is records[arm["deliveries"][0]].get("bounded_pass"),
                        "unverified pending-arm approval")
            if not arm["assigned"] or not arm["meets_limit"] or not arm["outcomes"]:
                options.pop(key, None)
            elif len(arm["deliveries"]) > 1 and key in options:
                options[key] = options[key][0], Fraction(arm["outcomes"])/Fraction(numeric(arm["spend"]))
    return check_optimum(case, funded, options, blocks)

