"""Recompute invariants against the original records, including on checkpoint reads."""
from collections import defaultdict
from decimal import Decimal
import re

from allocation import group_cap
from metrics import money
from schemas import Plan


def require(value, reason):
    if not value:
        raise ValueError(reason)


def validate(case, trace):
    plan = Plan.model_validate(trace["plan"])
    r = case.request
    require(plan.case_id == r.case_id and trace["request"] == r.model_dump(mode="json"), "request mismatch")
    require(set(trace["support"]) <= case.deliveries.keys(), "invalid support")
    ids = {r.case_id, *case.scopes, *case.deliveries}
    if case.reference:
        peer = case.reference["delivery"]
        ids.update([peer["delivery_id"], peer["scope_id"], peer["ad_id"]])
        ids.update(x["report_id"] for x in case.reference["reports"])
    for d in case.deliveries.values():
        ids.add(d["ad_id"])
    for rows in [case.limits, *case.reports.values()]:
        for row in rows:
            ids.update(row[k] for k in ("limit_id", "report_id", "comparison_id", "segment_report_id") if k in row)
    refs = {ref.source_id for ref in plan.evidence_refs_json}
    require(refs <= ids and r.case_id in refs, "invalid citation")
    total = plan.unallocated_budget_usd
    spent = defaultdict(Decimal)
    members, shared = group_cap(r)
    allocations = {}
    for allocation in plan.allocations_json:
        key = allocation.scope.scope_id, allocation.ad_variant_id
        require(key not in allocations and key[0] in case.scopes, "duplicate or foreign allocation")
        allocations[key] = allocation.allocation_usd
        total += allocation.allocation_usd
        scope = case.scopes[key[0]]
        spent[key[0]] += allocation.allocation_usd
        require(scope["eligible"] and (scope["max_spend_usd"] is None or
                spent[key[0]] <= money(scope["max_spend_usd"])), "scope eligibility or cap")
        if key[1] in members:
            shared -= allocation.allocation_usd
    require(total == r.budget_usd and shared >= 0, "budget or shared cap")
    require(len(trace["evidence"]) == len(case.deliveries) == len(plan.decision_metrics_json), "coverage")
    authorized = set()
    projection = trace["projection"]
    portfolio = "fixed booking options" in r.question
    if portfolio and allocations:
        require(projection["denominator"] > 0 and 100 * projection["numerator"] <=
                r.secondary_limit_pct * projection["denominator"], "portfolio constraint")
    for e, metric, d in zip(trace["evidence"], plan.decision_metrics_json, case.deliveries.values()):
        key = d["scope_id"], d["ad_id"]
        require(e["delivery"] == d and key == (metric.scope.scope_id, metric.ad_variant_id), "wrong delivery")
        outcome, audit, limit = case.snapshot(d)
        require([e["outcome"], e["audit"], e["limit"]] == [outcome, audit, limit], "snapshot mismatch")
        needed = {d["delivery_id"], key[0]}
        if limit:
            needed.add(limit["limit_id"])
        count = outcome["count"] if outcome else None
        if outcome:
            needed.add(outcome["report_id"])
        require(metric.qualifying_outcomes == count and metric.spend_usd == money(d["spend_usd"]), "cohort")
        primary = metric.primary
        require(primary.name == r.objective, "objective")
        expected = None
        if count is None:
            require(primary.status in ("pending", "unavailable"), "unknown count")
        elif r.objective == "cost_per_outcome":
            expected = metric.spend_usd / count if count else None
        elif r.objective == "max_confirmed_outcomes":
            expected = count
        elif e["unit_value"] is not None:
            expected = count * money(e["unit_value"]) - metric.spend_usd
        require(primary.value == (float(round(expected, 2)) if expected is not None else None), "primary value")
        secondary = metric.secondary
        require((secondary.name, secondary.operator, money(secondary.limit)) ==
                (r.secondary_metric, r.secondary_operator, r.secondary_limit_pct), "secondary definition")
        approved = None
        if audit:
            needed.add(audit["report_id"])
            n, den = audit["numerator"], audit["denominator"]
            require((secondary.numerator, secondary.denominator) == (n, den), "audit counts")
            if n is not None and den:
                rate = Decimal(n) * 100 / den
                approved = rate <= r.secondary_limit_pct if r.secondary_operator == "<=" else rate >= r.secondary_limit_pct
                require(secondary.value == round(100 * n / den, 2), "audit value")
            else:
                require(secondary.value is None, "missing rate")
                if e["bounds"]:
                    approved = e["bounds"]["meets_limit"]
        require(secondary.meets_limit == approved, "audit verdict")
        require(needed <= refs, "missing provenance")
        if key in allocations:
            amount = allocations[key]
            if limit and limit["max_spend_usd"] is not None:
                require(amount <= money(limit["max_spend_usd"]), "ad cap")
                if "indivisible" in limit["reason"]:
                    require(amount == money(limit["max_spend_usd"]), "partial block")
            if amount <= money(e["cap"]) and (portfolio or (count and approved and not e["blockers"])):
                authorized.add(key)
    require(authorized == allocations.keys(), "unsupported allocation")
    for test in plan.comparisons_json:
        if test.status == "analyzed":
            arms = {x["arm_id"] for x in case.reports["ab_tests"] if x["comparison_id"] == test.comparison_id}
            require(set(test.arms) == arms and test.finding, "invalid completed comparison")
        else:
            require(test.comparison_id is None and test.decision_rule, "invalid proposal")
            if trace["tools"].get("clearance"):
                require(all(x.element not in ("video opening", "image")
                            for x in plan.creative_recommendations_json), "protected placement cue")
            if trace["tools"].get("peer_idea"):
                require(not re.search(r"\bfree\b|\d+%|\bcashback\b", " ".join(test.varied), re.I),
                        "unsupported peer incentive")
            if test.estimated_cost_usd is not None:
                require(test.available_for_test_usd == plan.unallocated_budget_usd and
                        test.fits_budget == (test.estimated_cost_usd <= plan.unallocated_budget_usd), "test balance")
    return plan
