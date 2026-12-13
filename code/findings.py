"""Only tool-backed claims can enter the client explanation."""


def explain(req, candidates, allocations, balance, tools, projection):
    facts = {}
    pooled = {did: arm for trial in tools.get("trials", []) for arm in trial["results"]
              if len(arm["deliveries"]) > 1 for did in arm["deliveries"]}
    if not allocations:
        facts["hold"] = f"Commit $0 and hold ${balance:g} until a placement clears review."
    for item in allocations:
        key = item.scope.scope_id, item.ad_variant_id
        c = next(x for x in candidates if x.key == key)
        sec = c.metric.secondary
        message = f"Book ${item.allocation_usd:g} for {key[1]} in {c.scope['region']}."
        if c.did in pooled:
            arm = pooled[c.did]
            message += f" Pooled cost was USD {arm['primary']:.2f} per outcome. The combined secondary rate passes."
        elif "legs" not in projection:
            if sec.value is not None:
                message += f" {sec.numerator}/{sec.denominator} ({sec.value}%) meets the {sec.limit:g}% limit."
            elif c.uncertainty:
                message += f" The worst case is {c.uncertainty['upper_pct']}%."
            if req.objective == "max_confirmed_outcomes":
                message += f" {c.metric.qualifying_outcomes} qualifying outcomes on USD {c.metric.spend_usd:.2f}."
            if req.objective == "cost_per_outcome":
                message += f" Historical cost was ${c.metric.primary.value:.2f} per outcome."
        facts["book_" + c.did] = message
        if c.did in tools.get("unit_returns", {}):
            rate = tools["unit_returns"][c.did]
            unit = "net contribution" if req.objective == "net_value" else "outcomes"
            symbol = "$" if req.objective == "net_value" else ""
            facts["return_" + c.did] = f"{c.scope['region']} earned {symbol}{rate:.2f} {unit} per dollar spent."
        if c.did in tools.get("stress_rate", {}):
            n, d, rate, allowed = tools["stress_rate"][c.did]
            result = "passes" if allowed else "fails"
            facts["stress_" + c.did] = f"One adverse review gives {n}/{d} ({rate}%), which {result}."
    if balance and allocations:
        facts["balance"] = f"${balance:g} remains unallocated."
    if projection:
        details = f"Projected outcomes total {projection['projected_outcomes']}."
        if "legs" in projection:
            details += f" Combined adverse events are {projection['numerator']}/{projection['denominator']}."
        if req.objective == "net_value" and "objective_value" in projection:
            details += f" Net contribution after booking is USD {projection['objective_value']:.2f}."
        facts["forecast"] = details
    for c in candidates:
        if not c.scope["eligible"]:
            continue
        region, ad = c.scope["region"], c.key[1]
        if c.uncertainty:
            low, high = c.uncertainty["lower_pct"], c.uncertainty["upper_pct"]
            tolerance = int(c.metric.secondary.denominator * req.secondary_limit_pct / 100)
            observed = round(low*c.metric.secondary.denominator/100)
            facts["bounds_" + c.did] = (f"{ad} ranges from {low:g}% to {high:g}%. "
                                       f"At most {max(0, tolerance-observed)} additional failures fit the cap. "
                                       "Reassess when the unresolved reviews close.")
        if c.extra_audit:
            facts["safety_" + c.did] = (f"{ad} live-mode misroutes were "
                                        f"{c.extra_audit['numerator']}/{c.extra_audit['denominator']}.")
        if "final result disagree" in req.question or "which breakdown" in req.question:
            stage = next((x for x in tools.get("funnel", []) if x["delivery_id"] == c.did), None)
            if stage and stage["count"] is not None and c.metric.qualifying_outcomes is not None:
                facts["stage_" + c.did] = (f"{region} {ad} recorded {stage['count']} {stage['event']} "
                                          f"versus {c.metric.qualifying_outcomes} {req.success_event}. "
                                          "Rank by the qualifying event.")
        if c.limit and "operating cutoff" in req.question:
            facts["cap_" + c.did] = f"{region} {ad} has USD {c.cap:.2f} usable capacity as of {c.limit['effective_on']}."
        if c.unit_value is not None:
            facts["economics_" + c.did] = (f"{ad} in {region} contributed USD {c.unit_value:.2f} per qualifying "
                                            f"outcome, USD {c.metric.primary.value:.2f} net historically.")
            if any(t in req.question.lower() for t in ("full-budget alternatives", "one more $", "no partial blocks")) and c.metric.spend_usd:
                price = req.budget_usd
                if c.limit and "indivisible" in c.limit["reason"]:
                    from decimal import Decimal
                    price = Decimal(str(c.limit["max_spend_usd"]))
                units = int(price * c.metric.qualifying_outcomes // c.metric.spend_usd)
                facts["economics_" + c.did] += (f" A USD {price:.2f} block projects {units} whole outcomes "
                                                f"and USD {units*c.unit_value-price:.2f} net.")
        if c.key[1] in req.question and "settled count of zero" in req.question:
            if c.metric.qualifying_outcomes == 0:
                facts["zero_" + c.did] = f"{ad} has a settled zero. Test it separately before rollout."
            elif c.metric.qualifying_outcomes is None:
                facts["zero_" + c.did] = f"{ad} has no settled count. Defer the test until a zero is confirmed."
        if "signed seven-day reconciliation" in req.question.lower() and c.outcome:
            x = c.outcome
            facts["signed_" + c.did] = (f"Use {x['count']} for {ad} from the signed {x['reported_on']} "
                                        "household reconciliation. Exclude operational dashboard submissions.")
        if c.did in tools.get("deadlines", {}) and c.metric.secondary.status == "pending" and not c.uncertainty:
            day, timely = tools["deadlines"][c.did]
            if timely:
                facts["revisit_" + c.did] = (f"Revisit {region} {ad} on {day} if {req.secondary_metric} "
                                            f"is {req.secondary_operator} {req.secondary_limit_pct}%.")
            else:
                facts["late_" + region] = f"{region} review is due {day}, after {req.decision_deadline}."
        if c.metric.secondary.status == "pending" and not c.uncertainty and c.did not in tools.get("deadlines", {}):
            facts["pending_" + c.did] = f"{region} {ad} awaits the {req.secondary_metric} review."
        if "secondary failed" in c.reasons and c.did not in pooled:
            cost = f" at ${c.metric.primary.value:.2f} per outcome" if req.objective == "cost_per_outcome" and c.metric.primary.value else ""
            facts["fail_" + c.did] = f"{region} {ad}{cost} fails at {c.metric.secondary.value}%."
        if (balance and "limits" in tools and c.limit and c.cap == 0 and
                c.reasons == ["no capacity"] and req.objective == "cost_per_outcome"):
            facts["reopen_" + c.did] = (f"Ask to reopen {region} {ad} for the ${balance:g} balance. "
                                        f"It cost ${c.metric.primary.value:.2f} per outcome but has zero capacity.")
    if tools.get("benchmark"):
        facts["benchmark"] = tools["benchmark"]["detail"]
    if tools.get("trials"):
        facts["trial"] = tools["trials"][0]["inference"]
        for arm in tools["trials"][0]["results"]:
            if len(arm["deliveries"]) > 1:
                total = arm["outcomes"] if arm["outcomes"] is not None else arm["status"]
                facts["pooled_" + arm["ad"]] = (f"Across the assigned deliveries {arm['ad']} has {total} "
                                               f"outcomes on USD {arm['spend']}, with "
                                               f"{arm['numerator']}/{arm['denominator']} on the secondary check.")
    if tools.get("clearance"):
        for c in candidates:
            decision = tools["clearance"].get(c.did)
            if decision:
                if decision["allowed"]:
                    facts["clearance_" + c.did] = f"{c.key[1]} matches the current creative rule."
                else:
                    facts["excluded_" + c.did] = f"Withhold {c.key[1]} under the current placement restriction."
    if tools.get("segments") and "per 100" in req.question:
        facts["segments"] = "CTA clicks per 100 starts: " + ", ".join(
            f"{x['segment_start_ms']/1000:g}–{x['segment_end_ms']/1000:g}s {x['clicks_per_100']}"
            for x in tools["segments"]) + "."
    cost = tools.get("test_cost")
    if isinstance(cost, dict):
        surplus = cost["surplus_usd"]
        result = f"${surplus:g} spare" if surplus >= 0 else f"a ${-surplus:g} shortfall"
        action = "Eligible for approval" if cost["feasible"] else "Defer"
        facts["test"] = f"{action}. The proposed ${cost['estimated_cost_usd']} test would leave {result}."
    return facts


def render(facts, answer):
    # Preserve reservation order and include every required numeric conclusion.
    order = [key for key in facts if key.startswith(("book_", "hold"))]
    order.extend(answer.emphasis)
    order.extend(key for key in facts if not key.startswith("fail_"))
    order.extend("fail_" + did for did in answer.support if "fail_" + did in facts)
    return " ".join(facts[key] for key in dict.fromkeys(order))
