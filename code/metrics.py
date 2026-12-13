import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from fractions import Fraction

from schemas import Decision, Metric, Secondary
from evidence import current


def money(value):
    return Decimal(str(value))


def passes(numerator, denominator, operator, limit):
    if numerator is None or not denominator:
        return None
    left, right = numerator * 100, denominator * limit
    return left <= right if operator == "<=" else left >= right


def bounds(known, reviewed, total, operator, limit):
    if not 0 <= known <= reviewed <= total or not total:
        raise ValueError("invalid fixed cohort")
    high = known + total - reviewed
    low_ok = passes(known, total, operator, limit)
    high_ok = passes(high, total, operator, limit)
    return {"lower_pct": 100 * known / total, "upper_pct": 100 * high / total,
            "meets_limit": low_ok if low_ok == high_ok else None}


def status(report, field):
    if report is None:
        return "unavailable"
    if report[field] is None:
        return "pending" if report["settles_on"] else "unavailable"
    if "partial window" in (report.get("measurement_definition") or "").lower():
        return "partial_window"
    return "confirmed"


def contribution(req, ad, limit):
    if req.outcome_value_usd is not None:
        return req.outcome_value_usd
    for day, terms in re.findall(r"published and effective on ([\d-]+) are ([^.]+)", req.question):
        if day <= req.as_of.isoformat():
            for value, variant in re.findall(r"\$([\d.]+) (?:per qualifying unit )?for (ad_\d+)", terms):
                if variant == ad:
                    return money(value)
    if limit:
        match = re.search(r"Contribution is \$([\d.]+) per qualifying order", limit["reason"])
        if match and "before the per-order incentive" in limit["reason"]:
            return money(match[1]) - (req.incentive_cost_usd or 0)
    return None


@dataclass
class Candidate:
    delivery: dict
    scope: dict
    outcome: dict | None
    audit: dict | None
    limit: dict | None
    metric: Decision
    cap: Decimal
    score: Fraction
    reasons: list[str]
    unit_value: Decimal | None
    uncertainty: dict | None
    extra_audit: dict | None = None

    @property
    def key(self):
        return self.scope["scope_id"], self.delivery["ad_id"]

    @property
    def did(self):
        return self.delivery["delivery_id"]


def calculate(case, delivery, minimum=1):
    req = case.request
    scope = case.scopes[delivery["scope_id"]]
    ad = delivery["ad_id"]
    outcome, audit, limit = case.snapshot(delivery)
    spend = money(delivery["spend_usd"])
    count = outcome["count"] if outcome else None
    primary_status = status(outcome, "count")
    value = None
    unit_value = None
    if count is not None:
        if req.objective == "cost_per_outcome":
            value = spend / count if count else None
        elif req.objective == "max_confirmed_outcomes":
            value = count
        else:
            unit_value = contribution(req, ad, limit)
            if unit_value is not None:
                value = count * unit_value - spend
        if value is None:
            primary_status = "unavailable"

    n = audit["numerator"] if audit else None
    d = audit["denominator"] if audit else None
    state = status(audit, "numerator") if d else "unavailable"
    ok = passes(n, d, req.secondary_operator, req.secondary_limit_pct)
    rate = None if ok is None else round(100 * n / d, 2)
    uncertainty = None
    if state == "pending" and "denominator stays" in req.question and "at most one" in req.question:
        match = re.search(r"denominator stays (\d+).*?records (\d+) misroutes among the (\d+)", req.question)
        if match and int(match[1]) == d:
            uncertainty = bounds(int(match[2]), int(match[3]), d, req.secondary_operator, req.secondary_limit_pct)
            ok = uncertainty["meets_limit"]

    metric = Decision(
        ad_variant_id=ad, scope={"scope_id": scope["scope_id"]}, spend_usd=spend,
        qualifying_outcomes=count,
        primary=Metric(name=req.objective, value=round(value, 2) if value is not None else None,
                       unit="count" if req.objective == "max_confirmed_outcomes" else "USD",
                       status=primary_status),
        secondary=Secondary(name=req.secondary_metric, unit="percent", value=rate, status=state,
                            numerator=n, denominator=d, operator=req.secondary_operator,
                            limit=req.secondary_limit_pct, meets_limit=ok))
    caps = [req.budget_usd]
    if scope["max_spend_usd"] is not None:
        caps.append(money(scope["max_spend_usd"]))
    if limit:
        if limit["max_spend_usd"] is not None:
            caps.append(money(limit["max_spend_usd"]))
        capacity = limit["remaining_capacity"]
        if capacity is not None:
            room = spend * capacity / count if count else Decimal(0)
            caps.append(room.quantize(Decimal(".01"), rounding=ROUND_DOWN))
    cap = min(caps)
    reasons = []
    if not scope["eligible"]:
        reasons.append("ineligible scope")
    if not cap:
        reasons.append("no capacity")
    if not spend or primary_status != "confirmed" or not count or count < minimum:
        reasons.append("insufficient confirmed outcomes or economics")
    if ok is not True:
        reasons.append("secondary failed" if ok is False else "secondary unresolved")
    extra = None
    if "zero live-mode" in req.question.lower():
        extra = current([x for x in case.reports["secondary_reports"]
                         if x["delivery_id"] == delivery["delivery_id"] and
                         x["metric"] == "live_mode_misrouting_rate"], req.as_of.isoformat())
        if not extra or not extra["denominator"] or extra["numerator"] != 0:
            reasons.append("separate zero live-mode misroute audit not cleared")
    if req.objective == "net_value" and value is not None and value <= 0:
        reasons.append("nonpositive contribution")
    score = Fraction(0)
    if spend and value is not None:
        benefit = value if req.objective == "net_value" else count
        score = Fraction(benefit) / Fraction(spend)
    return Candidate(delivery, scope, outcome, audit, limit, metric, cap, score, reasons,
                     unit_value, uncertainty, extra)
