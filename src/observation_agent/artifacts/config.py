"""Configuration of the artifact stage. Written into every output manifest."""

from __future__ import annotations

SCHEMA_VERSION = 1

ARTIFACT_CONFIG = {
    "schema_version": SCHEMA_VERSION,
    "selection": {
        # An opportunity gets artifacts only when every rule passes.
        "rank_tiers": ["quantified_monthly", "quantified_window_only"],
        "effort_status": "estimated",
        "min_incidents": 3,
        "min_validated_event_quotes": 3,
        "rationale": {
            "rank_tiers": "only opportunities whose effort the pipeline could estimate; recurring patterns carry no "
                          "effort assumption and are never quantified",
            "effort_status": "the hour and dollar figures in the package must exist in opportunities.json",
            "min_incidents": "an artifact for repeated work needs more than an isolated case; 3 matches the "
                             "pipeline's minimum recurrence for a subject template",
            "min_validated_event_quotes": "the artifact must rest on verbatim quotes from event messages, checked "
                                          "against the raw files, not only on paths and Message-IDs",
            "not_used": "dollar value is not a selection rule: every figure is an unvalidated hypothesis",
        },
    },
    # Artifact kinds per case group key. A group not listed gets the default.
    "artifacts_by_group": {
        "uncovered_volume_and_writeoff": ["sop", "checklist"],
        "contract_deal_coverage": ["email_template", "checklist"],
        "allocation_measurement_reconciliation": ["reconciliation_template", "checklist"],
    },
    "default_artifacts": ["checklist"],
    "content_rules": [
        "every number and every quote comes from the evidence package, through a recorded pointer",
        "fixed template text contains no digit, names no owner, sets no deadline and states no existing policy",
        "estimates appear only under a heading that calls them hypotheses",
        "reviewer text appears only on lines or under headings that call it a reviewer assertion",
        "no statement of a realized, proven or guaranteed saving",
    ],
    # A sentence that matches one of these and holds no negation is rejected.
    "forbidden_claims": [
        r"\bproven sav", r"\brealized sav", r"\brealised sav", r"\bguarantee", r"\bROI\b",
        r"\breturn on investment\b", r"\b(?:will|would) save\b", r"\bsaves\b", r"\bsaved\b",
    ],
    "negations": ["no", "not", "none", "never", "nothing", "without"],
}
