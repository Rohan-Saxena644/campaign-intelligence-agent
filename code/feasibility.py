"""Resolve a separate, hypothetical test without reserving rollout dollars."""
import math
import re
from datetime import date, datetime, timedelta
from decimal import Decimal


def quoted(text, pattern):
    match = re.search(pattern, text, re.I)
    return Decimal(match[1]) if match else None


def day_in(text, year):
    iso = re.search(r"\d{4}-\d\d-\d\d", text)
    if iso:
        return date.fromisoformat(iso[0])
    match = re.search(r"\b[A-Z][a-z]+ \d{1,2}\b", text)
    if match:
        return datetime.strptime(f"{match[0]} {year}", "%B %d %Y").date()


def offer(req, candidates, balance):
    notes = {c.limit["limit_id"]: c.limit for c in candidates if c.limit and c.scope["eligible"]
             and "day zero" in c.limit["reason"].lower()}
    if len(notes) > 1:
        raise ValueError("conflicting slot terms")
    note = next(iter(notes.values()), None)
    text = note["reason"] if note else req.question
    price = quoted(text, r"\$(\d+(?:\.\d+)?)(?: of media)?(?: for each | per |-per-)arm")
    fee = quoted(text, r"\$(\d+(?:\.\d+)?) (?:setup fee|once)") or Decimal(0)
    if not note and price is None:
        return None
    start = day_in(text, req.as_of.year) if note else None
    deadline = day_in(req.question, req.as_of.year) if start else None
    slots = []
    if note:
        delay = re.search(r"allow (\d+|two|one|three)(?: more)? days? after delivery", text, re.I)
        if not delay or not start or not deadline:
            raise ValueError("missing timing")
        days = int({"two": "2", "one": "1", "three": "3"}.get(delay[1], delay[1]))
        for name, cost, needed, details in re.findall(
                r"(\w+) costs \$(\d+) total, needs (\d+) ([^.]+)", text):
            available = quoted(details, r"(\d+) (?:available|approved unique)")
            daily = quoted(details, r"(\d+) per arm per day")
            slots.append((name, Decimal(cost), int(needed), int(available), int(daily)))
        if not slots:
            needed = quoted(text, r"(?:book|takes) (\d+)")
            available = quoted(text, r"(\d+) available per arm")
            daily = quoted(text, r"(?:assign )?(\d+) (?:assigned )?per arm (?:per |each )day")
            slots.append(("signed", price*2 + fee, int(needed), int(available), int(daily)))
    else:
        slots.append(("proposed", price*2 + fee, None, None, None))
    options = []
    for name, cost, need, available, daily in slots:
        item = dict(slot=name, estimated_cost_usd=cost, available_for_test_usd=balance,
                    fits_budget=cost <= balance, surplus_usd=balance-cost, setup_usd=fee,
                    media_per_arm_usd=(cost-fee)/2, source_id=note["limit_id"] if note else req.case_id)
        if note:
            duration = math.ceil(need/daily)
            result = start + timedelta(days=duration+days)
            item.update(required_per_arm=need, available_per_arm=available, daily_per_arm=daily,
                        fits_capacity=need <= available, delivery_days=duration, review_days=days,
                        start=start.isoformat(), result_on=result.isoformat(), deadline=deadline.isoformat(),
                        fits_deadline=result <= deadline, ad_id=note["ad_id"], scope_id=note["scope_id"])
        item["feasible"] = all(item.get(k, True) for k in ("fits_budget", "fits_capacity", "fits_deadline"))
        options.append(item)
    best = max(options, key=lambda x: (x["feasible"], x.get("required_per_arm", 0) if x["feasible"]
                                      else -x["estimated_cost_usd"]))
    return {**best, "options": options}


def timing(cost):
    if not cost:
        return ""
    parts = []
    for item in cost["options"]:
        if "deadline" not in item:
            continue
        limit = item["available_per_arm"]
        minimum = item["required_per_arm"]
        extra = max(0, minimum-limit)
        parts.append(f"{item['slot']} costs USD {item['estimated_cost_usd']}, needs {minimum} per arm "
                     f"with {limit} available at {item['daily_per_arm']}/day. Start {item['start']} plus "
                     f"{item['delivery_days']} delivery and {item['review_days']} review days gives "
                     f"{item['result_on']} against {item['deadline']}."
                     + (f" Need {extra} more eligible people per arm." if extra else "")
                     + (" Extend the readout to settlement." if not item["fits_deadline"] else ""))
    return " ".join(parts)

