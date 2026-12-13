"""Use exact subset search for fixed options and marginal returns for divisible spend."""
import re
from collections import defaultdict
from decimal import Decimal
from itertools import combinations

from metrics import money, passes
from schemas import Allocation


def allocate(c, amount):
    return Allocation(ad_variant_id=c.key[1], scope=c.metric.scope, allocation_usd=amount)


def group_cap(req):
    members = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", req.question)
    if not members:
        return set(), req.budget_usd
    terms = [(day, money(value)) for day, value in re.findall(
        r"shared cap published and effective on ([\d-]+) (?:is|was) \$([\d]+(?:\.\d+)?)", req.question)
             if day <= req.as_of.isoformat()]
    if not terms:
        raise ValueError("missing shared cap")
    return set(members.groups()), max(terms)[1]


def portfolio(req, candidates):
    # Each row of the signed offer is an indivisible set of placements.
    by_market = {(c.scope["region"], c.key[1]): c for c in candidates if c.scope["eligible"]}
    singles = re.findall(r"spend \$(\d+) on (ad_\d+) in (.*?) for (\d+) qualifying orders "
                         r"from (\d+) installs with (\d+) expected uninstalls?\b", req.question)
    bundle = re.findall(r"\$(\d+) on ([\w ]+?) (ad_\d+) for (\d+)", req.question)
    cohorts = re.findall(r"(\d+) (?:uninstalls? )?from (\d+) ([\w ]+?) installs", req.question)
    if len(singles) != 2 or len(bundle) != 2 or len(cohorts) != 2:
        raise ValueError("unresolved signed portfolio")
    options = [[(by_market[region, ad], money(price), int(count), int(n), int(d))]
               for price, ad, region, count, d, n in singles]
    audits = {region: (int(n), int(d)) for n, d, region in cohorts}
    options.append([(by_market[region, ad], money(price), int(count), *audits[region])
                    for price, region, ad, count in bundle])
    local = re.search(r"(\d+)% uninstall cap in every funded market", req.question)
    best = (0, 0)
    chosen, details = [], {}
    for size in range(1, len(options) + 1):
        for subset in combinations(options, size):
            legs = [leg for option in subset for leg in option]
            if len({c.key for c, *_ in legs}) != len(legs):
                continue
            if any(price > c.cap for c, price, *_ in legs):
                continue
            if local and any(not passes(n, d, "<=", int(local[1])) for *_, n, d in legs):
                continue
            cost, count, n, d = (sum(column) for column in list(zip(*legs))[1:])
            if cost > req.budget_usd or not passes(n, d, req.secondary_operator, req.secondary_limit_pct):
                continue
            if (count, -cost) > best:
                best = count, -cost
                chosen = [allocate(c, price) for c, price, *_ in legs]
                details = dict(projected_outcomes=count, numerator=n, denominator=d,
                               legs=[(c.did, q, bad, total) for c, _, q, bad, total in legs])
    return chosen, details


def optimize(req, candidates):
    if "fixed booking options" in req.question:
        return portfolio(req, candidates)
    viable = sorted((c for c in candidates if not c.reasons), key=lambda c: (-c.score, c.key, c.did))
    members, shared = group_cap(req)
    if any(phrase in req.question.lower() for phrase in
           ("no partial blocks", "full-budget alternatives", "one more $")):
        choices = []
        for c in viable:
            price = req.budget_usd
            if c.limit and "indivisible" in c.limit["reason"]:
                price = money(c.limit["max_spend_usd"])
            if price > c.cap or (c.key[1] in members and price > shared):
                continue
            count = int(price * c.metric.qualifying_outcomes // c.metric.spend_usd)
            score = count * c.unit_value - price if c.unit_value is not None else count
            if score > 0:
                choices.append((score, -price, count, c))
        if not choices:
            return [], {}
        score, negative_price, count, c = max(choices, key=lambda x: x[:2])
        return [allocate(c, -negative_price)], {"projected_outcomes": count, "objective_value": score}

    spent = defaultdict(Decimal)
    balance = req.budget_usd
    result = []
    used = set()
    for c in viable:
        if c.key in used:
            continue
        scope, ad = c.key
        cap = c.scope["max_spend_usd"]
        room = money(cap) - spent[scope] if cap is not None else balance
        amount = min(c.cap, room, balance, shared if ad in members else balance)
        if amount > 0:
            result.append(allocate(c, amount))
            used.add(c.key)
            spent[scope] += amount
            balance -= amount
            if ad in members:
                shared -= amount
    return result, {}
