from datetime import date
from decimal import Decimal
from typing import Literal, Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

Money = Annotated[Decimal, Field(ge=0, decimal_places=2)]
Status = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
Objective = Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Request(Record):
    case_id: str = Field(pattern=r"^case_\d+$")
    campaign_id: str = Field(pattern=r"^campaign_\d+$")
    question: str = Field(min_length=1, max_length=6000)
    as_of: date
    decision_deadline: date
    budget_usd: Money
    objective: Objective
    success_event: str
    outcome_value_usd: Money | None
    incentive_cost_usd: Money | None
    secondary_metric: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: Decimal = Field(ge=0, le=100)

    @field_validator("outcome_value_usd", "incentive_cost_usd", mode="before")
    @classmethod
    def blank(cls, value):
        return None if value == "" else value


class Scope(Record):
    scope_id: str


class Placement(Record):
    ad_variant_id: str
    scope: Scope


class Allocation(Placement):
    allocation_usd: Money = Field(gt=0)


class Metric(Record):
    name: str
    value: float | None
    unit: Literal["count", "USD", "percent"]
    status: Status


class Secondary(Metric):
    operator: Literal["<=", ">="]
    limit: float
    meets_limit: bool | None
    numerator: int | None
    denominator: int | None


class Decision(Placement):
    spend_usd: Money
    qualifying_outcomes: int | None
    primary: Metric
    secondary: Secondary


class Citation(Record):
    source_id: str
    detail: str = Field(min_length=1)


class Creative(Record):
    ad_variant_id: str | None
    element: str
    proposed_change: str
    reference: str


class Comparison(Record):
    status: Literal["analyzed", "proposed"]
    comparison_id: str | None
    arms: list[str] = Field(min_length=2)
    varied: list[str] = Field(min_length=1)
    held_fixed: list[str] = Field(min_length=1)
    finding: str | None = None
    decision_rule: str | None = None
    estimated_cost_usd: Money | None = None
    available_for_test_usd: Money | None = None
    fits_budget: bool | None = None
    fits_deadline: bool | None = None
    fits_capacity: bool | None = None
    required_per_arm: int | None = None
    available_per_arm: int | None = None
    daily_per_arm: int | None = None
    media_per_arm_usd: Money | None = None
    setup_usd: Money | None = None
    result_on: str | None = None
    start: str | None = None
    slot: str | None = None
    deadline: str | None = None
    delivery_days: int | None = None
    review_days: int | None = None
    feasible: bool | None = None
    options: list[dict] | None = None

    @model_serializer(mode="wrap")
    def applicable(self, handler):
        return {key: value for key, value in handler(self).items()
                if value is not None or key == "comparison_id"}


class Plan(Record):
    case_id: str
    allocations_json: list[Allocation]
    unallocated_budget_usd: Money
    decision_metrics_json: list[Decision]
    creative_recommendations_json: list[Creative]
    comparisons_json: list[Comparison]
    evidence_refs_json: list[Citation]
    rationale: str = Field(min_length=1, max_length=1800)
