"""Selection threshold and evidence packages.

An evidence package holds everything an artifact may say about one
opportunity, copied from the analysis outputs without interpretation:
identifiers, the problem as the reviewer cases and their checks describe it,
the handling activities, the estimates (hypotheses), assumptions and
limitations, and every citation of the opportunity with its validated quote.
Nothing is computed here that the pipeline did not already publish, except
counts of what the package holds.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from observation_agent.artifacts.config import ARTIFACT_CONFIG, SCHEMA_VERSION

ANALYSIS_FILES = ("opportunities.json", "cases.json", "manifest.json")
EFFORT_FILE = "effort_assumptions.csv"
EVIDENCE_KEYS = ("path", "message_id", "case_id", "candidate_id", "role", "raw_message_id_check", "quote_status",
                 "quote")

PROPOSAL_BASIS = (
    "the handling activities and minutes come from data/manual/effort_assumptions.csv (hypotheses); the activity of "
    "each reviewer tag comes from the prefix mapping in opportunities.json (hypothesis); the requested actions are "
    "reviewer assertions about the cited messages"
)
ARTIFACT_LIMITATIONS = [
    "the artifact is a proposed draft built only from this evidence package; it does not describe an existing "
    "procedure, names no owner and sets no deadline",
    "reviewer text is the reviewer's summary of the cited messages; only its meters, MMBtu volumes and identifiers "
    "were checked, and outcomes were never machine-verified",
    "the package covers the curated cases of one mailbox folder, not every exception in the company",
]


class PackageError(RuntimeError):
    """The analysis outputs needed for a package are missing or malformed."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_inputs(analysis_dir: Path, manual_dir: Path) -> dict:
    """The analysis outputs and the effort file, with the SHA-256 of each."""
    inputs: dict = {"hashes": {}}
    for name in ANALYSIS_FILES:
        path = analysis_dir / name
        if not path.is_file():
            raise PackageError(f"missing {path}; run the analysis pipeline first")
        raw = path.read_bytes()
        inputs["hashes"][f"data/analysis/{name}"] = sha256_bytes(raw)
        inputs[name] = json.loads(raw)
    effort_path = manual_dir / EFFORT_FILE
    if not effort_path.is_file():
        raise PackageError(f"missing {effort_path}")
    raw = effort_path.read_bytes()
    inputs["hashes"][f"data/manual/{EFFORT_FILE}"] = sha256_bytes(raw)
    with effort_path.open(encoding="utf-8", newline="") as file:
        inputs["effort_rows"] = list(csv.DictReader(file))
    doc = inputs["opportunities.json"]
    if doc.get("status") != "built":
        raise PackageError("opportunities.json was built without the raw corpus; rerun the pipeline with --corpus")
    inputs["cases"] = {c["case_id"]: c for c in inputs["cases.json"]["cases"]}
    return inputs


# --- selection -------------------------------------------------------------------


def validated_event_quotes(opportunity: dict) -> int:
    return sum(1 for e in opportunity["evidence"] if e["role"] == "event" and e["quote_status"] == "validated")


def selection_rules(opportunity: dict, rules: dict | None = None) -> list[dict]:
    rules = rules or ARTIFACT_CONFIG["selection"]
    incidents = opportunity.get("frequency", {}).get("incidents") or 0
    quotes = validated_event_quotes(opportunity)
    effort = opportunity.get("effort", {}).get("status")
    return [
        {"rule": "rank_tiers", "threshold": rules["rank_tiers"], "observed": opportunity["rank_tier"],
         "passed": opportunity["rank_tier"] in rules["rank_tiers"]},
        {"rule": "effort_status", "threshold": rules["effort_status"], "observed": effort,
         "passed": effort == rules["effort_status"]},
        {"rule": "min_incidents", "threshold": rules["min_incidents"], "observed": incidents,
         "passed": incidents >= rules["min_incidents"]},
        {"rule": "min_validated_event_quotes", "threshold": rules["min_validated_event_quotes"], "observed": quotes,
         "passed": quotes >= rules["min_validated_event_quotes"]},
    ]


def selection_report(doc: dict) -> list[dict]:
    """Every opportunity, in rank order, with the result of every rule."""
    report = []
    for opportunity in sorted(doc["opportunities"], key=lambda o: o["rank"]):
        results = selection_rules(opportunity)
        report.append({
            "opportunity_id": opportunity["opportunity_id"],
            "name": opportunity["name"],
            "rank": opportunity["rank"],
            "rank_tier": opportunity["rank_tier"],
            "selected": all(r["passed"] for r in results),
            "failed_rules": [r["rule"] for r in results if not r["passed"]],
            "rule_results": results,
        })
    return report


def artifact_kinds(opportunity: dict) -> list[str]:
    key = opportunity["source"].get("key")
    return list(ARTIFACT_CONFIG["artifacts_by_group"].get(key, ARTIFACT_CONFIG["default_artifacts"]))


# --- packages --------------------------------------------------------------------


def _effort_purposes(effort_rows: list[dict]) -> dict[str, str]:
    return {row["activity"]: row["justification"] for row in effort_rows}


def _reviewer_case(case: dict) -> dict:
    manual = case["manual"]
    return {
        "case_id": case["case_id"],
        "finding_type": case["finding_type"],
        "exception_type": manual["exception_type"],
        "documented_issue": manual["documented_issue"],
        "requested_action": manual["requested_action"],
        "reviewer_evidence_status": manual["evidence_status"],
        "outcome": case["outcome_review"]["outcome"],
        "outcome_claims_completion": case["outcome_review"]["claims_completion"],
        "outcome_machine_verified": case["outcome_review"]["machine_verified"],
        "support_status": case["support_status"],
        "support_reasons": case["support_reasons"],
        "volume_checks": [
            {
                "manual_value": v["manual_value"],
                "manual_value_mmbtu": v["manual_value_mmbtu"],
                "comparison": v["comparison"],
                "extracted": [
                    {"path": x["path"], "message_id": x["message_id"], "total_volume_mmbtu": x["total_volume_mmbtu"],
                     "total_basis": x["total_basis"]}
                    for x in v["extracted"]
                ],
            }
            for v in case["volumes"]
        ],
        "event_messages": case["event_messages"],
        "restatement_messages": case["restatement_messages"],
    }


def build_package(opportunity: dict, inputs: dict) -> dict:
    """The evidence package of one selected opportunity."""
    doc = inputs["opportunities.json"]
    cases = inputs["cases"]
    purposes = _effort_purposes(inputs["effort_rows"])
    freq = opportunity["frequency"]
    effort = opportunity["effort"]
    case_ids = opportunity["source"]["case_ids"]
    missing = [cid for cid in case_ids if cid not in cases]
    if missing:
        raise PackageError(f"cases missing from cases.json: {missing}")
    reviewer_cases = [_reviewer_case(cases[cid]) for cid in sorted(case_ids)]

    citations = []
    for index, evidence in enumerate(opportunity["evidence"]):
        item = {"citation_id": f"c{index + 1:02d}"}
        item.update({key: evidence.get(key) for key in EVIDENCE_KEYS})
        citations.append(item)

    exception_types = Counter(c["exception_type"] for c in reviewer_cases)
    support = Counter(c["support_status"] for c in reviewer_cases)
    per_incident = effort["per_incident_minutes_total"]
    incidents = freq["incidents"]

    return {
        "schema_version": SCHEMA_VERSION,
        "package_type": "evidence_package",
        "opportunity": {
            "opportunity_id": opportunity["opportunity_id"],
            "name": opportunity["name"],
            "rank": opportunity["rank"],
            "rank_tier": opportunity["rank_tier"],
            "rank_reasons": opportunity["rank_reasons"],
            "category": opportunity["category"],
            "group_key": opportunity["source"]["key"],
            "case_ids": sorted(case_ids),
            "confidence": opportunity["confidence"],
            "participants": opportunity["participants"],
        },
        "selection": {
            "rule_results": selection_rules(opportunity),
            "artifact_kinds": artifact_kinds(opportunity),
        },
        "observed_problem": {
            "finding_type": "reviewer_cases_checked_against_cited_messages",
            "summary": opportunity["description"],
            "exception_types": [{"exception_type": k, "cases": n} for k, n in sorted(exception_types.items())],
            "support_status_counts": dict(sorted(support.items())),
            "support_scope": inputs["cases.json"]["support_scope"],
            "incidents": incidents,
            "messages": freq["messages"],
            "threads": freq["threads"],
            "active_months": freq["active_months"],
            "observation_window": freq["observation_window"],
            "citations": len(citations),
            "event_citations": sum(1 for c in citations if c["role"] == "event"),
            "validated_event_quotes": validated_event_quotes(opportunity),
        },
        "reviewer_cases": reviewer_cases,
        "proposed_action": {
            "status": "proposal",
            "basis": PROPOSAL_BASIS,
            "activities": [
                {
                    "activity": a["activity"],
                    "purpose": purposes.get(a["activity"]),
                    "minutes": a["minutes"],
                    "estimate_type": a["estimate_type"],
                    "from_tags": a["from_tags"],
                    "automation_hypothesis_incidents": a["automation_hypothesis_incidents"],
                }
                for a in effort["activities"]
            ],
            "unmapped_tags": effort["unmapped_tags"],
        },
        "estimates": {
            "status": "hypothesis",
            "scope_statement": doc["scope_statement"],
            "hourly_rate_usd": doc["config"]["hourly_rate_usd"],
            "rounding": doc["config"]["rounding"],
            "unit": freq["unit"],
            "unit_definition": freq["unit_definition"],
            "unit_caveat": freq["unit_caveat"],
            "incidents": incidents,
            "incidents_by_month": freq["incidents_by_month"],
            "frequency_rule_results": freq["rule_results"],
            "monthly_rate": freq["monthly_rate"],
            "monthly_rate_status": freq["monthly_rate_status"],
            "monthly_rate_null_reason": freq["monthly_rate_null_reason"],
            "per_incident_minutes_total": per_incident,
            "window_minutes_total": {s: per_incident[s] * incidents for s in per_incident},
            "automatable_minutes_hypothesis": effort["automatable_minutes_hypothesis"],
            "window": effort["window"],
            "monthly": effort["monthly"],
            "monthly_null_reason": effort["monthly_null_reason"],
            "savings_potential": opportunity["savings"]["potential"],
            "savings_proven": opportunity["savings"]["proven"],
        },
        "assumptions": opportunity["assumptions"],
        "limitations": opportunity["limitations"] + ARTIFACT_LIMITATIONS,
        "unverified": opportunity["unverified"],
        "citations": citations,
        "shared_evidence": opportunity["shared_evidence"],
        "sources": {k: inputs["hashes"][k] for k in sorted(inputs["hashes"])},
    }


def build_packages(inputs: dict) -> tuple[list[dict], list[dict]]:
    """(selection report, packages of the selected opportunities in rank order)."""
    doc = inputs["opportunities.json"]
    by_id = {o["opportunity_id"]: o for o in doc["opportunities"]}
    report = selection_report(doc)
    packages = [build_package(by_id[r["opportunity_id"]], inputs) for r in report if r["selected"]]
    return report, packages
