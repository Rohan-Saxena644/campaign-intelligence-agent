import re
from datetime import date


def duration(report):
    days = re.findall(r"\d{4}-\d\d-\d\d", report.get("measurement_definition") or "")
    if len(days) == 2:
        return (date.fromisoformat(days[1])-date.fromisoformat(days[0])).days + 1


def compare(case):
    reference = case.reference
    if not reference:
        return None
    ref = reference["delivery"]
    client = next((r for r in case.reports["outcome_reports"] if r["event"] == "outbound_click"
                   and r["delivery_id"] != ref["delivery_id"] and
                   case.scopes[case.deliveries[r["delivery_id"]]["scope_id"]]["eligible"]), None)
    target = case.deliveries[client["delivery_id"]] if client else next(
        x for x in case.deliveries.values() if case.scopes[x["scope_id"]]["eligible"])
    scope = case.scopes[target["scope_id"]]
    differences = [k for k in ("country", "region", "audience", "channel", "platform",
                               "language", "os", "age_band") if scope[k] != ref[k]]
    report = next((r for r in reference["reports"] if r["stage"] == "funnel" and duration(r)), None)
    details = []
    if report and client:
        if client["event"] != report["event"]:
            differences.append("event definition")
        if duration(report) != duration(client):
            differences.append("window length")
        if "partial" in report["measurement_definition"].lower():
            differences.append("partial export")
        for row, d in ((client, target), (report, ref)):
            summary = f"{d['delivery_id']} {row['measurement_definition']}"
            if row["event"] == "outbound_click" and d["impressions"] and row["count"] is not None:
                summary += f" {row['count']}/{d['impressions']} impressions ({100*row['count']/d['impressions']:.2f}%)."
            details.append(summary)
    else:
        differences.append("missing matched reporting window")
    events = sorted({x["event"] for x in reference["reports"] if x["stage"] == "outcome"})
    if ref["ad_source"] == "peer" and target["ad_copy"] != ref["ad_copy"]:
        differences.append("creative and offer")
    if events and case.request.success_event not in events:
        differences.append("different qualifying event")
    decision = ("Reject the numerical benchmark due to " + ", ".join(differences) + "."
                if differences else "Comparable for outbound click rate in these separate flights only.")
    decision += f" Use client evidence for {case.request.success_event}."
    return dict(comparable=not differences, reference=ref["delivery_id"], client=target["delivery_id"],
                client_report=client, differences=differences, outcomes=events, detail=" ".join([decision, *details]))

