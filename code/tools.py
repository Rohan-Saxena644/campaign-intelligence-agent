import re
from typing import Literal

from pydantic import Field

from media import inspect
from metrics import passes
from schemas import Record

Tool = Literal["deadlines", "unit_returns", "stress_rate", "limits", "copy", "test_cost",
               "funnel", "trial", "visual"]


class Investigation(Record):
    tools: list[Tool] = Field(min_length=1, max_length=8)
    focus: str = Field(min_length=5, max_length=320)
    minimum_outcomes: int = Field(ge=0, le=10000)
    per_arm: int = Field(ge=0)
    setup: int = Field(ge=0)


def investigate(runtime, case, candidates, funded, intent, balance):
    req = case.request
    results = {}
    for tool in dict.fromkeys(intent.tools):
        if tool == "trial":
            results[tool] = case.reports["ab_tests"]
        elif tool == "funnel":
            results[tool] = [x for x in case.reports["outcome_reports"] if x["stage"] == "funnel"]
        elif tool == "limits":
            results[tool] = case.limits
        elif tool == "copy":
            results[tool] = {c.did: [c.delivery["ad_copy"], c.delivery["cta"]] for c in candidates
                             if c.key in funded or not funded}
        elif tool == "deadlines":
            results[tool] = {c.did: [c.audit["settles_on"], c.audit["settles_on"] <= req.decision_deadline.isoformat()]
                             for c in candidates if c.audit and c.audit["settles_on"] and c.scope["eligible"]}
        elif tool == "unit_returns":
            results[tool] = {c.did: round(float(c.score), 2) for c in candidates if c.key in funded}
        elif tool == "stress_rate":
            stressed = {}
            for c in candidates:
                if c.key not in funded or not c.audit or c.audit["numerator"] is None:
                    continue
                n = c.audit["numerator"] + (1 if req.secondary_operator == "<=" else -1)
                d = c.audit["denominator"]
                if d and 0 <= n <= d:
                    stressed[c.did] = [n, d, round(100 * n / d, 2),
                                       passes(n, d, req.secondary_operator, req.secondary_limit_pct)]
            results[tool] = stressed
    return results


def validate_intent(intent, req):
    if len(intent.tools) != len(set(intent.tools)):
        raise ValueError("duplicate tools")
    text = req.question.lower()
    if not intent.focus.strip() or intent.focus == "short client decision and evidence needed":
        raise ValueError("supply a specific investigation goal")
    if "per dollar of observed" in text and "unit_returns" not in intent.tools:
        raise ValueError("unit_returns required to calculate marginal return")
    if "pending" in text and "deadline" in text and "deadlines" not in intent.tools:
        raise ValueError("check deadlines for pending evidence")
    if "cohort size held fixed" in text and "stress_rate" not in intent.tools:
        raise ValueError("use stress_rate for the counterfactual")
    price = re.search(r"\$(\d+)(?: of media for each arm|-per-arm)", text)
    if price and (intent.per_arm != int(price[1]) or "copy" not in intent.tools):
        raise ValueError("verify quoted arm price and retrieve copy for the edit")
    # The requested entity and units must match. Numbers of arms or creative versions
    # have no bearing on the minimum number of confirmed outcomes.
    minimum = re.search(r"(?:at least|minimum of) (\d+) confirmed outcomes", text)
    intent.minimum_outcomes = int(minimum[1]) if minimum else 0
    intent.per_arm = int(price[1]) if price else 0
    intent.setup = 0
    return intent
