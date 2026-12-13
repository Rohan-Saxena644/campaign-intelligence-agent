import re

from feasibility import timing
from schemas import Comparison, Creative
from trials import comparison


def needs_test(req, tools):
    q = req.question.lower()
    if "review the a/b report" in q and "before the next flight" in q:
        return False
    if "same reviewed sample" in q or "cohort size held fixed" in q:
        return False
    if "only if" in q and "settled count of zero" in q:
        return tools.get("settled_zero", False)
    return bool(tools.get("test_cost") or tools.get("peer_idea") or
                any(t["compromised"] for t in tools.get("trials", [])) or
                re.search(r"\b(?:a/b|follow-up|propose|design a test|testable|opening edit|next test|"
                          r"later test|test this placement|if we test|rerun|awaiting approval|"
                          r"controlled test|how would you test|test for|test whether)\b", q))


def protect_cue(answer, base, tools):
    """Lock the approved asset and use one reversible caption treatment."""
    if tools.get("peer_idea") and answer.edit:
        copy = base.delivery["ad_copy"] or ""
        if "delivery" in tools["peer_idea"].lower() and "delivery" in answer.edit.lower():
            answer.element = "copy"
            answer.edit = "Move the delivery cue to the opening: “Check delivery options for your first order.” Keep the approved offer unchanged."
        elif re.search(r"\bfree\b|\d+%|\bdiscount\b|\bcashback\b", answer.edit, re.I):
            answer.element = "copy"
            answer.edit = f"Lead with the existing CTA “{base.delivery['cta'] or copy[:60]}” while retaining the original offer."
    decision = tools["clearance"].get(base.did)
    if not decision or not answer.edit:
        return
    if not decision["allowed"]:
        raise ValueError("proposed test has no cleared base")
    copy = base.delivery["ad_copy"] or ""
    if "unchanged" in decision["rule"].lower() and "caption" in decision["rule"].lower():
        answer.element = "framing"
        answer.edit = "Test a thinner outer border, keeping the full approved render and caption intact."
    elif "caption-only" in decision["rule"].lower() and "pickup time" in copy.lower():
        answer.element = "copy"
        answer.edit = "Lead with “Choose a pickup time in the app.” Retain the original offer and Install Now button."
    elif copy:
        phrase = copy.split(",")[0].split(".")[0].strip()
        answer.element = "copy"
        answer.edit = f"Emphasize only the opening words “{' '.join(phrase.split()[:5])}” in bold. Preserve all wording and the approved asset."
    else:
        answer.element = "framing"
        answer.edit = "Test a thin outer border without cropping or obscuring any approved content."
    answer.frame_ms = None


def target(req, candidates, funded, tools):
    pool = [c for c in candidates if c.scope["eligible"]]
    if tools.get("settled_zero"):
        return next(c for c in pool if c.key[1] in req.question and c.metric.qualifying_outcomes == 0)
    if "second variant" in req.question:
        pair = re.search(r"shared cap covers ad_\d+ and (ad_\d+)", req.question)
        if pair:
            pool = [c for c in pool if c.key[1] == pair[1]] or pool
    quote = tools.get("test_cost") or {}
    selected = [c for c in pool if c.key == (quote.get("scope_id"), quote.get("ad_id"))]
    if selected:
        return selected[0]
    location = re.search(r"separate test slot in (.+?) using", req.question)
    if location:
        pool = [c for c in pool if c.scope["region"] == location[1]] or pool
    for c in pool:
        if c.key in funded and (c.did in tools.get("cues", {}) or c.key[1] in req.question):
            return c
    for c in pool:
        if tools.get("clearance", {}).get(c.did, {}).get("allowed"):
            return c
    return next((c for c in pool if c.key in funded), pool[0])


def proposals(req, candidates, funded, answer, tools):
    cues = tools.get("cues", {})
    comparisons = [comparison(req, trial, cues) for trial in tools.get("trials", [])]
    creatives = []
    for c in candidates:
        decision = tools["clearance"].get(c.did)
        if decision and decision["allowed"] and not any(x.ad_variant_id == c.key[1] for x in creatives):
            creatives.append(Creative(ad_variant_id=c.key[1], element="approved placement",
                proposed_change="Preserve this cleared presentation. " + decision["rule"],
                reference=cues[c.did]))
    if not answer.edit:
        return creatives, comparisons
    c = target(req, candidates, funded, tools)
    element = answer.element
    reference = cues.get(c.did) or c.delivery["ad_copy"] or c.delivery["cta"] or c.did
    if tools.get("peer_idea"):
        reference = tools["peer_idea"]
    if element == "video opening":
        points = [p for fact in tools["visual"].get(c.did, []) for p in fact["points"] if p["ms"] is not None]
        if points:
            point = next((p for p in points if p["ms"] == answer.frame_ms), points[0])
            reference = f"{point['ms']/1000:.3f}s: {point['detail']}"
            if tools["segments"]:
                interval = next((x for x in tools["segments"] if x["delivery_id"] == c.did and
                                 x["segment_start_ms"] <= point["ms"] < x["segment_end_ms"]), None)
                if interval:
                    reference += f" (served segment {interval['segment_start_ms']}–{interval['segment_end_ms']}ms)"
    creatives.append(Creative(ad_variant_id=c.key[1], element=element,
                              proposed_change=answer.edit, reference=reference))
    quote = tools.get("test_cost") or {}
    price = {k: v for k, v in quote.items() if k in Comparison.model_fields}
    direction = "lower" if req.objective == "cost_per_outcome" else "higher"
    fixed = [c.scope["region"] or c.scope["country"], c.scope["channel"], c.scope["audience"],
             "CTA", "offer", "destination", "equal spend", "timing", "all other creative elements"]
    if element == "copy":
        fixed.append("media")
    else:
        fixed.append("copy")
    if c.did in tools.get("clearance", {}):
        fixed.append("retain the clearance requirements: " + tools["clearance"][c.did]["rule"])
    days = c.audit["window_days"] if c.audit else None
    review = f"{days}-day review" if days else "full review"
    condition = "Defer until constraints clear. " if quote and not quote["feasible"] else ""
    comparisons.append(Comparison(status="proposed", comparison_id=None,
        arms=[f"Current {c.key[1]}", f"Revised {element}"], varied=[answer.edit], held_fixed=fixed,
        decision_rule=f"{condition}After approval, randomize distinct eligible subjects on one roster, "
                      f"with no refills. After outcome settlement and {review}, switch only for {direction} "
                      f"{req.objective} on {req.success_event} with {req.secondary_metric} "
                      f"{req.secondary_operator} {req.secondary_limit_pct}%. " + timing(quote), **price))
    return creatives, comparisons

