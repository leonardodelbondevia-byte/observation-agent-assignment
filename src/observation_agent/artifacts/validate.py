"""Deterministic validation of evidence packages and artifacts.

A package is valid when:
- the analysis outputs it was built from match their manifest;
- it is identical to a fresh build from those outputs;
- every citation is one of the opportunity's citations in opportunities.json,
  its Message-ID matches the raw file and the inventory, and its quote is in
  the inventory at its offsets and verbatim in the raw file (a quote whose
  commercial identifiers are masked is checked through its original text,
  read at the same offsets and never written);
- every figure agrees with an independent recomputation from the effort
  assumptions, the incidents and the hourly rate, and no figure claims a
  monthly rate or a proven saving where the pipeline published none;
- no published string trips the privacy rules.

An artifact is valid when its trace rebuilds it byte for byte from fixed
template text (no digits) and package values, estimates sit under a heading
or on a line that calls them hypotheses, reviewer text sits on a line or under
a heading that calls it a reviewer assertion, every quote is a citation quote,
no line trips the privacy rules, and no sentence claims a saving.

Error messages name the file, field or line and the rule; they never repeat
the text that triggered a privacy or claim rule.

Every check reports an error instead of raising, so one run lists them all.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import package as pkg
from observation_agent.artifacts import privacy, render
from observation_agent.artifacts.config import ARTIFACT_CONFIG

SCENARIOS = ("low", "base", "high")
ESTIMATE_POINTER = re.compile(r"^/estimates/|^/proposed_action/activities/\d+/(minutes|automation_hypothesis_incidents)")
REVIEWER_POINTER = re.compile(r"^/reviewer_cases/\d+/(documented_issue|requested_action|outcome)$")
QUOTE_POINTER = re.compile(r"^/citations/\d+/quote/text$")
_DIGIT = re.compile(r"\d")
_SENTENCE = re.compile(r"[^.!?\n]+")


class Context:
    """Everything the checks read: analysis outputs, inventory, raw files, names."""

    def __init__(self, inputs: dict, records: list[dict], corpus_dir: Path):
        self.inputs = inputs
        self.records = records
        self.sources = op.Sources(corpus_dir, records)
        self.names = op.publication_names(self.sources, records)
        self.opportunities = {o["opportunity_id"]: o for o in inputs["opportunities.json"]["opportunities"]}
        self.counts: Counter = Counter()


def read_records(inventory: Path) -> list[dict]:
    with inventory.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


# --- analysis integrity ----------------------------------------------------------


def check_analysis(ctx: Context) -> list[str]:
    errors = []
    manifest = ctx.inputs["manifest.json"]
    for name in ("opportunities.json", "cases.json"):
        if manifest.get("outputs", {}).get(name) != ctx.inputs["hashes"][f"data/analysis/{name}"]:
            errors.append(f"data/analysis/{name} does not match data/analysis/manifest.json")
    if manifest.get("raw_corpus_checked") is not True:
        errors.append("the analysis manifest records no raw corpus check")
    return errors


# --- packages --------------------------------------------------------------------


def _privacy_errors(document, names: dict, ctx: Context) -> list[str]:
    """Every string (keys and identifiers included); rule names only, never the text."""
    findings, _, checked = privacy.json_findings(document, names)
    ctx.counts["privacy_strings_checked"] += checked
    return [f"privacy check failed at {f['where']}: {f['rules']}" for f in findings]


def check_published_files(files: dict[str, bytes], packages: list[dict], ctx: Context) -> list[str]:
    """Privacy checks of every file to publish (or published), by relative path.
    Errors name the file, the field or line and the rules; never the text."""
    message_ids = privacy.artifact_message_ids(packages)
    errors = []
    for rel in sorted(files):
        result = privacy.file_findings(rel, files[rel], message_ids, ctx.names)
        ctx.counts["published_files_privacy_checked"] += 1
        errors += [f"{rel}: privacy check failed at {f['where']}: {f['rules']}" for f in result["findings"]]
    return errors


def _first_difference(a, b, where: str = "") -> str:
    if type(a) is not type(b):
        return where or "/"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{where}/{k}"
            if a[k] != b[k]:
                return _first_difference(a[k], b[k], f"{where}/{k}")
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{where} (length)"
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return _first_difference(x, y, f"{where}/{i}")
    return where or "/"


def _check_citations(package: dict, opportunity: dict, ctx: Context) -> list[str]:
    errors = []
    published = [{k: e.get(k) for k in pkg.EVIDENCE_KEYS} for e in opportunity["evidence"]]
    cited = [{k: c.get(k) for k in pkg.EVIDENCE_KEYS} for c in package["citations"]]
    if cited != published:
        errors.append("citations differ from the opportunity's evidence in opportunities.json")
    for c in package["citations"]:
        where = f"citation {c.get('citation_id')} ({c.get('path')})"
        try:
            ctx.sources.check_message_id(c["path"], c["message_id"])
        except op.OpportunityError as error:
            errors.append(f"{where}: {error}")
            continue
        quote = c.get("quote")
        if quote is None:
            if c.get("quote_status") == "validated":
                errors.append(f"{where}: validated status without a quote")
            continue
        if c.get("quote_status") != "validated":
            errors.append(f"{where}: a quote is published with status {c.get('quote_status')}")
        ctx.counts["quotes_checked"] += 1
        # A quote with masked commercial identifiers is checked through its original,
        # read from the inventory at its offsets and held in memory only.
        original = ctx.sources.original_quote(c["path"], quote)
        if original is None:
            errors.append(f"{where}: quote does not match the inventory at its offsets")
        elif quote.get("text_status") == commercial_ids.MASKED:
            ctx.counts["quotes_with_masked_identifiers"] += 1
        raw = ctx.sources.raw_quote_check(c["path"], original if original is not None else quote["text"])
        if raw is None:
            errors.append(f"{where}: quote not found verbatim in the raw file")
        elif raw != quote.get("raw_check"):
            errors.append(f"{where}: raw check is {raw}, package says {quote.get('raw_check')}")
        else:
            ctx.counts["quotes_found_in_raw_file"] += 1
    return errors


def _minutes_from_csv(ctx: Context) -> dict[str, dict]:
    out = {}
    for row in ctx.inputs["effort_rows"]:
        out[row["activity"]] = {
            "minutes": {s: int(row[f"{s}_minutes"]) for s in SCENARIOS},
            "estimate_type": row["estimate_type"],
            "purpose": row["justification"],
        }
    return out


def _check_numbers(package: dict, opportunity: dict, ctx: Context) -> list[str]:
    errors = []

    def same(label: str, found, expected) -> None:
        ctx.counts["figures_checked"] += 1
        if found != expected:
            # Values are shown only when they are numbers (or null); text is never echoed.
            def numeric(v):
                if isinstance(v, dict):
                    return all(numeric(x) for x in v.values())
                return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
            if numeric(found) and numeric(expected):
                errors.append(f"{label}: package has {found!r}, recomputed {expected!r}")
            else:
                errors.append(f"{label}: package value differs from the recomputed value")

    est = package["estimates"]
    same("hourly rate", est["hourly_rate_usd"], 85)
    same("hourly rate in the pipeline config", op.OPPORTUNITY_CONFIG["hourly_rate_usd"], 85)
    csv_rows = _minutes_from_csv(ctx)
    activities = package["proposed_action"]["activities"]
    for a in activities:
        row = csv_rows.get(a["activity"])
        if row is None:
            errors.append(f"activity {a['activity']} is not in effort_assumptions.csv")
            continue
        same(f"minutes of {a['activity']}", a["minutes"], row["minutes"])
        same(f"estimate type of {a['activity']}", a["estimate_type"], "hypothesis")
        same(f"estimate type of {a['activity']} in the CSV", row["estimate_type"], "hypothesis")
        same(f"purpose of {a['activity']}", a["purpose"], row["purpose"])

    units = opportunity["frequency"]["units"]
    incidents = len(units)
    same("incidents", est["incidents"], incidents)
    same("incidents in the problem", package["observed_problem"]["incidents"], incidents)
    same("incidents by month", est["incidents_by_month"], dict(sorted(Counter(u["month"] for u in units).items())))
    per_incident = {s: sum(a["minutes"][s] for a in activities) for s in SCENARIOS}
    same("minutes per incident", est["per_incident_minutes_total"], per_incident)
    window_minutes = {s: per_incident[s] * incidents for s in SCENARIOS}
    same("window minutes", est["window_minutes_total"], window_minutes)
    automatable = {s: sum(a["minutes"][s] * a["automation_hypothesis_incidents"] for a in activities)
                   for s in SCENARIOS}
    same("automatable minutes", est["automatable_minutes_hypothesis"], automatable)
    for a in activities:
        if not 0 <= a["automation_hypothesis_incidents"] <= incidents:
            errors.append(f"activity {a['activity']}: more automatable incidents than incidents")
    block, _ = op.money_block(window_minutes, automatable)
    same("window hours and dollars", est["window"], block)
    # Independent of op.money_block: hours = minutes / 60, dollars = exact hours x 85, rounded once.
    for s in SCENARIOS:
        hours = Decimal(window_minutes[s]) / 60
        same(f"window hours ({s})", est["window"]["total_hours"][s], op.round2(hours))
        same(f"window dollars ({s})", est["window"]["total_usd"][s], op.round2(hours * 85))
    same("monthly figures", est["monthly"], None)
    same("monthly rate", est["monthly_rate"], None)
    same("proven saving", est["savings_proven"].get("usd_per_month"), None)
    same("proven saving status", est["savings_proven"].get("status"), "not_validated")
    same("potential saving status", est["savings_potential"].get("status"), "hypothesis")
    same("potential saving", est["savings_potential"].get("usd_window"), block["automatable_usd_hypothesis"])
    same("potential monthly saving", est["savings_potential"].get("usd_per_month"), None)

    problem = package["observed_problem"]
    citations = package["citations"]
    same("citations", problem["citations"], len(citations))
    same("event citations", problem["event_citations"], sum(1 for c in citations if c["role"] == "event"))
    same("validated event quotes", problem["validated_event_quotes"],
         sum(1 for c in citations if c["role"] == "event" and c["quote_status"] == "validated"))
    cases = package["reviewer_cases"]
    same("support status counts", problem["support_status_counts"],
         dict(sorted(Counter(c["support_status"] for c in cases).items())))
    same("exception types", problem["exception_types"],
         [{"exception_type": k, "cases": n} for k, n in sorted(Counter(c["exception_type"] for c in cases).items())])
    for case in cases:
        for check in case["volume_checks"]:
            if check["manual_value"] not in case["documented_issue"]:
                errors.append(f"{case['case_id']}: a reviewer volume is not in the reviewer text")
            same(f"{case['case_id']} volume value", check["manual_value_mmbtu"],
                 float(check["manual_value"].replace(",", "")))
    return errors


def validate_package(package: dict, ctx: Context) -> list[str]:
    opportunity_id = package.get("opportunity", {}).get("opportunity_id")
    opportunity = ctx.opportunities.get(opportunity_id)
    if opportunity is None:
        return [f"package for an opportunity not in opportunities.json: {opportunity_id}"]
    errors = []
    try:
        expected = pkg.build_package(opportunity, ctx.inputs)
    except (pkg.PackageError, KeyError) as error:
        return [f"{opportunity_id}: cannot rebuild the package: {error}"]
    if package != expected:
        errors.append(f"{opportunity_id}: package differs from a rebuild from the analysis outputs at "
                      f"{_first_difference(package, expected)}")
    if not all(r["passed"] for r in pkg.selection_rules(opportunity)):
        errors.append(f"{opportunity_id}: opportunity does not pass the selection threshold")
    errors += [f"{opportunity_id}: {e}" for e in _check_citations(package, opportunity, ctx)]
    errors += [f"{opportunity_id}: {e}" for e in _check_numbers(package, opportunity, ctx)]
    errors += [f"{opportunity_id}: {e}" for e in _privacy_errors(package, ctx.names, ctx)]
    ctx.counts["packages_checked"] += 1
    return errors


# --- artifacts -------------------------------------------------------------------


def check_template_text() -> list[str]:
    """Fixed text must hold no digit: every number in an artifact comes from the package."""
    return [f"template text '{k}' contains a digit" for k, v in render.TEXT.items() if _DIGIT.search(v)]


def forbidden_claims(text: str) -> list[str]:
    negations = set(ARTIFACT_CONFIG["negations"])
    found = []
    for sentence in _SENTENCE.findall(text):
        words = set(re.findall(r"[a-z]+", sentence.lower()))
        for pattern in ARTIFACT_CONFIG["forbidden_claims"]:
            if re.search(pattern, sentence, re.IGNORECASE) and not words & negations:
                found.append(sentence.strip())
    return found


def forbidden_claim_lines(text: str) -> list[tuple[int, int]]:
    """(line number, pattern index) of every sentence that claims a saving. No text."""
    found = []
    for number, line in enumerate(text.split("\n"), 1):
        for sentence in forbidden_claims(line):
            for index, pattern in enumerate(ARTIFACT_CONFIG["forbidden_claims"]):
                if re.search(pattern, sentence, re.IGNORECASE):
                    found.append((number, index))
    return sorted(set(found))


def validate_artifact(markdown: str, trace: dict, package: dict, ctx: Context) -> list[str]:
    artifact = trace.get("artifact") if trace.get("artifact") in render.ARTIFACT_FILES.values() else "unknown artifact"
    name = f"{package['opportunity']['opportunity_id']}/{artifact}"
    errors = []
    kind = trace.get("kind")
    if kind not in render.RENDERERS or trace.get("artifact") != render.ARTIFACT_FILES.get(kind):
        return [f"{name}: unknown artifact kind"]
    if kind not in package["selection"]["artifact_kinds"]:
        errors.append(f"{name}: kind {kind} is not configured for this opportunity")
    if trace.get("opportunity_id") != package["opportunity"]["opportunity_id"]:
        errors.append(f"{name}: trace names another opportunity")

    pieces = []
    for i, segment in enumerate(trace.get("segments", [])):
        try:
            text = render.segment_text(segment, package)
        except (render.RenderError, KeyError, TypeError) as error:
            # The error text can repeat a key or pointer from the trace; name its type only.
            errors.append(f"{name}: segment {i} is invalid ({type(error).__name__})")
            return errors
        if "v" in segment and segment["f"] == "quote" and not QUOTE_POINTER.match(segment["v"]):
            errors.append(f"{name}: segment {i} formats {segment['v']} as a quote")
        if "v" in segment and QUOTE_POINTER.match(segment["v"]) and segment["f"] != "quote":
            errors.append(f"{name}: segment {i} shows a quote outside a quote block")
        pieces.append((segment, text))
    ctx.counts["segments_checked"] += len(pieces)
    rebuilt = "".join(text for _, text in pieces)
    if rebuilt != markdown:
        errors.append(f"{name}: the artifact differs from its trace (text not read from the package or the template)")
        return errors

    # Positions of each segment, to find its line and the heading above it.
    offset, spans = 0, []
    for segment, text in pieces:
        spans.append((offset, offset + len(text), segment))
        offset += len(text)
    for start, end, segment in spans:
        if "v" not in segment:
            continue
        line_start = markdown.rfind("\n", 0, start) + 1
        line_end = markdown.find("\n", end)
        line = markdown[line_start:line_end if line_end >= 0 else len(markdown)]
        headings = [h for h in markdown[:line_start].split("\n") if h.startswith("#")]
        context = (line + " " + (headings[-1] if headings else "")).lower()
        if ESTIMATE_POINTER.search(segment["v"]) and "hypothes" not in context:
            errors.append(f"{name}: estimate {segment['v']} is not labelled as a hypothesis")
        if REVIEWER_POINTER.match(segment["v"]) and "reviewer" not in context:
            errors.append(f"{name}: reviewer text {segment['v']} is not labelled as a reviewer assertion")

    # Every digit lies inside a package value.
    value_spans = [(s, e) for s, e, seg in spans if "v" in seg]
    for m in _DIGIT.finditer(markdown):
        if not any(s <= m.start() < e for s, e in value_spans):
            errors.append(f"{name}: a digit at offset {m.start()} does not come from the package")
            break

    # Privacy: every line; only the exact Message-IDs of the package are masked.
    findings, _, lines = privacy.markdown_findings(markdown, privacy.artifact_message_ids([package]), ctx.names)
    ctx.counts["artifact_lines_privacy_checked"] += lines
    errors += [f"{name}: {f['where']} fails the privacy check: {f['rules']}" for f in findings]

    for number, pattern in forbidden_claim_lines(markdown):
        errors.append(f"{name}: line {number} claims a saving (forbidden pattern {pattern})")
    ctx.counts["artifacts_checked"] += 1
    return errors


def validate_all(packages: list[dict], artifacts: list[tuple[str, str, dict]], ctx: Context,
                 expected_ids: list[str] | None = None) -> dict:
    """``artifacts`` holds (opportunity_id, markdown, trace). Returns the report."""
    errors = check_analysis(ctx) + check_template_text()
    by_id = {}
    for package in packages:
        errors += validate_package(package, ctx)
        by_id[package["opportunity"]["opportunity_id"]] = package
    if expected_ids is not None and sorted(by_id) != sorted(expected_ids):
        errors.append(f"packages {sorted(by_id)} differ from the selected opportunities {sorted(expected_ids)}")
    seen = Counter()
    for opportunity_id, markdown, trace in artifacts:
        package = by_id.get(opportunity_id)
        if package is None:
            errors.append(f"artifact for {opportunity_id} has no evidence package")
            continue
        seen[opportunity_id] += 1
        errors += validate_artifact(markdown, trace, package, ctx)
    for opportunity_id, package in by_id.items():
        kinds = sorted(t["kind"] for oid, _, t in artifacts if oid == opportunity_id)
        if kinds != sorted(package["selection"]["artifact_kinds"]):
            errors.append(f"{opportunity_id}: artifacts {kinds} differ from the configured kinds")
    counts = dict(sorted(ctx.counts.items()))
    counts["raw_message_id_matches"] = ctx.sources.counts["raw_message_id_matches"]
    return {"status": "valid" if not errors else "rejected", "errors": errors, "checks": counts}
