"""Consolidated, ranked automation opportunities.

Two sources become one list:

- each group of reviewer cases (data/manual/) is one ``exception_handling``
  opportunity, and each of its cases with a resolved event citation is one
  incident;
- recurring process candidates that pass a fixed filter become
  ``recurring_process`` opportunities. No effort assumption applies to them,
  so they are never quantified.

Every figure is a hypothesis built from ``effort_assumptions.csv``. Effort is
quantified over the observed window (the incidents the archive documents);
a monthly figure is computed only when a configurable heuristic frequency rule
passes. Proven savings are always null: nothing here has been validated in
operation.

Every published citation is checked against the raw file in ``corpus/``: the
Message-ID header must match and every quote must appear in the file. The
inventory is checked as well. A privacy check (partial protection, not
anonymization) withholds quotes that may name a person, and a final gate stops
the run if any other published text trips it.
"""

from __future__ import annotations

import hashlib
import quopri
import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from observation_agent import commercial_ids
from observation_agent.corpus_paths import CorpusPathError, MailboxMap
from observation_agent.privacy_guard import NO_MAILBOXES, Guard

SCHEMA_VERSION = 1
SCENARIOS = ("low", "base", "high")
ACTIVITIES = ("triage", "validation", "request_preparation", "follow_up")

OPPORTUNITY_CONFIG = {
    "hourly_rate_usd": 85,
    "rounding": (
        "exact Decimal arithmetic; hours and dollars rounded once, at output, to 2 places with ROUND_HALF_UP; "
        "dollars come from exact hours, so displayed hours x 85 can differ from displayed dollars by a few cents; "
        "totals are rounded sums of exact values"
    ),
    "frequency_rule": {
        "kind": "heuristic",
        "min_incidents": 6,
        "min_active_months": 6,
        "max_single_month_share": 0.5,
        "rationale": {
            "kind": "configurable rules of thumb, not statistical criteria; change them here without touching the logic",
            "min_incidents": "fewer incidents give no stable average",
            "min_active_months": "a monthly rate needs incidents spread over time",
            "max_single_month_share": "a single burst is not a rate",
        },
    },
    "effort_source": "data/manual/effort_assumptions.csv (every row estimate_type 'hypothesis')",
    "automation_mapping": {
        "status": "hypothesis",
        "limitation": (
            "a reviewer tag such as 'detect_missing_deal' marks an activity as a candidate for automation; "
            "the tag prefix does not prove that the activity can be automated, and no automation rate is applied, "
            "so automatable effort is an upper bound"
        ),
        "prefix_to_activity": {
            "extract": "triage", "detect": "triage", "classify": "triage", "flag": "triage",
            "consolidate": "triage", "maintain": "triage",
            "validate": "validation", "compare": "validation", "match": "validation", "reconcile": "validation",
            "prepare": "request_preparation",
            "track": "follow_up", "monitor": "follow_up", "verify": "follow_up", "coordinate": "follow_up",
        },
    },
    "candidate_filter": {
        "kinds": ["recurring_subject_template", "repeated_body_template"],
        "min_confidence": "medium",
        "operational_terms": ["actuals", "capacity", "deal", "est", "meter", "nom", "nomination", "report", "schedule"],
        "merge": "candidates with the same label become one opportunity",
        "excluded": "excluded candidates are listed by candidate_id and reason only; their labels are not published",
        "effort": "no effort assumption applies to recurring processes, so they are never quantified",
    },
    "quote_selection": {
        "max_chars": 200,
        "order": "own text before quoted text; a statement (3+ words) before an identifier; longest first",
        "trim": "surrounding whitespace is removed; offsets are adjusted",
        "raw_check": "the quote must appear in the raw file read as text, or after quoted-printable decoding",
        "candidate_quotes": "the subject header of the cited message, if it passes every check",
    },
    "privacy": {
        "protection": "partial",
        "statement": (
            "an automatic check, not anonymization: it cannot catch people named only in bodies, nicknames, "
            "lone surnames or spellings that differ from the headers; quotes it flags are withheld"
        ),
        "name_sources": [
            "X-From, X-To, X-cc and X-bcc display names in the raw files (Lotus 'Name/OU' forms included)",
            "first.last local parts of every sender and recipient address",
        ],
        "block_rules": ["email_address", "phone_number", "attested_name_pair"],
        "review_rules": ["name_like_pair", "first_name_token"],
        "exempt": "month and weekday names; tokens in non_person_tokens",
        "non_person_tokens": {
            "sitara": "deal capture system named in the corpus",
            "unify": "scheduling system named in the corpus",
        },
        "withheld_manually": [],
        "participants": "role, mailbox-owner flag and domain only; a domain with fewer than 2 addresses is 'other_domain'",
    },
}

SCOPE_STATEMENT = (
    "Every hour and dollar figure is a hypothesis built from unvalidated effort assumptions and a curated case "
    "sample. Automatable effort is an upper bound, not a realized saving. No proven saving is reported. Monthly "
    "figures appear only where the heuristic frequency rule passes."
)

UNIT_DEFINITION = "one reviewer case with at least one resolved event citation, dated by its earliest event message"
UNIT_CAVEAT = (
    "a definition over the curated sample; it does not establish that each case is an independent operational incident"
)
OCCURRENCE_DEFINITION = "one thread of the candidate, dated by its first message"
# Citation roles from cases.py, published as they are. Anything else (a role
# added later in cases.py) is published as "unresolved" rather than guessed.
CITATION_ROLES = ("event", "restatement", "no_claim_evidence")

_MONTH_WORDS = frozenset(
    "jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august "
    "september october november december mon tue wed thu fri sat sun monday tuesday wednesday thursday "
    "friday saturday sunday".split()
)
_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]+")
_EMAIL = re.compile(r"[\w.'+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-.]\d{4}\b")
_NAME_HEADER = re.compile(r"^(X-From|X-To|X-cc|X-bcc):(.*)$", re.MULTILINE | re.IGNORECASE)
_HEADER_END = re.compile(r"\r?\n\r?\n")
_MESSAGE_ID = re.compile(r"^Message-ID:\s*(\S+)", re.MULTILINE | re.IGNORECASE)
_CENT = Decimal("0.01")
_RATIO = Decimal("0.0001")


class OpportunityError(RuntimeError):
    """A citation, quote or published text failed a check. Nothing is written."""


# --- arithmetic --------------------------------------------------------------


def round2(value: Decimal) -> float:
    return float(value.quantize(_CENT, ROUND_HALF_UP))


def ratio(value: Decimal) -> float:
    return float(value.quantize(_RATIO, ROUND_HALF_UP))


def hours_and_usd(minutes: dict[str, int], months: int = 1) -> tuple[dict, dict]:
    """Exact hours and dollars per scenario. ``months`` > 1 turns window
    minutes into a monthly average."""
    rate = Decimal(OPPORTUNITY_CONFIG["hourly_rate_usd"])
    hours = {s: Decimal(minutes[s]) / 60 / months for s in SCENARIOS}
    return hours, {s: hours[s] * rate for s in SCENARIOS}


def money_block(total_minutes: dict, automatable_minutes: dict, months: int = 1) -> tuple[dict, dict]:
    """The published block (rounded) and the exact values behind it."""
    total_h, total_usd = hours_and_usd(total_minutes, months)
    auto_h, auto_usd = hours_and_usd(automatable_minutes, months)
    exact = {
        "total_hours": total_h,
        "total_usd": total_usd,
        "automatable_hours_hypothesis": auto_h,
        "automatable_usd_hypothesis": auto_usd,
    }
    return {key: {s: round2(v[s]) for s in SCENARIOS} for key, v in exact.items()}, exact


def sum_blocks(exact_blocks: list[dict]) -> dict | None:
    if not exact_blocks:
        return None
    return {
        key: {s: round2(sum((b[key][s] for b in exact_blocks), Decimal(0))) for s in SCENARIOS}
        for key in exact_blocks[0]
    }


# --- frequency ---------------------------------------------------------------


def month_span(first: str, last: str) -> int:
    y0, m0 = map(int, first.split("-"))
    y1, m1 = map(int, last.split("-"))
    return (y1 - y0) * 12 + (m1 - m0) + 1


def evaluate_frequency(months_of_units: list[str], window_months: int, rule: dict | None = None) -> dict:
    """Apply the heuristic rule to one month per incident (or occurrence)."""
    rule = rule or OPPORTUNITY_CONFIG["frequency_rule"]
    n = len(months_of_units)
    by_month = dict(sorted(Counter(months_of_units).items()))
    share = Decimal(max(by_month.values())) / n if n else Decimal(0)
    limit = Decimal(str(rule["max_single_month_share"]))
    results = [
        {"rule": "min_incidents", "threshold": rule["min_incidents"], "observed": n, "passed": n >= rule["min_incidents"]},
        {"rule": "min_active_months", "threshold": rule["min_active_months"], "observed": len(by_month),
         "passed": len(by_month) >= rule["min_active_months"]},
        {"rule": "max_single_month_share", "threshold": rule["max_single_month_share"], "observed": ratio(share),
         "passed": n > 0 and share <= limit},
    ]
    reasons = []
    if not results[0]["passed"]:
        reasons.append(f"{n} incidents < {rule['min_incidents']}")
    if not results[1]["passed"]:
        reasons.append(f"{len(by_month)} active months < {rule['min_active_months']}")
    if n and not results[2]["passed"]:
        top = max(by_month, key=lambda m: (by_month[m], m))
        reasons.append(f"{round2(share * 100)}% of incidents fall in {top} (> {round2(limit * 100)}%)")
    sufficient = all(r["passed"] for r in results)
    return {
        "incidents_by_month": by_month,
        "active_months": len(by_month),
        "max_single_month_share": ratio(share),
        "rule_results": results,
        "monthly_rate": ratio(Decimal(n) / window_months) if sufficient else None,
        "monthly_rate_status": "sufficient" if sufficient else "insufficient",
        "monthly_rate_null_reason": None if sufficient else "; ".join(reasons),
    }


def observation_window(mailboxes: set[str], messages: list[dict]) -> dict:
    months = sorted(m["when"][:7] for m in messages if m["mailbox"] in mailboxes and m.get("when"))
    if not months:
        return {"mailboxes": sorted(mailboxes), "first_month": None, "last_month": None, "months": 0}
    return {"mailboxes": sorted(mailboxes), "first_month": months[0], "last_month": months[-1],
            "months": month_span(months[0], months[-1])}


# --- automation hypothesis ---------------------------------------------------


def map_tags(tags: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Activities a reviewer's tags point to (hypothesis), and tags with no mapping."""
    prefixes = OPPORTUNITY_CONFIG["automation_mapping"]["prefix_to_activity"]
    mapped: dict[str, list[str]] = defaultdict(list)
    unmapped = []
    for tag in tags:
        activity = prefixes.get(tag.split("_", 1)[0])
        if activity:
            mapped[activity].append(tag)
        else:
            unmapped.append(tag)
    return dict(mapped), unmapped


# --- privacy (partial protection) --------------------------------------------


def _add_display_name(display: str, names: dict[str, set]) -> None:
    text = display.split("<", 1)[0].strip().strip('"').strip()
    if "/" in text:
        text = text.split("/", 1)[0]
    if not text or "@" in text:
        return
    if "," in text:
        last, _, first = text.partition(",")
        text = f"{first} {last}"
    tokens = [t for t in _WORD.findall(text.lower()) if len(t) > 1]
    if len(tokens) >= 2:
        names["firsts"].add(tokens[0])
        names["lasts"].add(tokens[-1])
        names["pairs"].add((tokens[0], tokens[-1]))


def _add_address(address: str, names: dict[str, set]) -> None:
    parts = [p for p in re.split(r"[._]+", address.split("@", 1)[0].lower()) if len(p) > 1 and p.isalpha()]
    if len(parts) >= 2:
        names["firsts"].add(parts[0])
        names["lasts"].add(parts[-1])
        names["pairs"].add((parts[0], parts[-1]))


def raw_header(raw: bytes) -> str:
    head = _HEADER_END.split(raw.decode("utf-8", "replace"), maxsplit=1)[0]
    return re.sub(r"\r?\n[ \t]+", " ", head)


def name_dictionary(raw_headers: list[str], records: list[dict]) -> dict[str, set]:
    """Personal names seen in sender and recipient headers and addresses."""
    names: dict[str, set] = {"firsts": set(), "lasts": set(), "pairs": set()}
    for head in raw_headers:
        for _, value in _NAME_HEADER.findall(head):
            # Several readings of the same header, so that "Last, First <dn>",
            # Exchange lists ("A, B </O=..>, C, D </O=..>"), Lotus "Name/OU@OU"
            # lists and plain comma lists all yield their names. Extra pairs
            # only make the check more conservative.
            pieces = [value]
            pieces += re.split(r">\s*[,;]", value)
            pieces += re.split(r",(?![^<]*>)(?=\s*[A-Z\"'])|;", value)
            pieces += re.split(r"[,;]", value)
            pieces += re.findall(r"([^,<>]+?)\s*<", value)
            for piece in pieces:
                _add_display_name(piece, names)
    for record in records:
        for address in record.get("from", []) + record.get("to", []) + record.get("cc", []):
            if "@" in address:
                _add_address(address, names)
    return names


def guard_findings(text: str, names: dict) -> list[str]:
    """Original mailbox names and reviewed terms (privacy_guard). Rule names only."""
    return (names.get("guard") or NO_MAILBOXES).findings(text)


def privacy_findings(text: str, names: dict[str, set]) -> tuple[list[str], list[str]]:
    """(block, review) findings. Either list non-empty means: do not publish."""
    exempt = set(OPPORTUNITY_CONFIG["privacy"]["non_person_tokens"]) | _MONTH_WORDS
    block, review = guard_findings(text, names), []
    if _EMAIL.search(text):
        block.append("email_address")
    if _PHONE.search(text):
        block.append("phone_number")
    words = [(m.group(), m.start()) for m in _WORD.finditer(text)]
    low = [w.lower() for w, _ in words]
    for i in range(len(words) - 1):
        a, b = low[i], low[i + 1]
        if (a, b) in names["pairs"] or (b, a) in names["pairs"]:
            block.append(f"attested_name_pair: {words[i][0]} {words[i + 1][0]}")
        elif (words[i][0][0].isupper() and words[i + 1][0][0].isupper() and a in names["firsts"]
              and b in names["lasts"] and a not in exempt and b not in exempt):
            review.append(f"name_like_pair: {words[i][0]} {words[i + 1][0]}")
    for i, (word, pos) in enumerate(words):
        before = text[:pos]
        sentence_start = not before.strip() or re.search(r"[.!?;:]\s*$", before)
        if (word[0].isupper() and not word.isupper() and low[i] in names["firsts"]
                and low[i] not in exempt and not sentence_start):
            review.append(f"first_name_token: {word}")
    return block, review


# --- source checks -----------------------------------------------------------


class Sources:
    """Raw corpus files and inventory records, with counters for every check."""

    def __init__(self, corpus_dir: Path, records: list[dict]):
        self.corpus_dir = corpus_dir
        self.records = {r["path"]: r for r in records}
        self._raw: dict[str, bytes] = {}
        self._mailboxes: MailboxMap | None = None
        self.counts = Counter()

    def file(self, path: str) -> Path | None:
        """The raw file for a public path, or None if the path is not a public corpus path."""
        try:
            if self._mailboxes is None:
                self._mailboxes = MailboxMap.from_corpus(self.corpus_dir)
            return self._mailboxes.real_file(self.corpus_dir, path)
        except CorpusPathError:
            return None

    def original_mailbox_ids(self) -> frozenset[str]:
        """Original corpus directory names, in memory only, for the publication guard."""
        try:
            if self._mailboxes is None:
                self._mailboxes = MailboxMap.from_corpus(self.corpus_dir)
        except CorpusPathError as exc:
            raise OpportunityError(str(exc)) from None
        return self._mailboxes.original_ids()

    def raw(self, path: str) -> bytes:
        if path not in self._raw:
            file = self.file(path)
            if file is None:
                # Not echoed: a path that is not public may carry an original mailbox name.
                raise OpportunityError("cited path is not a public corpus path")
            if not file.is_file():
                raise OpportunityError(f"cited file not found in corpus: {path}")
            self._raw[path] = file.read_bytes()
        return self._raw[path]

    def check_message_id(self, path: str, message_id: str) -> str:
        found = _MESSAGE_ID.search(raw_header(self.raw(path)))
        if not found or found.group(1) != message_id:
            raise OpportunityError(f"Message-ID in {path} does not match {message_id}")
        record = self.records.get(path)
        if record is None or record.get("message_id") != message_id:
            raise OpportunityError(f"inventory Message-ID for {path} does not match {message_id}")
        self.counts["citations_checked"] += 1
        self.counts["raw_message_id_matches"] += 1
        return "match"

    def raw_quote_check(self, path: str, text: str) -> str | None:
        raw = self.raw(path)
        if text in raw.decode("utf-8", "replace").replace("\r\n", "\n"):
            return "literal"
        decoded = quopri.decodestring(raw).decode("utf-8", "replace").replace("\r\n", "\n")
        if text in decoded:
            return "quoted_printable_decoded"
        return None

    def inventory_quote_check(self, path: str, field: str, start: int, end: int, text: str) -> bool:
        return (self.records.get(path, {}).get(field) or "")[start:end] == text

    def original_quote(self, path: str, quote: dict) -> str | None:
        """The validated original of a published quote, read from the inventory at
        its offsets: the quote itself, or, for a quote whose commercial identifiers
        are masked, the text it was masked from. None if the published text does
        not follow from the inventory. Held in memory only, never published."""
        field_text = self.records.get(path, {}).get(quote["field"]) or ""
        return commercial_ids.original_span(field_text, quote)


def _manually_withheld(path: str, field: str, start: int, end: int) -> bool:
    return any(
        w["path"] == path and w["field"] == field and w["start"] == start and w["end"] == end
        for w in OPPORTUNITY_CONFIG["privacy"]["withheld_manually"]
    )


def make_quote(sources: Sources, names: dict, path: str, field: str, start: int, end: int, text: str,
               in_quoted_text: bool) -> tuple[dict | None, str]:
    """A published quote, or None and the reason it is not published."""
    lead = len(text) - len(text.lstrip())
    trail = len(text) - len(text.rstrip())
    start, end, text = start + lead, end - trail, text.strip()
    if not text or len(text) > OPPORTUNITY_CONFIG["quote_selection"]["max_chars"] or not _WORD.search(text):
        return None, "none_available"
    if _manually_withheld(path, field, start, end):
        return None, "withheld_privacy"
    block, review = privacy_findings(text, names)
    if block or review:
        return None, "withheld_privacy"
    if not sources.inventory_quote_check(path, field, start, end, text):
        raise OpportunityError(f"quote does not match the inventory: {path} {field} {start}:{end}")
    sources.counts["inventory_checks"] += 1
    raw = sources.raw_quote_check(path, text)
    if raw is None:
        sources.counts["quotes_failed_raw_check"] += 1
        return None, "none_available"
    sources.counts["raw_quote_literal" if raw == "literal" else "raw_quote_qp_decoded"] += 1
    kind = "statement" if len(_WORD.findall(text)) >= 3 else "identifier"
    return {"text": text, "quote_kind": kind, "field": field, "start": start, "end": end,
            "in_quoted_text": in_quoted_text, "raw_check": raw, "inventory_check": "match"}, "validated"


def best_quote(sources: Sources, names: dict, path: str, spans: list[dict]) -> tuple[dict | None, str]:
    """First publishable quote among a message's validated spans."""
    order = sorted(
        {(s.get("in_quoted_text", False), len(_WORD.findall(s["text"].strip())) < 3, s["field"] != "own_text",
          -len(s["text"].strip()), s["start"], s["end"], s["field"], s["text"]) for s in spans}
    )
    statuses = []
    for quoted, _, _, _, start, end, field, text in order:
        quote, status = make_quote(sources, names, path, field, start, end, text, quoted)
        if quote:
            return quote, status
        statuses.append(status)
    if "withheld_privacy" in statuses:
        sources.counts["quotes_withheld_privacy"] += 1
        return None, "withheld_privacy"
    return None, "none_available"


# --- participants ------------------------------------------------------------


def participant_roles(paths: list[str], by_path: dict[str, dict], anchors: set[str],
                      addresses_by_domain: dict[str, set]) -> list[dict]:
    counts = Counter()
    for path in paths:
        message = by_path[path]
        for role, addresses in (("sender", message["from"]), ("recipient", message["to"] + message["cc"])):
            for address in addresses:
                domain = address.split("@", 1)[1].lower() if "@" in address else "unknown"
                if len(addresses_by_domain.get(domain, ())) < 2:
                    domain = "other_domain"
                counts[(role, address in anchors, domain)] += 1
    return [{"role": r, "mailbox_owner": o, "domain": d, "appearances": n} for (r, o, d), n in sorted(counts.items())]


# --- builders ----------------------------------------------------------------


def opportunity_id(key: str) -> str:
    return "op-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _effort_table(effort_rows: list[dict]) -> dict[str, dict[str, int]]:
    return {row["activity"]: {s: int(row[f"{s}_minutes"]) for s in SCENARIOS} for row in effort_rows}


def _humanize(key: str) -> str:
    return key.replace("_", " ").capitalize()


GROUP_ASSUMPTIONS = [
    "each case with a resolved event citation is one incident",
    "every incident needs all four handling activities in effort_assumptions.csv",
    "minutes per activity are the hypothesis values in effort_assumptions.csv",
    "85 USD per hour, blended",
]
GROUP_LIMITATIONS = [
    "the cases are a reviewer's curated sample, so counts are a lower bound of documented incidents, not a full count",
    UNIT_CAVEAT,
    "window figures add up the documented incidents; they are not a monthly rate",
    "the tag-to-activity mapping is a hypothesis: a tag prefix does not prove an activity can be automated",
    "automatable effort is an upper bound; no automation or realization rate is applied",
]
GROUP_UNVERIFIED = [
    "actual handling time per incident",
    "whether the requested actions and approvals happened",
    "the share of the work that automation would remove",
    "how many similar incidents the archive holds outside the curated sample",
]
CANDIDATE_LIMITATIONS = [
    "a recurring subject or body is a pattern, not a confirmed process; its purpose is not established",
    "no effort assumption applies, so no hours or dollars are computed",
    "occurrences are threads in this archive, which may hold only part of the traffic",
]
CANDIDATE_UNVERIFIED = ["who performs the work", "how long each occurrence takes", "whether the work can be automated"]


def build_group_opportunities(case_list, case_links, manual, by_path, messages, sources, names, anchors,
                              addresses_by_domain, rule=None) -> list[dict]:
    effort = _effort_table(manual.get("effort", []))
    rows = {r["case_id"]: r for r in manual.get("evidence", [])}
    spans_by = defaultdict(list)
    for link in case_links:
        if link.get("is_evidence"):
            for ev in link.get("evidence", []):
                if "text" in ev:
                    spans_by[(link["case_id"], ev["path"])].append(ev)
    groups = defaultdict(list)
    for case in case_list:
        groups[case["primary_group"]].append(case)

    result = []
    for group in sorted(groups):
        cases = sorted(groups[group], key=lambda c: c["case_id"])
        incident_months, evidence, paths, threads, exception_types = [], [], set(), set(), set()
        act_incidents = {a: 0 for a in ACTIVITIES}
        from_tags = {a: set() for a in ACTIVITIES}
        unmapped: set[str] = set()
        automatable = {s: 0 for s in SCENARIOS}
        incident_threads = set()
        units = []
        for case in cases:
            row = rows.get(case["case_id"], {})
            exception_types.add(row.get("exception_type") or case["manual"].get("exception_type", ""))
            resolved = [c for c in case["citations"] if c.get("resolved")]
            events = [c for c in resolved if c.get("role") == "event"]
            for c in resolved:
                paths.add(c["path"])
                threads.add(by_path[c["path"]]["thread_id"])
            if events:
                dated = [by_path[c["path"]]["when"] for c in events if by_path[c["path"]].get("when")]
                if not dated:
                    raise OpportunityError(f"case {case['case_id']}: no event message has a usable date")
                incident_months.append(min(dated)[:7])
                units.append({"unit_id": case["case_id"], "month": min(dated)[:7],
                              "messages": [{"path": c["path"], "message_id": c["message_id"]}
                                           for c in sorted(events, key=lambda c: c["path"])]})
                incident_threads.update(by_path[c["path"]]["thread_id"] for c in events)
                tags = [t.strip() for t in (row.get("automation_potential") or "").split(";") if t.strip()]
                mapped, missing = map_tags(tags)
                unmapped.update(missing)
                for activity, its_tags in mapped.items():
                    if activity not in effort:
                        unmapped.update(its_tags)
                        continue
                    act_incidents[activity] += 1
                    from_tags[activity].update(its_tags)
                    for s in SCENARIOS:
                        automatable[s] += effort[activity][s]
            for c in sorted(resolved, key=lambda c: c["path"]):
                # The role cases.py gave the citation, unchanged: event, restatement or
                # no_claim_evidence (resolved, but none of the case's claims is in it).
                role = c.get("role") if c.get("role") in CITATION_ROLES else "unresolved"
                quote, status = best_quote(sources, names, c["path"], spans_by.get((case["case_id"], c["path"]), []))
                evidence.append({
                    "path": c["path"], "message_id": c["message_id"], "case_id": case["case_id"], "candidate_id": None,
                    "role": role,
                    "raw_message_id_check": sources.check_message_id(c["path"], c["message_id"]),
                    "quote": quote, "quote_status": status,
                })

        window = observation_window({by_path[p]["mailbox"] for p in paths}, messages)
        n = len(incident_months)
        freq = evaluate_frequency(incident_months, window["months"], rule) if n else evaluate_frequency([], 1, rule)
        has_effort = bool(effort) and all(a in effort for a in ACTIVITIES)
        per_incident = {s: sum(effort[a][s] for a in ACTIVITIES) for s in SCENARIOS} if has_effort else None
        window_block = monthly_block = exact_window = exact_month = None
        if has_effort and n:
            total = {s: n * per_incident[s] for s in SCENARIOS}
            window_block, exact_window = money_block(total, automatable)
            if freq["monthly_rate_status"] == "sufficient":
                monthly_block, exact_month = money_block(total, automatable, window["months"])
        supported = sum(1 for c in cases if c.get("support_status") == "supported")
        confidence_reasons = ["incidents come from a curated sample, not a full count",
                              "effort minutes are unvalidated hypotheses"]
        if freq["monthly_rate_status"] == "insufficient":
            confidence_reasons.insert(1, "monthly frequency rule not met")
        result.append({
            "opportunity_id": opportunity_id(f"case_group:{group}"),
            "rank": 0,
            "rank_tier": ("quantified_monthly" if monthly_block else "quantified_window_only" if window_block
                          else "unquantified"),
            "rank_reasons": [],
            "name": _humanize(group),
            "description": (f"{len(cases)} reviewer cases grouped as '{group}'. Exception types: "
                            + ", ".join(sorted(t for t in exception_types if t)) + "."),
            "category": "exception_handling",
            "source": {"kind": "case_group", "key": group, "case_ids": [c["case_id"] for c in cases], "candidate_ids": []},
            "confidence": {"level": "low", "reasons": confidence_reasons},
            "frequency": {
                "unit": "incident", "unit_definition": UNIT_DEFINITION, "unit_caveat": UNIT_CAVEAT,
                "messages": len(paths), "threads": len(threads), "incidents": n,
                "active_months": freq["active_months"], "incidents_by_month": freq["incidents_by_month"],
                "max_single_month_share": freq["max_single_month_share"], "observation_window": window,
                "basis": "curated_sample_lower_bound", "rule_results": freq["rule_results"],
                "monthly_rate": freq["monthly_rate"], "monthly_rate_status": freq["monthly_rate_status"],
                "monthly_rate_null_reason": freq["monthly_rate_null_reason"],
                "units": sorted(units, key=lambda u: (u["month"], u["unit_id"])),
            },
            "effort": {
                "status": "estimated" if has_effort else "no_applicable_assumption",
                "per_incident_minutes_total": per_incident,
                "activities": [
                    {"activity": a, "minutes": effort[a], "estimate_type": "hypothesis",
                     "automation_hypothesis_incidents": act_incidents[a], "from_tags": sorted(from_tags[a])}
                    for a in ACTIVITIES if a in effort
                ],
                "automatable_minutes_hypothesis": automatable if has_effort else None,
                "unmapped_tags": sorted(unmapped),
                "window": window_block,
                "monthly": monthly_block,
                "monthly_null_reason": None if monthly_block else (
                    "frequency insufficient; no monthly value is computed" if has_effort
                    else "no applicable effort assumption"),
            },
            "savings": {
                "potential": {
                    "status": "hypothesis" if window_block else "not_computable",
                    "basis": "automatable effort; upper bound; no automation or realization rate applied",
                    "usd_per_month": monthly_block["automatable_usd_hypothesis"] if monthly_block else None,
                    "usd_window": window_block["automatable_usd_hypothesis"] if window_block else None,
                },
                "proven": {"status": "not_validated", "usd_per_month": None},
            },
            "participants": participant_roles(sorted(paths), by_path, anchors, addresses_by_domain),
            "evidence": evidence,
            "shared_evidence": [],
            "overlap": [],
            "assumptions": GROUP_ASSUMPTIONS,
            "limitations": GROUP_LIMITATIONS,
            "unverified": GROUP_UNVERIFIED,
            "_exact_window": exact_window,
            "_exact_month": exact_month,
            "_supported": supported,
            "_threads": incident_threads,
        })
    return result


def select_candidates(candidates: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """Candidates that become opportunities (grouped by label), and the rest with a reason."""
    conf = OPPORTUNITY_CONFIG["candidate_filter"]
    rank = {"high": 0, "medium": 1, "low": 2}
    terms = set(conf["operational_terms"])
    chosen: dict[str, list[dict]] = defaultdict(list)
    excluded = []
    for c in sorted(candidates, key=lambda c: c["candidate_id"]):
        words = set(re.findall(r"[a-z]+", c["label"].lower()))
        if c["kind"] not in conf["kinds"]:
            reason = f"kind '{c['kind']}' is not used for opportunities"
        elif rank[c["confidence"]] > rank[conf["min_confidence"]]:
            reason = f"confidence '{c['confidence']}' is below '{conf['min_confidence']}'"
        elif not words & terms:
            reason = "label has no operational term"
        else:
            chosen[c["label"]].append(c)
            continue
        excluded.append({"candidate_id": c["candidate_id"], "reason": reason})
    return dict(chosen), excluded


def build_candidate_opportunities(chosen, threads_by_id, by_path, messages, sources, names, anchors,
                                  addresses_by_domain, rule=None) -> list[dict]:
    result = []
    for label in sorted(chosen):
        group = sorted(chosen[label], key=lambda c: c["candidate_id"])
        thread_ids = sorted({t for c in group for t in c["thread_ids"]})
        refs = {}
        for c in group:
            for ev in c["evidence"]:
                refs.setdefault(ev["path"], (ev["message_id"], c["candidate_id"]))
        evidence = []
        for path in sorted(refs, key=lambda p: (by_path[p].get("when") or "", p)):
            message_id, candidate_id = refs[path]
            subject = sources.records[path].get("subject") or ""
            quote, status = (make_quote(sources, names, path, "subject", 0, len(subject), subject, False)
                             if subject else (None, "none_available"))
            if status == "withheld_privacy":
                sources.counts["quotes_withheld_privacy"] += 1
            evidence.append({
                "path": path, "message_id": message_id, "case_id": None, "candidate_id": candidate_id,
                "role": "occurrence", "raw_message_id_check": sources.check_message_id(path, message_id),
                "quote": quote, "quote_status": status,
            })
        dated_threads = [t for t in thread_ids if threads_by_id[t].get("first_date")]
        months = [threads_by_id[t]["first_date"][:7] for t in dated_threads]
        units = sorted(
            ({"unit_id": t, "month": threads_by_id[t]["first_date"][:7],
              "messages": [{"path": p, "message_id": refs[p][0]}
                           for p in sorted(refs) if by_path[p]["thread_id"] == t]} for t in dated_threads),
            key=lambda u: (u["month"], u["unit_id"]))
        window = observation_window({by_path[p]["mailbox"] for p in refs}, messages)
        freq = evaluate_frequency(months, max(window["months"], 1), rule)
        levels = sorted({c["confidence"] for c in group}, key=["high", "medium", "low"].index)
        level = "medium" if levels[0] == "high" else levels[0]
        result.append({
            "opportunity_id": opportunity_id(f"process_candidate:{label}"),
            "rank": 0,
            "rank_tier": "unquantified",
            "rank_reasons": [],
            "name": label,
            "description": (f"Recurring pattern '{label}' in {len(thread_ids)} threads across "
                            f"{freq['active_months']} months; its purpose is not established."),
            "category": "recurring_process",
            "source": {"kind": "process_candidate", "key": label, "case_ids": [],
                       "candidate_ids": [c["candidate_id"] for c in group]},
            "confidence": {"level": level, "reasons": [f"recurrence detector confidence: {', '.join(levels)}",
                                                       "capped at medium: no effort data"]},
            "frequency": {
                "unit": "occurrence", "unit_definition": OCCURRENCE_DEFINITION,
                "unit_caveat": "a recurring pattern in this archive, not a confirmed business process",
                "messages": len(refs), "threads": len(thread_ids), "incidents": len(months),
                "active_months": freq["active_months"], "incidents_by_month": freq["incidents_by_month"],
                "max_single_month_share": freq["max_single_month_share"], "observation_window": window,
                "basis": "recurrence_detector", "rule_results": freq["rule_results"],
                "monthly_rate": freq["monthly_rate"], "monthly_rate_status": freq["monthly_rate_status"],
                "monthly_rate_null_reason": freq["monthly_rate_null_reason"],
                "units": units,
            },
            "effort": {
                "status": "no_applicable_assumption", "per_incident_minutes_total": None, "activities": [],
                "automatable_minutes_hypothesis": None, "unmapped_tags": [], "window": None, "monthly": None,
                "monthly_null_reason": "no applicable effort assumption",
            },
            "savings": {
                "potential": {"status": "not_computable", "basis": "no applicable effort assumption",
                              "usd_per_month": None, "usd_window": None},
                "proven": {"status": "not_validated", "usd_per_month": None},
            },
            "participants": participant_roles(sorted(refs), by_path, anchors, addresses_by_domain),
            "evidence": evidence,
            "shared_evidence": [],
            "overlap": [],
            "assumptions": ["each thread of the candidate is one occurrence"],
            "limitations": CANDIDATE_LIMITATIONS,
            "unverified": CANDIDATE_UNVERIFIED,
            "_exact_window": None,
            "_exact_month": None,
            "_supported": 0,
            "_threads": set(thread_ids),
        })
    return result


_TIER = {"quantified_monthly": 0, "quantified_window_only": 1, "unquantified": 2}
_LEVEL = {"high": 0, "medium": 1, "low": 2}


def rank(opportunities: list[dict]) -> None:
    """Tiered order: monthly-quantified, then window-only, then unquantified.

    Within a tier: base potential value (hypothesis), then recurrence (a
    frequency that passes the rule, then active months), then confidence,
    then incident count and the number of supported cases. Money never moves
    an opportunity across tiers, so an insufficient one cannot outrank a
    monthly-quantified one.
    """
    def key(o):
        base_month = o["_exact_month"]["automatable_usd_hypothesis"]["base"] if o["_exact_month"] else Decimal(0)
        base_window = o["_exact_window"]["automatable_usd_hypothesis"]["base"] if o["_exact_window"] else Decimal(0)
        f = o["frequency"]
        return (_TIER[o["rank_tier"]], -base_month, -base_window,
                f["monthly_rate_status"] != "sufficient", -f["active_months"],
                _LEVEL[o["confidence"]["level"]], -f["incidents"], -o["_supported"], o["opportunity_id"])

    opportunities.sort(key=key)
    for position, o in enumerate(opportunities, start=1):
        o["rank"] = position
        reasons = [f"tier: {o['rank_tier']}"]
        if o["effort"]["monthly"]:
            reasons.append(f"base potential monthly value (hypothesis): {o['savings']['potential']['usd_per_month']['base']:.2f} USD")
        if o["effort"]["window"]:
            reasons.append(f"base potential window value (hypothesis): {o['savings']['potential']['usd_window']['base']:.2f} USD")
        reasons.append(f"{o['frequency']['incidents']} {o['frequency']['unit']}s over {o['frequency']['active_months']} active months")
        reasons.append(f"frequency rule: {o['frequency']['monthly_rate_status']}")
        if o["category"] == "exception_handling":
            reasons.append(f"{o['_supported']} of {len(o['source']['case_ids'])} cases supported by their cited messages")
        reasons.append(f"confidence: {o['confidence']['level']}")
        o["rank_reasons"] = reasons


def link_overlaps(opportunities: list[dict]) -> None:
    """Shared messages and shared threads between opportunities. Shared items
    stay evidence in each, but every incident is counted in one opportunity only."""
    where = defaultdict(set)
    for o in opportunities:
        for ev in o["evidence"]:
            where[(ev["path"], ev["message_id"])].add(o["opportunity_id"])
    groups = [o for o in opportunities if o["category"] == "exception_handling"]
    for o in opportunities:
        o["shared_evidence"] = [
            {"path": p, "message_id": m, "also_in": sorted(ids - {o["opportunity_id"]})}
            for (p, m), ids in sorted(where.items()) if o["opportunity_id"] in ids and len(ids) > 1
        ]
        # Threads shared by a recurring pattern and a case group are counted in
        # the group only (recurring patterns are never quantified). Sharing
        # between two case groups is listed in shared_evidence: each incident
        # is a case, and each case belongs to exactly one group.
        overlap = []
        others = groups if o["category"] == "recurring_process" else [
            c for c in opportunities if c["category"] == "recurring_process"]
        for other in others:
            shared = o["_threads"] & other["_threads"]
            if shared:
                counted_in = other if o["category"] == "recurring_process" else o
                overlap.append({"opportunity_id": other["opportunity_id"], "shared_threads": len(shared),
                                "counted_in": counted_in["opportunity_id"]})
        o["overlap"] = sorted(overlap, key=lambda x: x["opportunity_id"])


def totals(opportunities: list[dict]) -> dict:
    monthly = [o for o in opportunities if o["_exact_month"]]
    window = [o for o in opportunities if o["_exact_window"]]
    return {
        "monthly": sum_blocks([o["_exact_month"] for o in monthly]),
        "window": sum_blocks([o["_exact_window"] for o in window]),
        "proven_savings": None,
        "counted_opportunities": {"monthly": sorted(o["opportunity_id"] for o in monthly),
                                  "window": sorted(o["opportunity_id"] for o in window)},
        "excluded_from_totals": [
            {"opportunity_id": o["opportunity_id"],
             "reason": "no applicable effort assumption" if o["effort"]["status"] != "estimated"
             else "no incident with a resolved event citation"}
            for o in sorted(opportunities, key=lambda o: o["opportunity_id"]) if not o["_exact_window"]
        ],
    }


_NOT_TEXT = {"path", "message_id", "opportunity_id", "candidate_id", "case_id", "case_ids", "candidate_ids",
             "also_in", "counted_in", "key", "from_tags", "unmapped_tags"}


def privacy_gate(document: dict, names: dict) -> None:
    """Stop the run if any published free text (quotes aside, already filtered)
    trips a privacy rule."""
    def walk(node, key=None, identifiers_only=False):
        if isinstance(node, dict):
            for k, v in node.items():
                # Quotes (filtered by make_quote) and identifiers still get the guard rules.
                walk(v, k, identifiers_only or k == "quote" or k in _NOT_TEXT)
        elif isinstance(node, list):
            for v in node:
                walk(v, key, identifiers_only)
        elif isinstance(node, str):
            if identifiers_only:
                rules = guard_findings(node, names)
                if rules:
                    raise OpportunityError(f"published field '{key}' trips the publication guard: {rules}")
                return
            block, review = privacy_findings(node, names)
            if block or review:
                raise OpportunityError(f"published field '{key}' trips the privacy check: {block + review}")
    walk(document)


def publication_names(sources: "Sources", records: list[dict]) -> dict:
    """The name dictionary plus the publication guard: what every privacy check takes."""
    names = name_dictionary([raw_header(sources.raw(r["path"])) for r in sorted(records, key=lambda r: r["path"])],
                            records)
    names["guard"] = Guard(sources.original_mailbox_ids())
    return names


def empty_document(reason: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION, "scope_statement": SCOPE_STATEMENT, "config": OPPORTUNITY_CONFIG,
        "status": "skipped", "status_reason": reason,
        "totals": {"monthly": None, "window": None, "proven_savings": None,
                   "counted_opportunities": {"monthly": [], "window": []}, "excluded_from_totals": []},
        "opportunities": [], "excluded_candidates": [],
        "validation": {"citations_checked": 0, "raw_message_id_matches": 0, "raw_quote_literal": 0,
                       "raw_quote_qp_decoded": 0, "inventory_checks": 0, "quotes_withheld_privacy": 0,
                       "quotes_failed_raw_check": 0},
    }


def build_opportunities(*, corpus_dir: Path | None, records: list[dict], messages: list[dict],
                        thread_list: list[dict], candidates: list[dict], case_list: list[dict],
                        case_links: list[dict], manual: dict, anchors: list[dict], rule: dict | None = None) -> dict:
    """The whole opportunities.json document."""
    if corpus_dir is None:
        return empty_document("no corpus directory given; citations cannot be checked against the raw files")
    by_path = {m["path"]: m for m in messages}
    sources = Sources(corpus_dir, records)
    names = publication_names(sources, records)
    anchor_addresses = {a["address"] for a in anchors}
    addresses_by_domain = defaultdict(set)
    for m in messages:
        for address in m["from"] + m["to"] + m["cc"]:
            if "@" in address:
                addresses_by_domain[address.split("@", 1)[1].lower()].add(address)
    threads_by_id = {t["thread_id"]: t for t in thread_list}

    groups = build_group_opportunities(case_list, case_links, manual, by_path, messages, sources, names,
                                       anchor_addresses, addresses_by_domain, rule)
    chosen, excluded = select_candidates(candidates)
    recurring = build_candidate_opportunities(chosen, threads_by_id, by_path, messages, sources, names,
                                              anchor_addresses, addresses_by_domain, rule)
    opportunities = groups + recurring
    link_overlaps(opportunities)
    rank(opportunities)
    document = {
        "schema_version": SCHEMA_VERSION,
        "scope_statement": SCOPE_STATEMENT,
        "config": OPPORTUNITY_CONFIG if rule is None else {**OPPORTUNITY_CONFIG, "frequency_rule": rule},
        "status": "built",
        "status_reason": None,
        "totals": totals(opportunities),
        "opportunities": [{k: v for k, v in o.items() if not k.startswith("_")} for o in opportunities],
        "excluded_candidates": excluded,
        "validation": {key: sources.counts[key] for key in (
            "citations_checked", "raw_message_id_matches", "raw_quote_literal", "raw_quote_qp_decoded",
            "inventory_checks", "quotes_withheld_privacy", "quotes_failed_raw_check")},
    }
    privacy_gate({k: v for k, v in document.items() if k != "config"}, names)
    return document
