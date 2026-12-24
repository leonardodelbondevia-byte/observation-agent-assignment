"""Artifacts as traced segments.

An artifact is a sequence of segments. Each one is either fixed template text,
named by its key in ``TEXT``, or a value read from the evidence package through
a JSON pointer and a named format. The trace records the sequence; the
artifact is the concatenation of the segments. The validator rebuilds the text
from the trace and the package and compares it with the artifact byte for byte,
so every number, quote, identifier and reviewer sentence in an artifact can be
followed to its place in the package.

Fixed text contains no digit, names no owner, sets no deadline and states no
existing policy (checked by the validator and the tests).
"""

from __future__ import annotations

from observation_agent.artifacts.config import SCHEMA_VERSION

ARTIFACT_FILES = {
    "sop": "sop.md",
    "checklist": "checklist.md",
    "email_template": "email_template.md",
    "reconciliation_template": "reconciliation_template.md",
}

TEXT = {
    "nl": "\n",
    "sep": ", ",
    "dot": " · ",
    "close": ")",
    "period": ".",
    "bullet": "- ",
    "check": "- [ ] ",
    "sub": "  - ",
    # Titles and header.
    "title_sop": "# Standard operating procedure (proposed draft): ",
    "title_checklist": "# Checklist (proposed draft): ",
    "title_email": "# Draft email template (proposed): ",
    "title_recon": "# Reconciliation template (proposed): ",
    "draft_notice": (
        "> Draft generated without a model from the evidence package of this opportunity. It is a proposal, not an "
        "existing procedure: it names no owner, sets no deadline and states no policy. Every hour and dollar figure "
        "is a hypothesis, and no saving has been validated in operation."
    ),
    "meta_opportunity": "- Opportunity: ",
    "meta_rank": ", rank ",
    "meta_tier": ", tier ",
    "meta_confidence": ", confidence ",
    "meta_evidence": "- Evidence base: ",
    "meta_incidents": " incidents across ",
    "meta_messages": " messages in ",
    "meta_threads": " threads and ",
    "meta_months": " active months, observed from ",
    "meta_to": " to ",
    "meta_mailbox": " in mailbox ",
    "meta_package": (
        "- Evidence package: `evidence_package.json` in this folder. Every figure, quote and reviewer sentence "
        "below is read from it."
    ),
    # Estimates.
    "h_estimates": "## Estimates (hypotheses)",
    "est_intro": (
        "Built from unvalidated effort minutes and a curated case sample, at a blended rate of "
    ),
    "est_intro_end": " USD per hour. They are not measured effort.",
    "est_head": "| Figure (hypothesis) | Low | Base | High |\n|---|---:|---:|---:|",
    "row_minutes": "| Minutes per incident",
    "row_window_minutes": "| Minutes over the observed window",
    "row_hours": "| Hours over the observed window",
    "row_usd": "| USD over the observed window",
    "row_auto_hours": "| Potentially automatable hours (upper bound)",
    "row_auto_usd": "| Potentially automatable USD (upper bound)",
    "cell": " | ",
    "row_end": " |",
    "est_monthly": "- Monthly figure: not computed (",
    "est_monthly_sep": "; ",
    "est_proven": "- Savings validated in operation: none.",
    "est_window": "- Window figures add up the documented incidents over the observed period; they are never "
                  "divided into months.",
    # Evidence.
    "h_evidence": "## Evidence",
    "evidence_intro": (
        "Every citation of this opportunity in `opportunities.json`. Each published quote was found verbatim in "
        "the raw message file and in the inventory at its offsets. In a quote marked as masked, meter, contract "
        "and deal numbers read [METER_ID], [CONTRACT_ID] or [BUSINESS_ID]: the check ran on the original text at "
        "the same offsets, which this copy does not show."
    ),
    "ev_case": " · case ",
    "ev_role": " · role ",
    "quote_own": "  Quote, from the sender's own text:",
    "quote_quoted": "  Quote, from a quoted or forwarded chain (written by an earlier sender):",
    "quote_open": "  > ",
    "quote_masked": "  Commercial identifiers masked in this copy; the original text at these offsets was checked.",
    "no_quote": "  No quote published (",
    # Assumptions and limitations.
    "h_assumptions": "## Assumptions",
    "h_limitations": "## Limitations",
    "h_unverified": "## Not verified",
    # Reviewer cases.
    "h_cases": "## Cases of this group (reviewer assertions and pipeline checks)",
    "cases_intro": (
        "The reviewer's summary of each case, with the result of the pipeline's checks of its meters, volumes and "
        "identifiers against the cited messages. The checks do not prove the process, the action or the outcome."
    ),
    "case_open": " (",
    "case_checks": ", checks: ",
    "case_issue": "  - Issue (reviewer assertion): ",
    "case_request": "  - Requested (reviewer assertion): ",
    "case_outcome": "  - Outcome (reviewer assertion, not machine-verified): ",
    "case_volume": "  - Volume check: reviewer value ",
    "case_volume_cmp": " MMBtu; comparison with the flows extracted from the sender's own text: ",
    "case_extracted": "; extracted ",
    "case_mmbtu_basis": " MMBtu (",
    "case_in": ") in ",
    "case_no_volume": "  - Volume check: no MMBtu volume in the reviewer text.",
    # Exception types.
    "h_types": "## Exception types in this group",
    "types_intro": "As assigned by the reviewer to the cases of this group:",
    "type_cases": " (cases: ",
    # SOP.
    "h_purpose": "## Purpose",
    "sop_purpose": (
        "A proposed procedure for one exception of this group, assembled from the handling activities in the effort "
        "assumptions and the reviewer tags of its cases. It is a starting point for review with the people who do "
        "the work."
    ),
    "h_when": "## When it applies",
    "sop_when": "When a message reports one of the exception types listed below.",
    "h_procedure": "## Procedure (proposed)",
    "step_head": "### ",
    "step_purpose": "- Purpose, from the effort assumptions: ",
    "step_tags": "- Reviewer tags mapped to this step (hypothesis): ",
    "step_minutes": "- Estimated minutes per incident (hypothesis): low ",
    "step_base": ", base ",
    "step_high": ", high ",
    "step_incidents": "- Incidents whose reviewer tags map to this step (hypothesis): ",
    "h_outcome": "## Recording the outcome",
    "sop_outcome": (
        "Record an outcome only with the message that confirms it, cited by path and Message-ID. None of the "
        "reviewer outcomes in this package was machine-verified."
    ),
    # Checklist.
    "h_before": "## Before acting",
    "chk_locate": "- [ ] Locate the message that reports the exception and record its path and Message-ID.",
    "chk_type": "- [ ] Identify the exception type. The cases of this group used: ",
    "chk_ids": "- [ ] Copy the meter, deal or contract number exactly as the message states it.",
    "step_dash": " — ",
    "h_closing": "## Closing",
    "chk_confirm": "- [ ] Cite the message that confirms the outcome, by path and Message-ID.",
    "chk_no_claim": "- [ ] Report no saving: the estimates in the evidence package are hypotheses.",
    # Email template.
    "h_use": "## How to use",
    "email_use": (
        "Fill every field in square brackets from the message that reports the exception. The template names no "
        "recipient and states no deadline; choose both before sending."
    ),
    "h_template": "## Template",
    "email_body": (
        "```text\n"
        "Subject: Flow outside deal or contract coverage: [meter number], [flow period]\n"
        "\n"
        "Hello [recipient],\n"
        "\n"
        "Flow was recorded at the meter below in a period that no deal or contract appears to cover:\n"
        "\n"
        "- Meter: [meter number]\n"
        "- Deal or contract: [number and effective period]\n"
        "- Flow period: [dates]\n"
        "- Volume: [MMBtu]\n"
        "- Source message: [path and Message-ID]\n"
        "\n"
        "Please confirm which action applies: [one of the requests listed below this template, or another].\n"
        "\n"
        "Regards,\n"
        "[sender]\n"
        "```"
    ),
    "h_requests": "## Requests made in the cited cases (reviewer assertions)",
    "requests_intro": "What the cited messages asked for, as summarized by the reviewer.",
    # Reconciliation template.
    "recon_use": (
        "Fill one table per meter and period. Every value needs the message it comes from; leave a field empty "
        "when no message states it."
    ),
    "recon_table": (
        "| Field | Value | Source message (path, Message-ID) |\n"
        "|---|---|---|\n"
        "| Meter | | |\n"
        "| Period | | |\n"
        "| Volume measured (MMBtu) | | |\n"
        "| Volume allocated or scheduled (MMBtu) | | |\n"
        "| Difference (MMBtu) | | |\n"
        "| Deal and contract in effect | | |\n"
        "| Counterparty | | |\n"
        "| Requested correction | | |\n"
        "| Message confirming the correction | | |"
    ),
}

SCENARIOS = ("low", "base", "high")


class RenderError(ValueError):
    """A pointer does not resolve, or a value does not fit its format."""


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fmt_text(v):
    if not isinstance(v, str) or not v:
        raise RenderError(f"expected non-empty text, got {type(v).__name__}")
    return v


def _fmt_int(v):
    if not isinstance(v, int) or isinstance(v, bool):
        raise RenderError(f"expected an integer, got {type(v).__name__}")
    return str(v)


def _fmt_dec2(v):
    if not _number(v):
        raise RenderError(f"expected a number, got {type(v).__name__}")
    return f"{v:.2f}"


def _fmt_usd(v):
    if not _number(v):
        raise RenderError(f"expected a number, got {type(v).__name__}")
    return f"{v:,.2f}"


def _fmt_volume(v):
    if not _number(v):
        raise RenderError(f"expected a number, got {type(v).__name__}")
    return f"{int(v):,}" if float(v).is_integer() else f"{v:,}"


FORMATS = {
    "text": _fmt_text,
    "code": lambda v: f"`{_fmt_text(v)}`",
    "words": lambda v: _fmt_text(v).replace("_", " "),
    "label": lambda v: _fmt_text(v).replace("_", " ").capitalize(),
    "quote": lambda v: _fmt_text(v).replace("\n", "\n" + TEXT["quote_open"]),
    "int": _fmt_int,
    "dec2": _fmt_dec2,
    "usd": _fmt_usd,
    "volume": _fmt_volume,
}


def resolve(document, pointer: str):
    """The value at a JSON pointer such as /citations/0/quote/text."""
    if not pointer.startswith("/"):
        raise RenderError(f"pointer must start with '/': {pointer}")
    node = document
    for part in pointer[1:].split("/"):
        if isinstance(node, list):
            if not part.isdigit() or int(part) >= len(node):
                raise RenderError(f"pointer does not resolve: {pointer}")
            node = node[int(part)]
        elif isinstance(node, dict):
            if part not in node:
                raise RenderError(f"pointer does not resolve: {pointer}")
            node = node[part]
        else:
            raise RenderError(f"pointer does not resolve: {pointer}")
    return node


def segment_text(segment: dict, package: dict) -> str:
    """The text of one trace segment. Raises RenderError or KeyError."""
    if set(segment) == {"t"}:
        return TEXT[segment["t"]]
    if set(segment) == {"v", "f"}:
        return FORMATS[segment["f"]](resolve(package, segment["v"]))
    raise RenderError(f"malformed segment: {segment}")


class Doc:
    def __init__(self, package: dict):
        self.package = package
        self.segments: list[dict] = []

    def t(self, *keys: str) -> "Doc":
        for key in keys:
            if key not in TEXT:
                raise RenderError(f"unknown template text: {key}")
            self.segments.append({"t": key})
        return self

    def v(self, pointer: str, fmt: str = "text") -> "Doc":
        segment = {"v": pointer, "f": fmt}
        segment_text(segment, self.package)  # fails early on a bad pointer or value
        self.segments.append(segment)
        return self

    def line(self, *keys: str) -> "Doc":
        return self.t(*keys, "nl")

    def blank(self) -> "Doc":
        return self.t("nl")

    def text(self) -> str:
        return "".join(segment_text(s, self.package) for s in self.segments)


# --- shared sections -------------------------------------------------------------


def _header(d: Doc, title: str) -> None:
    p = d.package
    d.t(title).v("/opportunity/name").t("nl").blank()
    d.line("draft_notice").blank()
    d.t("meta_opportunity").v("/opportunity/opportunity_id", "code").t("meta_rank").v("/opportunity/rank", "int")
    d.t("meta_tier").v("/opportunity/rank_tier", "code").t("meta_confidence").v("/opportunity/confidence/level")
    d.blank()
    d.t("meta_evidence").v("/observed_problem/incidents", "int").t("meta_incidents")
    d.v("/observed_problem/messages", "int").t("meta_messages").v("/observed_problem/threads", "int")
    d.t("meta_threads").v("/observed_problem/active_months", "int").t("meta_months")
    d.v("/observed_problem/observation_window/first_month").t("meta_to")
    d.v("/observed_problem/observation_window/last_month").t("meta_mailbox")
    for i, _ in enumerate(p["observed_problem"]["observation_window"]["mailboxes"]):
        if i:
            d.t("sep")
        d.v(f"/observed_problem/observation_window/mailboxes/{i}", "code")
    d.t("period", "nl")
    d.line("meta_package").blank()


def _estimates(d: Doc) -> None:
    d.line("h_estimates").blank()
    d.t("est_intro").v("/estimates/hourly_rate_usd", "int").line("est_intro_end").blank()
    d.line("est_head")
    rows = [
        ("row_minutes", "/estimates/per_incident_minutes_total", "int"),
        ("row_window_minutes", "/estimates/window_minutes_total", "int"),
        ("row_hours", "/estimates/window/total_hours", "dec2"),
        ("row_usd", "/estimates/window/total_usd", "usd"),
        ("row_auto_hours", "/estimates/window/automatable_hours_hypothesis", "dec2"),
        ("row_auto_usd", "/estimates/window/automatable_usd_hypothesis", "usd"),
    ]
    for label, pointer, fmt in rows:
        d.t(label)
        for s in SCENARIOS:
            d.t("cell").v(f"{pointer}/{s}", fmt)
        d.line("row_end")
    d.blank()
    d.t("est_monthly").v("/estimates/monthly_null_reason").t("est_monthly_sep")
    d.v("/estimates/monthly_rate_null_reason").t("close", "period", "nl")
    d.line("est_proven")
    d.line("est_window").blank()


def _evidence(d: Doc) -> None:
    d.line("h_evidence").blank()
    d.line("evidence_intro").blank()
    for i, c in enumerate(d.package["citations"]):
        base = f"/citations/{i}"
        d.t("bullet").v(f"{base}/path", "code").t("dot").v(f"{base}/message_id", "code")
        if c.get("case_id"):
            d.t("ev_case").v(f"{base}/case_id", "code")
        d.t("ev_role").v(f"{base}/role", "code").blank()
        if c.get("quote"):
            d.line("quote_quoted" if c["quote"]["in_quoted_text"] else "quote_own")
            if c["quote"].get("text_status") == "masked_commercial":
                d.line("quote_masked")
            d.t("quote_open").v(f"{base}/quote/text", "quote").blank()
        else:
            d.t("no_quote").v(f"{base}/quote_status", "code").t("close", "period", "nl")
    d.blank()


def _lists(d: Doc) -> None:
    for heading, key in (("h_assumptions", "assumptions"), ("h_limitations", "limitations"),
                         ("h_unverified", "unverified")):
        d.line(heading).blank()
        for i, _ in enumerate(d.package[key]):
            d.t("bullet").v(f"/{key}/{i}").blank()
        d.blank()


def _exception_types(d: Doc) -> None:
    d.line("h_types").blank()
    d.line("types_intro").blank()
    for i, _ in enumerate(d.package["observed_problem"]["exception_types"]):
        base = f"/observed_problem/exception_types/{i}"
        d.t("bullet").v(f"{base}/exception_type", "code").t("type_cases").v(f"{base}/cases", "int")
        d.t("close", "nl")
    d.blank()


def _cases(d: Doc, heading: str = "h_cases", intro: str = "cases_intro") -> None:
    d.line(heading).blank()
    d.line(intro).blank()
    for i, case in enumerate(d.package["reviewer_cases"]):
        base = f"/reviewer_cases/{i}"
        d.t("bullet").v(f"{base}/case_id", "code").t("case_open").v(f"{base}/exception_type", "code")
        d.t("case_checks").v(f"{base}/support_status", "code").t("close", "nl")
        d.t("case_issue").v(f"{base}/documented_issue").blank()
        d.t("case_request").v(f"{base}/requested_action").blank()
        d.t("case_outcome").v(f"{base}/outcome", "code").blank()
        if not case["volume_checks"]:
            d.line("case_no_volume")
        for j, check in enumerate(case["volume_checks"]):
            vb = f"{base}/volume_checks/{j}"
            d.t("case_volume").v(f"{vb}/manual_value").t("case_volume_cmp").v(f"{vb}/comparison", "code")
            for k, _ in enumerate(check["extracted"]):
                xb = f"{vb}/extracted/{k}"
                d.t("case_extracted").v(f"{xb}/total_volume_mmbtu", "volume").t("case_mmbtu_basis")
                d.v(f"{xb}/total_basis", "code").t("case_in").v(f"{xb}/path", "code")
            d.t("period", "nl")
    d.blank()


def _tags(d: Doc, activity_index: int, fmt: str = "code") -> None:
    tags = d.package["proposed_action"]["activities"][activity_index]["from_tags"]
    for k, _ in enumerate(tags):
        if k:
            d.t("sep")
        d.v(f"/proposed_action/activities/{activity_index}/from_tags/{k}", fmt)


def _tail(d: Doc) -> None:
    _estimates(d)
    _evidence(d)
    _lists(d)


# --- artifacts -------------------------------------------------------------------


def render_sop(package: dict) -> Doc:
    d = Doc(package)
    _header(d, "title_sop")
    d.line("h_purpose").blank().line("sop_purpose").blank()
    d.line("h_when").blank().line("sop_when").blank()
    _exception_types(d)
    d.line("h_procedure").blank()
    for i, _ in enumerate(package["proposed_action"]["activities"]):
        base = f"/proposed_action/activities/{i}"
        d.t("step_head").v(f"{base}/activity", "label").blank().blank()
        d.t("step_purpose").v(f"{base}/purpose").blank()
        d.t("step_tags")
        _tags(d, i)
        d.blank()
        d.t("step_minutes").v(f"{base}/minutes/low", "int").t("step_base").v(f"{base}/minutes/base", "int")
        d.t("step_high").v(f"{base}/minutes/high", "int").blank()
        d.t("step_incidents").v(f"{base}/automation_hypothesis_incidents", "int").blank().blank()
    _cases(d)
    d.line("h_outcome").blank().line("sop_outcome").blank()
    _tail(d)
    return d


def render_checklist(package: dict) -> Doc:
    d = Doc(package)
    _header(d, "title_checklist")
    d.line("h_before").blank()
    d.line("chk_locate")
    d.t("chk_type")
    for i, _ in enumerate(package["observed_problem"]["exception_types"]):
        if i:
            d.t("sep")
        d.v(f"/observed_problem/exception_types/{i}/exception_type", "code")
    d.t("period", "nl")
    d.line("chk_ids").blank()
    for i, activity in enumerate(package["proposed_action"]["activities"]):
        base = f"/proposed_action/activities/{i}"
        d.t("step_head").v(f"{base}/activity", "label").t("step_dash").v(f"{base}/purpose").blank().blank()
        for k, _ in enumerate(activity["from_tags"]):
            d.t("check").v(f"{base}/from_tags/{k}", "words").blank()
        d.blank()
    d.line("h_closing").blank()
    d.line("chk_confirm").line("chk_no_claim").blank()
    _tail(d)
    return d


def render_email_template(package: dict) -> Doc:
    d = Doc(package)
    _header(d, "title_email")
    d.line("h_use").blank().line("email_use").blank()
    d.line("h_template").blank().line("email_body").blank()
    _cases(d, "h_requests", "requests_intro")
    _exception_types(d)
    _tail(d)
    return d


def render_reconciliation_template(package: dict) -> Doc:
    d = Doc(package)
    _header(d, "title_recon")
    d.line("h_use").blank().line("recon_use").blank()
    d.line("h_template").blank().line("recon_table").blank()
    _cases(d)
    _exception_types(d)
    _tail(d)
    return d


RENDERERS = {
    "sop": render_sop,
    "checklist": render_checklist,
    "email_template": render_email_template,
    "reconciliation_template": render_reconciliation_template,
}


def render(kind: str, package: dict) -> tuple[str, dict]:
    """(markdown, trace) of one artifact."""
    doc = RENDERERS[kind](package)
    trace = {
        "schema_version": SCHEMA_VERSION,
        "artifact": ARTIFACT_FILES[kind],
        "kind": kind,
        "opportunity_id": package["opportunity"]["opportunity_id"],
        "package": "evidence_package.json",
        "segments": doc.segments,
    }
    return doc.text(), trace
