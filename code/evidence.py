"""Case-local tools. SQL names come exclusively from the release manifest."""
import csv
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from schemas import Request

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
REPORTS = ("outcome_reports", "secondary_reports", "ab_tests", "video_segment_metrics")
TABLES = ("case_scopes", "ads", "delivery_report", "ad_limits", *REPORTS)


def requests(sample=False):
    path = DATA / ("sample_marketing_requests.csv" if sample else "marketing_requests.csv")
    with path.open(encoding="utf8", newline="") as f:
        rows = [Request.model_validate(row) for row in csv.DictReader(f)]
    if len({row.case_id for row in rows}) != len(rows):
        raise ValueError("duplicate requests")
    return rows


def current(rows, cutoff, *, signed_only=False):
    """Choose one snapshot of one event, audit, or placement."""
    def priority(row):
        note = (row.get("measurement_definition") or row.get("reason") or "").lower()
        if note.startswith(("operational dashboard", "dashboard placeholder", "planning deck",
                            "next-cycle", "next booking proposal")):
            return 0
        if note.startswith(("signed ", "final ", "updated operations approval")):
            return 3
        if "provisional" in note:
            return 1
        return 2

    def rank(row):
        return priority(row), row.get("effective_on", row["reported_on"]), row["reported_on"]

    applicable = [row for row in rows if row["reported_on"] <= cutoff
                  and row.get("effective_on", "") <= cutoff and priority(row)
                  and (not signed_only or (row.get("measurement_definition") or "").lower().startswith("signed "))]
    if not applicable:
        return None
    best = max(applicable, key=rank)
    if sum(rank(row) == rank(best) for row in applicable) != 1:
        raise ValueError("conflicting evidence at same authority and date")
    return best


@dataclass
class Case:
    request: Request
    brief: str
    scopes: dict
    deliveries: dict
    limits: list
    reports: dict
    reference: dict | None = None

    def snapshot(self, delivery):
        req = self.request
        cutoff = req.as_of.isoformat()
        did = delivery["delivery_id"]
        outcomes = [x for x in self.reports["outcome_reports"] if x["delivery_id"] == did
                    and x["stage"] == "outcome" and x["event"] == req.success_event]
        audits = [x for x in self.reports["secondary_reports"] if x["delivery_id"] == did
                  and x["metric"] == req.secondary_metric]
        limits = [x for x in self.limits if x["scope_id"] == delivery["scope_id"]
                  and x["ad_id"] == delivery["ad_id"]]
        signed = "signed seven-day reconciliation" in req.question.lower()
        return current(outcomes, cutoff, signed_only=signed), current(audits, cutoff), current(limits, cutoff)


class Store:
    def __init__(self, directory=DATA):
        self.db = sqlite3.connect(":memory:", uri=True)
        self.db.row_factory = sqlite3.Row
        for table in TABLES:
            path = (directory / f"{table}.sqlite").resolve()
            if path.parent != directory.resolve():
                raise ValueError("invalid database path")
            self.db.execute(f"ATTACH ? AS {table}", (path.as_uri() + "?mode=ro",))
        self.db.execute("PRAGMA query_only=on")
        self.briefs = {}
        for path in (directory / "campaign_briefs").glob("*.md"):
            if path.is_symlink():
                raise ValueError("invalid brief")
            text = path.read_text(encoding="utf8")
            campaign = re.search(r"campaign_\d+", text)[0]
            if campaign in self.briefs:
                raise ValueError("duplicate campaign brief")
            self.briefs[campaign] = text

    def _rows(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, args)]

    def reference(self, req, scopes):
        match = re.search(r"\bdelivery_\d+\b", req.question)
        if not match and "peer creative" not in req.question.lower():
            return None
        rows = self._rows("""
            SELECT d.*, a.*, s.* FROM delivery_report d JOIN ads a USING(ad_id)
            JOIN case_scopes s USING(scope_id)
            WHERE a.campaign_id=? AND d.delivery_date<=?
              AND (s.case_id=? OR (s.case_id IS NULL AND a.ad_source='peer'))
              AND (d.delivery_id=? OR (? IS NULL AND a.ad_source='peer'))
            ORDER BY d.delivery_date DESC, d.delivery_id
        """, req.campaign_id, str(req.as_of), req.case_id, match and match[0], match and match[0])
        if not match:
            rows = [x for x in rows if x["brand"].lower() in req.question.lower()
                    and x["region"] in {s["region"] for s in scopes}
                    and "first" in (x["ad_copy"] or "").lower()]
        if not rows:
            raise ValueError("unresolved or foreign benchmark")
        ref = rows[0]
        reports = self._rows("""SELECT * FROM outcome_reports WHERE delivery_id=? AND reported_on<=?
                                ORDER BY reported_on DESC, report_id""", ref["delivery_id"], str(req.as_of))
        return dict(delivery=ref, reports=reports)

    def fetch(self, req):
        cutoff = req.as_of.isoformat()
        scopes = self._rows("SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", req.case_id)
        deliveries = self._rows("""
            SELECT d.*,a.* FROM delivery_report d JOIN ads a USING(ad_id)
            JOIN case_scopes s USING(scope_id)
            WHERE s.case_id=? AND a.campaign_id=? AND a.ad_source='campaign'
              AND d.delivery_date<=? ORDER BY d.delivery_id
        """, req.case_id, req.campaign_id, cutoff)
        if not scopes or not deliveries:
            raise ValueError("missing case evidence")
        limits = self._rows("""
            SELECT l.* FROM ad_limits l JOIN case_scopes s USING(scope_id)
            WHERE s.case_id=? AND l.reported_on<=? AND l.effective_on<=? ORDER BY l.limit_id
        """, req.case_id, cutoff, cutoff)
        ids = [x["delivery_id"] for x in deliveries]
        params = ",".join("?" for _ in ids)
        reports = {table: self._rows(
            f"SELECT * FROM {table} WHERE delivery_id IN ({params}) AND reported_on<=? ORDER BY 1,2,3",
            *ids, cutoff) for table in REPORTS}
        return Case(req, self.briefs[req.campaign_id], {x["scope_id"]: x for x in scopes},
                    {x["delivery_id"]: x for x in deliveries}, limits, reports, self.reference(req, scopes))
