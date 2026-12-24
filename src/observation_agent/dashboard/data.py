"""Read-only data layer of the dashboard.

Everything here reads and joins; nothing recomputes a rule, an estimate or a
total. Figures come from data/analysis/opportunities.json and the other
versioned outputs exactly as the pipeline wrote them.

Privacy: every response is built from explicit field lists (no corpus header
such as From or To, no case name, no message body), and passes the same
checks as the pipeline's published text before it is served. The message view
shows only cited messages: a minimal header, the validated quote and at most
CONTEXT_CHARS characters on each side of it, withheld whole if any part trips
a privacy rule or holds a capitalized first name or surname from the corpus
headers in any position. Meter, contract and deal numbers arrive masked from
the pipeline (commercial_ids); the context is masked the same way, or withheld
when an identifier would be left in it. This is a partial protection, not
anonymization.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import cli as artifacts_cli
from observation_agent.dashboard import bottlenecks
from observation_agent.dashboard.artifacts_view import ArtifactsView

CONTEXT_CHARS = 160
ID_FIELDS = frozenset({
    "path", "message_id", "opportunity_id", "candidate_id", "case_id", "unit_id", "case_ids", "candidate_ids",
    "also_in", "counted_in", "key", "from_tags", "unmapped_tags", "tags", "href", "group", "primary_group",
    "mailbox", "mailboxes",
})
_MONTH = re.compile(r"^\d{4}-\d{2}$")

LIMITATIONS = [
    "No monthly estimate: none of the four case groups meets the frequency rule, so hours and dollars are given "
    "only for the observed window, and the window total is never divided into months.",
    "The window figures are hypotheses: incidents from a curated sample of 27 reviewer cases, times unvalidated "
    "minutes per activity, at 85 USD per hour. Automatable effort is an upper bound, with no automation rate.",
    "No saving has been validated in operation, so proven savings are null and no ROI is reported.",
    "Recurring patterns are recurrences in this archive, not confirmed processes. They carry no effort "
    "assumption, so they have no hours or dollars; their observed frequency is a count of threads, not a "
    "monthly estimate.",
    "Case outcomes are the reviewer's assertions; none is verified by the pipeline.",
    "Privacy protection is partial: quotes and context are checked against names from the corpus headers, which "
    "does not detect names that appear only in bodies, nicknames or lone surnames.",
]
# What each confidence level means, as opportunities.py assigns it (checked against
# the data by the tests): case groups are always "low"; a recurring pattern takes
# the recurrence detector's best level, capped at "medium" because it has no effort data.
CONFIDENCE_LEVELS = {
    "low": "Every case group. Its incidents come from a curated sample and its effort minutes are unvalidated "
           "hypotheses; the reasons also say when the monthly frequency rule is not met.",
    "medium": "Recurring patterns. The recurrence detector's confidence in the pattern, capped at medium "
              "because no effort data applies to a pattern.",
    "high": "Not assigned to any opportunity: no case group can rise above low, and patterns are capped at medium.",
}
# Why a citation has no published quote. The pipeline records only "withheld_privacy" or
# "none_available"; for the latter the dashboard reads which case applies from the published
# spans and the pipeline's own quote rules (op._WORD, quote_selection.max_chars). It explains;
# it does not change which citations have a quote.
QUOTE_REASONS = {
    "withheld_privacy": "Quote withheld by the privacy check: the candidate text tripped a privacy rule, so "
                        "only the path and Message-ID are shown.",
    "no_linked_span": "No extracted span of this case falls in this message. Quotes come only from the "
                      "extraction spans linked to the case; a claim the case checks find here (such as a meter "
                      "number) is a match, not a published quote.",
    "spans_not_publishable": "The extracted spans of this case in this message are dates and numbers only. "
                             "A published quote must contain a word, so none of them can be shown.",
    "subject_not_publishable": "The subject of this message is empty, too long or has no word, so it cannot "
                               "be the quote of a pattern occurrence.",
    "not_recorded": "The pipeline published no quote for this citation and recorded no more specific reason.",
}
GAPS = [
    "Monthly hours and dollars per opportunity, which the assignment asks for, are not reported: the data does "
    "not meet the frequency rule.",
    "Where work stalls (waiting times between steps) is not measured yet.",
]


# Limitations shown on the screen they apply to (the overview and the impact view), not in a footnote.
OVERVIEW_LIMITATIONS = [
    "Threads are reconstructed from subjects, reply and forward prefixes, quoted chains and shared participants; "
    "they are inferred, not read from a thread header, and each carries a reconstruction confidence.",
    "Process candidates are recurrences in this archive (repeated subject templates, subject term families, "
    "repeated bodies), not confirmed processes.",
    "Opportunities come from a curated sample of reviewer cases and from recurring patterns; they describe this "
    "archive, not the whole company.",
    "Selection for artifacts is a deterministic rule over the published opportunities; being selected does not "
    "validate a saving.",
]
IMPACT_LIMITATIONS = [
    "Hours and dollars cover the observed window only. No monthly figure is reported: none of the case groups "
    "meets the frequency rule, and the window total is never divided into months.",
    "Incident counts are observed in a curated sample of reviewer cases; minutes per activity are unvalidated "
    "assumptions, so the hours and dollars are estimates, given as low, base and high.",
    "Automatable effort is a hypothesis and an upper bound: no automation or realization rate is applied.",
    "No saving has been validated in operation: proven savings and ROI are unavailable.",
    "Recurring patterns carry no effort assumption, so they have no hours or dollars and are left out of the totals.",
]
UNAVAILABLE_REASONS = {
    "monthly": "Not calculated: the frequency rule is not met by any case group, so no monthly rate exists.",
    "proven_savings": "Not available: no saving has been validated in operation.",
    "roi": "Not available: there is no validated saving and no implementation cost to compare it with.",
}


class DashboardError(RuntimeError):
    """The dashboard cannot start, or a response failed a privacy check."""


class NotFound(LookupError):
    """No such opportunity, case, month or cited message."""


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _audit_summary(path: Path, opportunities_sha256: str) -> dict:
    if not path.is_file():
        return {"available": False}
    rows = dict(re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|$", path.read_text(encoding="utf-8"), re.MULTILINE))
    recorded = rows.get("Audited file SHA-256", "").strip("`")
    return {
        "available": True,
        "report": "docs/privacy_audit.md",
        "current": recorded == opportunities_sha256,
        "strings_checked": rows.get("Distinct published strings checked"),
        "flagged": rows.get("Strings flagged by the rules"),
        "result": rows.get("Result"),
    }


def _trim_context(before: str, after: str, cut_before: bool, cut_after: bool) -> tuple[str, str]:
    """Cut a truncated side back to a whitespace boundary, so no word is split."""
    if cut_before and re.search(r"\s", before):
        before = before[re.search(r"\s", before).end():]
    if cut_after and re.search(r"\s", after):
        after = after[: max(m.start() for m in re.finditer(r"\s", after))]
    return before, after


def name_tokens(text: str, names: dict) -> list[str]:
    """Capitalized words that are a known first name or surname, anywhere in the
    text. Stricter than the pipeline's rules, which skip a lone first name at
    the start of a sentence (a salutation such as "Jane:" would pass them).
    Used for context only, where withholding costs nothing but the context."""
    exempt = set(op.OPPORTUNITY_CONFIG["privacy"]["non_person_tokens"]) | op._MONTH_WORDS
    pool = names["firsts"] | names["lasts"]
    return [w for w in op._WORD.findall(text) if w[0].isupper() and w.lower() in pool and w.lower() not in exempt]


def quote_context(text: str, start: int, end: int, names: dict, width: int = CONTEXT_CHARS,
                  known: frozenset[str] = frozenset()) -> dict:
    """At most ``width`` characters on each side of text[start:end], or nothing
    if the context, alone or joined to the quote, trips a privacy rule or holds
    a capitalized first name or surname anywhere (see name_tokens). Labelled
    commercial identifiers are masked; a context that, masked, still holds a
    ``known`` identifier, or whose masking depends on the quote beside it, is
    withheld whole."""
    lo, hi = max(0, start - width), min(len(text), end + width)
    before, after = _trim_context(text[lo:start], text[end:hi], lo > 0, hi < len(text))
    masked = [commercial_ids.mask_text(x) for x in (before, text[start:end], after)]
    if commercial_ids.mask_text(before + text[start:end] + after) != "".join(masked) or any(
            n in known for side in (masked[0], masked[2]) for n in re.findall(r"(?<!\d)\d{4,12}(?!\d)", side)):
        return {"status": "withheld_privacy", "before": None, "after": None}
    before, after = masked[0], masked[2]
    joined = before + masked[1] + after
    for piece in (before, after, joined):
        block, review = op.privacy_findings(piece, names)
        if block or review or "@" in piece:
            return {"status": "withheld_privacy", "before": None, "after": None}
    if name_tokens(before + " " + after, names):
        return {"status": "withheld_privacy", "before": None, "after": None}
    return {"status": "shown" if (before.strip() or after.strip()) else "none", "before": before, "after": after}


def privacy_gate(response, names: dict) -> None:
    """Raise if any served string, identifiers aside, trips a privacy rule or
    holds an "@" (Message-IDs aside)."""
    def walk(node, key=None):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and key in ID_FIELDS:
            # Identifiers, paths and mailboxes: original mailbox names and reviewed terms only.
            rules = op.guard_findings(node, names) + commercial_ids.findings(node)
            if rules:
                raise DashboardError(f"field '{key}' trips the publication guard: {rules}")
        elif isinstance(node, str):
            block, review = op.privacy_findings(node, names)
            block += commercial_ids.findings(node)
            if block or review or "@" in node:
                raise DashboardError(f"field '{key}' trips the privacy check: {block + review}")
    walk(response)


class Dashboard:
    """All responses of the dashboard, built from files on disk at start."""

    def __init__(self, root: Path, corpus_dir: Path | None = None, inventory: Path | None = None,
                 artifacts_dir: Path | None = None):
        self.root = Path(root)
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir else self.root / "output" / "artifacts"
        analysis = self.root / "data" / "analysis"
        corpus_dir = Path(corpus_dir) if corpus_dir else self.root / "corpus"
        inventory = Path(inventory) if inventory else self.root / "data" / "cache" / "inventory.jsonl"
        for needed in (analysis / "opportunities.json", corpus_dir, inventory):
            if not needed.exists():
                raise DashboardError(f"missing {needed}; run ingestion and the analysis pipeline first")
        raw = (analysis / "opportunities.json").read_bytes()
        self.doc = json.loads(raw)
        if self.doc.get("status") != "built":
            raise DashboardError("opportunities.json was built without the corpus; rerun the pipeline with --corpus")
        self.cases = {c["case_id"]: c for c in _read_json(analysis / "cases.json")["cases"]}
        self.case_summary = _read_json(analysis / "case_summary.json")
        self.extraction_summary = _read_json(analysis / "extraction_summary.json")
        self.summary = _read_json(analysis / "summary.json")
        self.manifest = _read_json(analysis / "manifest.json")
        with (self.root / "data" / "manual" / "effort_assumptions.csv").open(encoding="utf-8", newline="") as f:
            self.effort_rows = list(csv.DictReader(f))
        self.opportunities_sha256 = hashlib.sha256(raw).hexdigest()
        self.audit = _audit_summary(self.root / "docs" / "privacy_audit.md", self.opportunities_sha256)
        selection_path = self.artifacts_dir / "selection.json"
        self.selection = _read_json(selection_path) if selection_path.is_file() else None

        records = [json.loads(line) for line in inventory.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.records = {r["path"]: r for r in records}
        self.sources = op.Sources(corpus_dir, records)
        self.names = op.publication_names(self.sources, records)
        self.known_ids = commercial_ids.known_identifiers(records)

        self.ops = {o["opportunity_id"]: o for o in self.doc["opportunities"]}
        self.group_of_case = {cid: o["opportunity_id"] for o in self.doc["opportunities"]
                              for cid in o["source"]["case_ids"]}
        # Intervals between responses: numbers only, from the pipeline's threads.
        self.bottlenecks = bottlenecks.build(bottlenecks.load_threads(analysis / "threads.jsonl"),
                                             self.doc["opportunities"],
                                             bottlenecks.load_candidate_threads(analysis / "process_candidates.json"))
        # The artifacts: status from the artifact stage's own validator, content checked at start.
        self.artifacts = ArtifactsView(
            self.artifacts_dir, {o["opportunity_id"]: o["name"] for o in self.doc["opportunities"]},
            validate=lambda: artifacts_cli.validate_written(analysis, self.root / "data" / "manual", inventory,
                                                            corpus_dir, self.artifacts_dir),
            passes_privacy=self._passes_privacy)
        # The extraction spans the pipeline draws case-group quotes from: evidence links of
        # case_links.jsonl with text, exactly as opportunities.build_group_opportunities reads them.
        self.case_spans: dict[tuple[str, str], list[str]] = {}
        for line in (analysis / "case_links.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            link = json.loads(line)
            if link.get("is_evidence"):
                for ev in link.get("evidence", []):
                    # A span withheld at publication (text null) is not a publishable span.
                    if ev.get("text") is not None:
                        self.case_spans.setdefault((link["case_id"], ev["path"]), []).append(ev["text"])
        # Every cited message, with what cites it: opportunity evidence and case citations.
        self.cited: dict[tuple[str, str], list[dict]] = {}
        for o in self.doc["opportunities"]:
            for e in o["evidence"]:
                self.cited.setdefault((e["path"], e["message_id"]), []).append({
                    "opportunity_id": o["opportunity_id"], "name": o["name"], "category": o["category"],
                    "case_id": e["case_id"], "candidate_id": e["candidate_id"], "role": e["role"],
                    "quote": e["quote"], "quote_status": e["quote_status"], "quote_note": self.quote_note(e),
                })
        for case in self.cases.values():
            for c in case["citations"]:
                if c.get("resolved"):
                    self.cited.setdefault((c["path"], c["message_id"]), [])

    # --- shared pieces ------------------------------------------------------

    def _passes_privacy(self, payload) -> bool:
        try:
            privacy_gate(payload, self.names)
        except DashboardError:
            return False
        return True

    def artifact(self, opportunity_id: str, file: str) -> dict:
        found = self.artifacts.document(opportunity_id, file)
        if found is None:
            raise NotFound(f"{opportunity_id}/{file}")
        return found

    def quote_note(self, evidence: dict) -> dict | None:
        """Why an evidence citation has no published quote; None when it has one."""
        if evidence["quote"] is not None:
            return None
        if evidence["quote_status"] == "withheld_privacy":
            code = "withheld_privacy"
        elif evidence["case_id"]:
            spans = self.case_spans.get((evidence["case_id"], evidence["path"]), [])
            if not spans:
                code = "no_linked_span"
            elif not any(op._WORD.search(commercial_ids.strip_markers(t).strip()) for t in spans):
                code = "spans_not_publishable"
            else:
                code = "not_recorded"
        else:
            subject = (self.records.get(evidence["path"], {}).get("subject") or "").strip()
            limit = self.doc["config"]["quote_selection"]["max_chars"]
            code = ("subject_not_publishable" if not subject or len(subject) > limit or not op._WORD.search(subject)
                    else "not_recorded")
        return {"code": code, "text": QUOTE_REASONS[code]}

    def evidence_quotes(self) -> dict:
        """Opportunity citations split by what is published: quote, withheld, no publishable quote."""
        entries = [e for o in self.doc["opportunities"] for e in o["evidence"]]
        reasons: dict[str, int] = {}
        for e in entries:
            note = self.quote_note(e)
            if note and note["code"] != "withheld_privacy":
                reasons[note["code"]] = reasons.get(note["code"], 0) + 1
        return {
            "citations": len(entries),
            "message_ids_verified": sum(1 for e in entries if e["raw_message_id_check"] == "match"),
            "quotes_published": sum(1 for e in entries if e["quote"] is not None),
            "withheld_privacy": sum(1 for e in entries if e["quote_status"] == "withheld_privacy"),
            "no_publishable_quote": sum(1 for e in entries if e["quote"] is None and e["quote_status"] != "withheld_privacy"),
            "no_publishable_quote_reasons": dict(sorted(reasons.items())),
            "unique_messages": len({(e["path"], e["message_id"]) for e in entries}),
        }

    def message_meta(self, path: str) -> dict:
        record = self.records.get(path, {})
        return {"path": path, "mailbox": record.get("mailbox") or path.split("/", 1)[0],
                "date": record.get("date") or None}

    def _support(self, case_ids: list[str]) -> dict:
        counts: dict[str, int] = {}
        for cid in case_ids:
            status = self.cases[cid]["support_status"]
            counts[status] = counts.get(status, 0) + 1
        return dict(sorted(counts.items()))

    def _row(self, o: dict) -> dict:
        f = o["frequency"]
        row = {
            "opportunity_id": o["opportunity_id"], "rank": o["rank"], "rank_tier": o["rank_tier"], "name": o["name"],
            "category": o["category"], "unit": f["unit"], "count": f["incidents"],
            "active_months": f["active_months"], "messages": f["messages"],
            "frequency_rule": f["monthly_rate_status"], "frequency_rule_reason": f["monthly_rate_null_reason"],
            "confidence": o["confidence"]["level"], "evidence_items": len(o["evidence"]),
            # Counts per month and the window they were observed in, as the pipeline wrote them.
            "incidents_by_month": f["incidents_by_month"], "observation_window": f["observation_window"],
        }
        if o["category"] == "exception_handling":
            row["window"] = o["effort"]["window"]
            row["support"] = self._support(o["source"]["case_ids"])
            row["cases"] = len(o["source"]["case_ids"])
        else:
            # Observed recurrence in the archive (threads per month), only where the rule is met. Not money.
            row["observed_occurrences_per_month"] = f["monthly_rate"]
        return row

    # --- responses ------------------------------------------------------------

    def observation_window(self) -> dict | None:
        """The window shared by every case group, as the pipeline wrote it; None if they differ."""
        groups = [o for o in self.doc["opportunities"] if o["category"] == "exception_handling"]
        windows = sorted({json.dumps(o["frequency"]["observation_window"], sort_keys=True) for o in groups})
        return json.loads(windows[0]) if len(windows) == 1 else None

    def selected(self) -> dict:
        """Which opportunities the artifact stage selected, read from its selection.json."""
        if self.selection is None:
            return {"available": False, "count": None, "opportunity_ids": [], "not_selected": [],
                    "reason": "output/artifacts/selection.json not found; run observation-artifacts."}
        rows = self.selection["opportunities"]
        consistent = {r["opportunity_id"] for r in rows} == set(self.ops)
        rules = {k: v for k, v in self.selection["selection_rules"].items() if k != "rationale"}
        return {
            "available": True,
            "consistent_with_opportunities": consistent,
            "count": sum(1 for r in rows if r["selected"]),
            "opportunity_ids": [r["opportunity_id"] for r in rows if r["selected"]],
            "not_selected": [{"opportunity_id": r["opportunity_id"], "failed_rules": r["failed_rules"]}
                             for r in rows if not r["selected"]],
            "rules": rules,
            "source": "output/artifacts/selection.json",
        }

    def pipeline_counts(self) -> dict:
        """Headline counts of the pipeline, each with what kind of finding it is."""
        observed, inferred = self.summary["observed"], self.summary["inferred"]
        groups = sum(1 for o in self.doc["opportunities"] if o["category"] == "exception_handling")
        return {
            "messages": {"finding_type": "observed", "files": observed["inventory_records"],
                         "unique": observed["unique_messages"], "duplicates": observed["duplicate_files"]},
            "threads": {"finding_type": "inferred", "total": inferred["threads"],
                        "multi_message": inferred["multi_message_threads"],
                        "by_reconstruction_confidence": inferred["threads_by_reconstruction_confidence"]},
            "process_candidates": {"finding_type": "inferred", "total": inferred["process_candidates"],
                                   "by_kind": inferred["candidates_by_kind"],
                                   "by_confidence": inferred["candidates_by_confidence"]},
            "opportunities": {"finding_type": "inferred", "total": len(self.doc["opportunities"]),
                              "case_groups": groups, "recurring_patterns": len(self.doc["opportunities"]) - groups},
            "selected": self.selected(),
        }

    def overview(self) -> dict:
        ordered = sorted(self.doc["opportunities"], key=lambda o: o["rank"])
        groups = [o for o in ordered if o["category"] == "exception_handling"]
        window = self.observation_window()
        months = []
        if window:
            y, m = map(int, window["first_month"].split("-"))
            while f"{y:04d}-{m:02d}" <= window["last_month"]:
                months.append(f"{y:04d}-{m:02d}")
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        observed = self.summary["observed"]
        cs = self.case_summary
        return {
            "scope_statement": self.doc["scope_statement"],
            "code_version": self.manifest.get("code_version"),
            # Content versions of the served data. The pipeline records no build date, so none is shown.
            "data_version": {"code_version": self.manifest.get("code_version"),
                             "opportunities_sha256": self.opportunities_sha256,
                             "inventory_sha256": self.manifest.get("inventory_sha256")},
            "totals": {
                "window": self.doc["totals"]["window"],
                "monthly": self.doc["totals"]["monthly"],
                "proven_savings": self.doc["totals"]["proven_savings"],
                "counted_opportunities": self.doc["totals"]["counted_opportunities"]["window"],
                "observation_window": window,
                "groups_meeting_frequency_rule": sum(
                    1 for o in groups if o["frequency"]["monthly_rate_status"] == "sufficient"),
                "groups": len(groups),
            },
            "hourly_rate_usd": self.doc["config"]["hourly_rate_usd"],
            "case_groups": [self._row(o) for o in groups],
            "recurring_patterns": [self._row(o) for o in ordered if o["category"] == "recurring_process"],
            "incidents_by_month": {
                "months": months,
                "series": [{"opportunity_id": o["opportunity_id"], "name": o["name"],
                            "counts": o["frequency"]["incidents_by_month"]} for o in groups],
            },
            "cases": {
                "total": len(self.cases),
                "by_support_status": cs["cases_by_support_status"],
                "volume_comparisons": cs["volume_comparisons"],
                "outcomes_claiming_completion": cs["outcomes_claiming_completion"],
                "outcomes_machine_verified": cs["outcomes_machine_verified"],
            },
            "corpus": {k: observed.get(k) for k in ("inventory_records", "unique_messages", "duplicate_files",
                                                    "first_date", "last_date", "months_with_messages", "mailboxes")},
            "validation": {
                "opportunities": self.doc["validation"],
                "evidence_quotes": self.evidence_quotes(),
                "case_spans_validated": cs["spans_validated"],
                "case_citations_validated": cs["citations_validated"],
                "extractions": self.extraction_summary["extractions"],
                "extraction_spans_validated": self.extraction_summary["spans_validated"],
                "extraction_citations_validated": self.extraction_summary["citations_validated"],
            },
            "excluded_candidates": len(self.doc["excluded_candidates"]),
            "pipeline": self.pipeline_counts(),
            "limitations": OVERVIEW_LIMITATIONS,
        }

    def impact(self) -> dict:
        """Hours and dollars exactly as the pipeline published them, each labelled
        observed, estimate or hypothesis; monthly values, proven savings and ROI
        stay unavailable, with the reason."""
        selected = set(self.selected()["opportunity_ids"])
        totals = self.doc["totals"]
        counted = totals["counted_opportunities"]["window"]
        rows = []
        for o in sorted((self.ops[i] for i in counted), key=lambda o: o["rank"]):
            effort, potential = o["effort"], o["savings"]["potential"]
            rows.append({
                "opportunity_id": o["opportunity_id"], "name": o["name"], "rank": o["rank"],
                "selected_for_artifacts": o["opportunity_id"] in selected,
                "incidents": {"finding_type": "observed", "value": o["frequency"]["incidents"],
                              "unit": o["frequency"]["unit"]},
                "minutes_per_incident": {"finding_type": "estimate", **effort["per_incident_minutes_total"]},
                "hours": {"finding_type": "estimate", **effort["window"]["total_hours"]},
                "usd": {"finding_type": "estimate", **effort["window"]["total_usd"]},
                "automatable_hours": {"finding_type": "hypothesis", **effort["window"]["automatable_hours_hypothesis"]},
                "automatable_usd": {"finding_type": "hypothesis", **effort["window"]["automatable_usd_hypothesis"]},
                "monthly": None, "monthly_reason": effort["monthly_null_reason"],
                "proven_savings": None, "proven_status": o["savings"]["proven"]["status"],
                "potential_basis": potential["basis"],
            })
        window = totals["window"]
        return {
            "scope_statement": self.doc["scope_statement"],
            "hourly_rate_usd": self.doc["config"]["hourly_rate_usd"],
            "rounding": self.doc["config"]["rounding"],
            "observation_window": self.observation_window(),
            "totals": {
                "hours": {"finding_type": "estimate", **window["total_hours"]},
                "usd": {"finding_type": "estimate", **window["total_usd"]},
                "automatable_hours": {"finding_type": "hypothesis", **window["automatable_hours_hypothesis"]},
                "automatable_usd": {"finding_type": "hypothesis", **window["automatable_usd_hypothesis"]},
                "counted_opportunities": counted,
            },
            "monthly": None, "proven_savings": None, "roi": None,
            "unavailable": [{"figure": k, "value": None, "reason": v} for k, v in UNAVAILABLE_REASONS.items()],
            "rows": rows,
            "excluded_from_totals": [{"opportunity_id": e["opportunity_id"], "reason": e["reason"]}
                                     for e in totals["excluded_from_totals"]],
            "finding_types": {
                "observed": "Counted in the data (incidents in the reviewer sample, verified citations).",
                "estimate": "Computed from observed incidents and unvalidated minutes per activity, at the hourly rate.",
                "hypothesis": "An upper bound that assumes the mapped activities can be automated; not validated.",
                "unavailable": "Not computed because the data does not support it.",
            },
            "limitations": IMPACT_LIMITATIONS,
        }

    def method(self) -> dict:
        cfg = self.doc["config"]
        return {
            "scope_statement": self.doc["scope_statement"],
            "hourly_rate_usd": cfg["hourly_rate_usd"],
            "rounding": cfg["rounding"],
            "effort_assumptions": [
                {"activity": r["activity"], "low": int(r["low_minutes"]), "base": int(r["base_minutes"]),
                 "high": int(r["high_minutes"]), "estimate_type": r["estimate_type"],
                 "justification": r["justification"]} for r in self.effort_rows],
            "frequency_rule": {k: v for k, v in cfg["frequency_rule"].items() if k != "rationale"},
            "frequency_rule_rationale": cfg["frequency_rule"]["rationale"],
            "automation_hypothesis": cfg["automation_mapping"]["limitation"],
            "incident_definition": op.UNIT_DEFINITION,
            "incident_caveat": op.UNIT_CAVEAT,
            "privacy_statement": cfg["privacy"]["statement"],
            "privacy_audit": self.audit,
            "limitations": LIMITATIONS,
            "gaps": GAPS,
            "quote_reasons": QUOTE_REASONS,
            "confidence_levels": [
                {"level": level, "meaning": meaning,
                 "opportunities": sum(1 for o in self.doc["opportunities"] if o["confidence"]["level"] == level),
                 "reasons": sorted({r for o in self.doc["opportunities"] if o["confidence"]["level"] == level
                                    for r in o["confidence"]["reasons"]})}
                for level, meaning in CONFIDENCE_LEVELS.items()],
            "excluded_candidates": self.doc["excluded_candidates"],
        }

    def opportunity(self, opportunity_id: str) -> dict:
        o = self.ops.get(opportunity_id)
        if o is None:
            raise NotFound(opportunity_id)
        paths = sorted({e["path"] for e in o["evidence"]})
        result = {k: o[k] for k in ("opportunity_id", "rank", "rank_tier", "rank_reasons", "name", "description",
                                    "category", "confidence", "frequency", "effort", "savings", "participants",
                                    "evidence", "shared_evidence", "overlap", "assumptions", "limitations",
                                    "unverified")}
        result["evidence"] = [{**e, "quote_note": self.quote_note(e)} for e in o["evidence"]]
        result["source"] = {"kind": o["source"]["kind"], "case_ids": o["source"]["case_ids"],
                            "candidate_ids": o["source"]["candidate_ids"]}
        result["names"] = {x["opportunity_id"]: x["name"] for x in self.doc["opportunities"]}
        result["messages"] = {p: self.message_meta(p) for p in paths}
        if o["category"] == "exception_handling":
            result["cases"] = [{"case_id": cid, "exception_type": self.cases[cid]["manual"]["exception_type"],
                                "support_status": self.cases[cid]["support_status"]}
                               for cid in o["source"]["case_ids"]]
        return result

    def _case_quote(self, case_id: str, path: str, message_id: str) -> dict:
        """The quote status of a case citation in its group's evidence (the same row the opportunity shows)."""
        for ref in self.cited.get((path, message_id), []):
            if ref["case_id"] == case_id:
                return {"quote": ref["quote"]["text"] if ref["quote"] else None,
                        "quote_text_status": ref["quote"].get("text_status") if ref["quote"] else None,
                        "quote_status": ref["quote_status"], "quote_note": ref["quote_note"]}
        return {"quote": None, "quote_text_status": None, "quote_status": None, "quote_note": None}

    def month(self, opportunity_id: str, month: str) -> dict:
        o = self.ops.get(opportunity_id)
        if o is None or not _MONTH.match(month) or month not in o["frequency"]["incidents_by_month"]:
            raise NotFound(f"{opportunity_id} {month}")
        units = [u for u in o["frequency"]["units"] if u["month"] == month]
        return {
            "opportunity_id": opportunity_id, "name": o["name"], "category": o["category"], "month": month,
            "unit": o["frequency"]["unit"], "count": o["frequency"]["incidents_by_month"][month], "units": units,
            "messages": {m["path"]: self.message_meta(m["path"]) for u in units for m in u["messages"]},
            "note": "A count of documented units in this month, not a monthly estimate.",
        }

    def case(self, case_id: str) -> dict:
        c = self.cases.get(case_id)
        if c is None:
            raise NotFound(case_id)
        manual = c["manual"]
        texts = {}
        for field in ("documented_issue", "requested_action"):
            value = manual.get(field) or ""
            block, review = op.privacy_findings(value, self.names)
            texts[field] = None if (block or review or "@" in value) else value
        return {
            "case_id": case_id,
            "opportunity_id": self.group_of_case.get(case_id),
            "group": c["primary_group"],
            "exception_type": manual["exception_type"],
            "documented_issue": texts["documented_issue"],
            "requested_action": texts["requested_action"],
            "outcome": {k: c["outcome_review"][k] for k in ("outcome", "claims_completion", "machine_verified", "note")},
            "support_status": c["support_status"],
            "support_reasons": c["support_reasons"],
            "support_scope": c["support_scope"],
            "claim_checks": [
                {"claim_type": k["claim_type"], "claimed": k["claimed"], "result": k["result"],
                 "confidence": k["confidence"],
                 "evidence": [{"path": e["path"], "message_id": e["message_id"], "field": e["field"],
                               "text": e["text"], "text_status": e.get("text_status"),
                               "in_quoted_text": e["in_quoted_text"]} for e in k["evidence"]]}
                for k in c["claim_checks"]],
            "volumes": [{"manual_value": v["manual_value"], "comparison": v["comparison"],
                         "extracted": [{"path": x["path"], "message_id": x["message_id"],
                                        "total_volume_mmbtu": x["total_volume_mmbtu"]} for x in v["extracted"]]}
                        for v in c["volumes"]],
            "citations": [{"path": x["path"], "message_id": x["message_id"], "role": x["role"],
                           **self._case_quote(case_id, x["path"], x["message_id"])}
                          for x in c["citations"] if x.get("resolved")],
            "messages": {x["path"]: self.message_meta(x["path"]) for x in c["citations"] if x.get("resolved")},
        }

    def message(self, path: str, message_id: str) -> dict:
        refs = self.cited.get((path, message_id))
        if refs is None:
            raise NotFound("not a cited message")  # the requested path is not echoed
        try:
            raw_message_id = self.sources.check_message_id(path, message_id)
        except op.OpportunityError:
            raw_message_id = "mismatch"
        record = self.records[path]
        quotes, index, references = [], {}, []
        for ref in refs:
            q = ref["quote"]
            key = (q["field"], q["start"], q["end"]) if q else None
            if q and key not in index:
                index[key] = len(quotes)
                field_text = record.get(q["field"]) or ""
                # Checked through the original text at the quote's offsets (in memory only):
                # the published text is that original, or that original with its commercial
                # identifiers masked.
                original = commercial_ids.original_span(field_text, q)
                quotes.append({
                    "text": q["text"], "text_status": q.get("text_status"), "field": q["field"],
                    "quote_kind": q["quote_kind"], "in_quoted_text": q["in_quoted_text"],
                    "raw_check": self.sources.raw_quote_check(path, original) if original is not None else None,
                    "inventory_check": "match" if original is not None else "mismatch",
                    "context": quote_context(field_text, q["start"], q["end"], self.names, known=self.known_ids),
                })
            # One entry per citation: who cites the message, in which role, and which quote
            # (if any) belongs to that citation, or why it has none.
            references.append({
                "opportunity_id": ref["opportunity_id"], "name": ref["name"], "category": ref["category"],
                "case_id": ref["case_id"], "candidate_id": ref["candidate_id"], "role": ref["role"],
                "quote_status": ref["quote_status"], "quote_index": index[key] if q else None,
                "quote_note": ref["quote_note"],
            })
        case_refs = [{"case_id": cid, "role": x["role"]} for cid, case in sorted(self.cases.items())
                     for x in case["citations"] if x.get("resolved") and x["path"] == path
                     and x["message_id"] == message_id]
        return {
            **self.message_meta(path),
            "message_id": message_id,
            "raw_file_check": "found" if (f := self.sources.file(path)) is not None and f.is_file() else "missing",
            "raw_message_id_check": raw_message_id,
            "quotes": quotes,
            "quote_statuses": sorted({r["quote_status"] for r in refs}),
            "references": references,
            "case_citations": case_refs,
            "note": "Minimal header, validated quote and short context only; the full message is not shown.",
        }

    def search_index(self) -> dict:
        """What the global search can find: opportunities, cases, cited messages and excluded
        candidates, by name and identifier only. No quote, body or header text."""
        ordered = sorted(self.doc["opportunities"], key=lambda o: o["rank"])
        return {
            "opportunities": [{"opportunity_id": o["opportunity_id"], "name": o["name"], "rank": o["rank"],
                               "category": o["category"], "confidence": o["confidence"]["level"]} for o in ordered],
            "cases": [{"case_id": cid, "opportunity_id": self.group_of_case.get(cid),
                       "group_name": self.ops[self.group_of_case[cid]]["name"] if cid in self.group_of_case else None,
                       "exception_type": c["manual"]["exception_type"], "support_status": c["support_status"]}
                      for cid, c in sorted(self.cases.items())],
            "messages": [{**self.message_meta(path), "message_id": mid} for path, mid in sorted(self.cited)],
            "excluded_candidates": self.doc["excluded_candidates"],
        }

    def all_responses(self):
        """Every response the dashboard can serve, for the start-up privacy check and the tests."""
        yield "overview", self.overview()
        yield "method", self.method()
        yield "impact", self.impact()
        yield "bottlenecks", self.bottlenecks
        yield "artifacts", self.artifacts.summary()
        for op_id, file in self.artifacts.served():
            yield f"artifact {op_id}/{file}", self.artifact(op_id, file)
        yield "search", self.search_index()
        for oid, o in sorted(self.ops.items()):
            yield f"opportunity {oid}", self.opportunity(oid)
            for month in o["frequency"]["incidents_by_month"]:
                yield f"month {oid} {month}", self.month(oid, month)
        for cid in sorted(self.cases):
            yield f"case {cid}", self.case(cid)
        for path, mid in sorted(self.cited):
            yield f"message {path}", self.message(path, mid)

    def self_check(self) -> int:
        """Run the privacy gate over every response; return how many were checked."""
        n = 0
        for _, response in self.all_responses():
            privacy_gate(response, self.names)
            n += 1
        return n
