"""Privacy audit of data/analysis/opportunities.json. Read-only.

Run from the repository root, after ingestion (the audit needs the inventory):

    python -m observation_agent.ingest
    python scripts/privacy_audit.py              # aggregate statistics, JSON
    python scripts/privacy_audit.py --markdown   # the same, as docs/privacy_audit.md

It reads the published file, the inventory and the raw message headers in
corpus/, and writes nothing: every result goes to stdout (and, with
--details, to stderr). Exit status 0 when nothing is flagged, 1 otherwise.

What it checks, on every string in the published file, including the
identifiers, paths and Message-IDs that the production privacy gate skips:

- the production rules of opportunities.py (email address, phone number,
  attested name pair, name-like pair, capitalized first-name token);
- an "@" outside a Message-ID field;
- a meter, contract or deal number left after its label (commercial_ids).

It also counts the commercial identifier markers, the quotes published with
masked identifiers, and every digit group that equals an identifier labelled
anywhere in the inventory (paths, Message-IDs, record ids, hashes, dates and
years set aside): that count must be zero. The numbers are never listed. It also counts, without listing them, the lowercase tokens that match the
name dictionary built from the sender and recipient headers.

A clean result is not anonymization and not a guarantee that no personal data
is published: names that appear only in message bodies, nicknames, lone
surnames and spellings that differ from the headers are not detected.

--details prints the flagged strings and the matching tokens to stderr. That
output can contain personal names from the corpus: it is for local inspection
only and must never be copied into the versioned report or any other file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from observation_agent import commercial_ids  # noqa: E402
from observation_agent.analysis import opportunities as op  # noqa: E402
from observation_agent.analysis import pipeline  # noqa: E402
from observation_agent.privacy_guard import (  # noqa: E402
    ORIGINAL_MAILBOX_RULE,
    REVIEWED_HASHES,
    REVIEWED_TERMS,
    REVIEWED_TERM_RULE,
    reviewed_term_found,
)

OUTPUT = ROOT / "data" / "analysis" / "opportunities.json"
MANIFEST = ROOT / "data" / "analysis" / "manifest.json"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
CORPUS = ROOT / "corpus"
MESSAGE_ID_FIELDS = {"message_id"}
IDENTIFIER_FIELDS = {"path", "message_id", "opportunity_id", "candidate_id", "candidate_ids", "case_id",
                     "case_ids", "also_in", "counted_in", "key", "mailboxes"}
LIMITATION = (
    "A result with no flags is not anonymization and does not guarantee that no personal data is published: "
    "names that appear only in message bodies, nicknames, lone surnames and spellings that differ from the "
    "headers are not detected."
)


def published_strings(document: dict) -> dict[str, set[str]]:
    """Every string value in the document, by the name of the field holding it."""
    by_field: dict[str, set[str]] = defaultdict(set)

    def walk(node, key):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str):
            by_field[key].add(node)

    walk(document, "document")
    return by_field


def quote_class(text: str) -> str:
    if len(op._WORD.findall(commercial_ids.strip_markers(text))) >= 3:  # a marker stands for digits, not words
        return "statement"
    return "identifier_or_short_subject"


def code_version_of(audited_sha256: str, manifest: Path = MANIFEST) -> dict:
    """The code version that produced the audited file, taken from the manifest
    only when the manifest records that exact SHA-256; never guessed."""
    if not manifest.is_file():
        return {"code_version": None, "source": "no manifest.json", "matches_current_code": None}
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    if recorded.get("outputs", {}).get("opportunities.json") != audited_sha256:
        return {"code_version": None, "source": "manifest.json does not record this file's SHA-256",
                "matches_current_code": None}
    version = recorded.get("code_version")
    return {"code_version": version,
            "source": "manifest.json, whose outputs entry for opportunities.json is the audited SHA-256",
            "matches_current_code": version == pipeline.code_version()}


def audit(output: Path = OUTPUT, inventory: Path = INVENTORY, corpus: Path = CORPUS,
          manifest: Path = MANIFEST) -> tuple[dict, dict]:
    """(aggregate report, details). The report holds counts only; details can
    hold corpus text and is never written anywhere by this module."""
    raw_output = output.read_bytes()
    document = json.loads(raw_output)
    records = [json.loads(line) for line in inventory.read_text(encoding="utf-8").splitlines() if line.strip()]
    sources = op.Sources(corpus, records)
    names = op.publication_names(sources, records)

    by_field = published_strings(document)
    flagged = []
    rule_counts: Counter = Counter()
    for field in sorted(by_field):
        for text in sorted(by_field[field]):
            block, review = op.privacy_findings(text, names)
            block = block + commercial_ids.findings(text)
            if field not in MESSAGE_ID_FIELDS and "@" in text and "email_address" not in block:
                block = block + ["at_sign_outside_message_id"]
            for finding in block + review:
                rule_counts[finding.split(":", 1)[0]] += 1
            if block or review:
                flagged.append({"field": field, "text": text, "findings": block + review})

    token_fields: dict[tuple[str, str], set[str]] = defaultdict(set)
    for field, texts in by_field.items():
        for text in texts:
            for token in re.findall(r"[a-z][a-z'\-]+", text.lower()):
                kind = "first" if token in names["firsts"] else "last" if token in names["lasts"] else None
                if kind:
                    token_fields[(token, kind)].add(field)

    evidence = [e for o in document.get("opportunities", []) for e in o["evidence"]]
    quotes = {e["quote"]["text"] for e in evidence if e["quote"]}
    commercial = commercial_summary(
        [t for f, texts in by_field.items() for t in texts], records, rule_counts,
        quotes_masked=sum(1 for e in evidence if e["quote"] and e["quote"].get("text_status") == commercial_ids.MASKED))
    all_strings = sum(len(v) for v in by_field.values())
    identifier_strings = sum(len(v) for f, v in by_field.items() if f in IDENTIFIER_FIELDS)
    report = {
        "audited_file": "data/analysis/opportunities.json",
        "audited_file_sha256": hashlib.sha256(raw_output).hexdigest(),
        "code_version": code_version_of(hashlib.sha256(raw_output).hexdigest(), manifest),
        "protection": document.get("config", {}).get("privacy", {}).get("protection"),
        "limitation": LIMITATION,
        "name_dictionary_size": {k: len(names[k]) for k in ("firsts", "lasts", "pairs")},
        "publication_guard": guard_summary(names, rule_counts),
        "strings_checked": all_strings,
        "identifier_and_path_strings_checked": identifier_strings,
        "fields_checked": len(by_field),
        "flagged_strings": len(flagged),
        "flags_by_rule": dict(sorted(rule_counts.items())),
        "dictionary_token_matches": {
            "distinct_tokens": len(token_fields),
            "in_identifier_fields": sum(1 for f in token_fields.values() if f & IDENTIFIER_FIELDS),
            "note": "lowercase word matches against the header name dictionary; mostly common words and place "
                    "names; counted for review, not failures, and never listed in this report",
        },
        "evidence_items": len(evidence),
        "quote_status": dict(sorted(Counter(e["quote_status"] for e in evidence).items())),
        "distinct_published_quotes": len(quotes),
        "quotes_by_class": dict(sorted(Counter(map(quote_class, quotes)).items())),
        "participant_domains": sorted({p["domain"] for o in document.get("opportunities", [])
                                       for p in o["participants"]}),
        "excluded_candidates_with_labels": sum(1 for x in document.get("excluded_candidates", []) if "label" in x),
        "commercial_identifiers": commercial,
        "passed": not flagged and commercial["unlabelled_known_left"] == 0,
    }
    details = {
        "flagged": flagged,
        "dictionary_token_matches": [{"token": t, "kind": k, "fields": sorted(f)}
                                     for (t, k), f in sorted(token_fields.items())],
    }
    return report, details


def markdown(report: dict) -> str:
    rows = [
        ("Audited file SHA-256", f"`{report['audited_file_sha256']}`"),
        ("Code version that produced it",
         f"`{report['code_version']['code_version']}`" if report["code_version"]["code_version"] else "unknown"),
        ("Code version source", report["code_version"]["source"]),
        ("Code version matches the current code",
         {True: "yes", False: "no", None: "not applicable"}[report["code_version"]["matches_current_code"]]),
        ("Declared protection", report["protection"]),
        ("Name dictionary (first names / last names / pairs)",
         " / ".join(str(report["name_dictionary_size"][k]) for k in ("firsts", "lasts", "pairs"))),
        ("Distinct published strings checked", report["strings_checked"]),
        ("... of which identifiers, paths and Message-IDs", report["identifier_and_path_strings_checked"]),
        ("Fields checked", report["fields_checked"]),
        ("Strings flagged by the rules", report["flagged_strings"]),
        ("Dictionary token matches (counted, not listed)", report["dictionary_token_matches"]["distinct_tokens"]),
        ("Evidence items", report["evidence_items"]),
        ("Quote status", ", ".join(f"{k} {v}" for k, v in report["quote_status"].items())),
        ("Distinct published quotes", report["distinct_published_quotes"]),
        ("Quotes by class", ", ".join(f"{k} {v}" for k, v in report["quotes_by_class"].items())),
        ("Participant domains", ", ".join(report["participant_domains"])),
        ("Excluded candidates published with a label", report["excluded_candidates_with_labels"]),
        *_guard_rows(report),
        *_commercial_rows(report),
        ("Result", "no string flagged" if report["passed"] else "FLAGGED: inspect locally with --details"),
    ]
    lines = [
        "# Privacy audit of `opportunities.json`",
        "",
        "Generated by `scripts/privacy_audit.py --markdown`. Aggregate statistics only: this report holds no "
        "name, token, quote, subject or address from the corpus.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python -m observation_agent.ingest                      # corpus/ -> data/cache/inventory.jsonl",
        "python scripts/privacy_audit.py                         # JSON statistics; exit status 1 if anything is flagged",
        "python scripts/privacy_audit.py --markdown > docs/privacy_audit.md",
        "```",
        "",
        "The script is read-only. `tests/test_opportunities.py::test_real_output_passes_the_full_privacy_audit` "
        "runs the same audit and checks that this report matches the current `opportunities.json`.",
        "",
        "## What is checked",
        "",
        "Every string in the published file, including identifiers, paths and Message-IDs, which the production "
        "privacy gate does not examine, is checked against the production rules of `opportunities.py` (email "
        "address, phone number, attested name pair, name-like pair, capitalized first-name token), for an "
        "`@` outside a Message-ID and for a meter, contract or deal number left after its label. Every digit "
        "group that equals a number labelled as an identifier anywhere in the inventory is counted, with paths, "
        "Message-IDs, record ids, hashes, dates and years set aside; that count must be zero. The name dictionary comes from the X-From, X-To, X-cc and X-bcc headers and "
        "the first.last addresses of the corpus.",
        "",
        "## Result",
        "",
        "| Measure | Value |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in rows],
        "",
        "## Limitation",
        "",
        f"The protection is partial. {report['limitation']}",
        "",
        "## Local inspection (`--details`)",
        "",
        "`python scripts/privacy_audit.py --details` also prints the flagged strings and the dictionary token "
        "matches to stderr. That output can contain personal names from the corpus. It is for local inspection "
        "only and must never be copied into this report or any versioned file.",
    ]
    return "\n".join(lines)


# --- artifacts (output/artifacts/) -------------------------------------------------

ARTIFACTS = ROOT / "output" / "artifacts"
ARTIFACTS_REPORT = "docs/privacy_audit_artifacts.md"

# Items a person must decide. Listed by place, never by the words in question.
# The audit checks that each place still exists, that its reviewed term is registered
# for withholding and that the published field no longer holds it; it changes nothing.
# Withholding itself is done by privacy_guard, at publication.
PENDING_REVIEW = [
    {
        "id": "pending-1",
        "status": "withheld_pending_review",
        "opportunity_id": "op-d0dcaf3a104b",
        "case_id": "masked_counterparty_m1_m2",
        "field": "documented_issue",
        "reviewed_term": "rt-2",
        "files": ["op-d0dcaf3a104b/evidence_package.json", "op-d0dcaf3a104b/email_template.md"],
        "note": "one capitalized word that names a contract may be a contract or lease name or a family name; "
                "its classification is not confirmed, so it is registered as reviewed term rt-2 (privacy_guard, "
                "salted hash only), replaced by [withheld] in the reviewer's text and withheld from every published "
                "output, quotes and extracted spans included",
    },
    {
        "id": "pending-2",
        "status": "withheld_pending_review",
        "opportunity_id": "op-d0dcaf3a104b",
        "case_id": "masked_counterparty_m1_m2",
        "field": "documented_issue",
        "reviewed_term": "rt-1",
        "files": ["op-d0dcaf3a104b/evidence_package.json", "op-d0dcaf3a104b/email_template.md"],
        "note": "a word naming a contract counterparty may be an organization name or a family name; it is "
                "registered as reviewed term rt-1 (privacy_guard, salted hash only), replaced in the reviewer's "
                "text and withheld from every published output; its nature is still unconfirmed",
    },
]


def commercial_summary(texts: list[str], records: list[dict], rule_counts: Counter, quotes_masked: int) -> dict:
    """Commercial identifiers in published text: counts only, never the numbers."""
    known = commercial_ids.known_identifiers(records)
    markers: Counter = Counter()
    for text in texts:
        markers.update(commercial_ids.marker_counts(text))
    return {
        "known_identifiers_in_memory": len(known),
        "markers_published": dict(sorted(markers.items())),
        "quotes_with_masked_identifiers": quotes_masked,
        "labelled_left": rule_counts.get(commercial_ids.RULE, 0),
        "unlabelled_known_left": sum(commercial_ids.unlabelled_known(t, known) for t in texts),
        "note": "markers count occurrences in distinct published strings; known identifiers are the numbers a "
                "label marks anywhere in the inventory, built in memory and never listed",
    }


def _commercial_rows(report: dict) -> list[tuple]:
    c = report["commercial_identifiers"]
    return [
        # Written as "[METER_ID] 18": "meter 18" would read as a labelled meter number.
        ("Commercial identifiers: markers published", ", ".join(
            f"`{next(m for m, cat in commercial_ids.CATEGORY.items() if cat == k)}` {v}"
            for k, v in c["markers_published"].items()) or "none"),
        ("Commercial identifiers: quotes published with masked identifiers", c["quotes_with_masked_identifiers"]),
        ("Commercial identifiers: labelled numbers left / known numbers left without a label",
         f"{c['labelled_left']} / {c['unlabelled_known_left']}"),
    ]


def guard_summary(names: dict, rule_counts: Counter) -> dict:
    """Counts of the publication guard rules (privacy_guard); never the matched text."""
    guard = names.get("guard")
    return {
        "original_mailbox_names_known": bool(guard and guard.knows_mailboxes),
        "original_mailbox_id_findings": rule_counts.get(ORIGINAL_MAILBOX_RULE, 0),
        "reviewed_terms_registered": len(REVIEWED_HASHES),
        "reviewed_term_findings": rule_counts.get(REVIEWED_TERM_RULE, 0),
    }


def _guard_rows(report: dict) -> list[tuple]:
    g = report["publication_guard"]
    return [
        ("Publication guard: original mailbox names known to the audit", "yes" if g["original_mailbox_names_known"]
         else "no"),
        ("Publication guard: original mailbox identifiers found", g["original_mailbox_id_findings"]),
        ("Publication guard: reviewed terms registered / found", f"{g['reviewed_terms_registered']} / "
         f"{g['reviewed_term_findings']}"),
    ]


def _pending_status(item: dict, packages: dict[str, dict]) -> str:
    package = packages.get(item["opportunity_id"])
    if package is None:
        return "place_missing"
    case = next((c for c in package.get("reviewer_cases", []) if c.get("case_id") == item["case_id"]), None)
    if case is None or not isinstance(case.get(item["field"]), str):
        return "place_missing"
    if item.get("reviewed_term"):
        term = next((t for t in REVIEWED_TERMS if t["id"] == item["reviewed_term"]), None)
        if term is None or term["decision"] != "withhold":
            return "term_not_registered"
        if reviewed_term_found(case[item["field"]]):
            return "term_published"
    return "present"


def audit_artifacts(artifacts: Path = ARTIFACTS, inventory: Path = INVENTORY, corpus: Path = CORPUS) -> tuple[dict, dict]:
    """(aggregate report, details) for every file in the artifact directory.

    Read-only. Every file on disk is checked, listed in the manifest or not;
    files missing from the manifest, listed files missing from disk and hash
    mismatches fail the audit. The report holds counts, rule names and the
    stage's own file names only; ``details`` can hold corpus text and is never
    written anywhere by this module."""
    from observation_agent.artifacts import privacy as pv

    manifest_path = artifacts / "manifest.json"
    if not manifest_path.is_file():
        report = {"audited_dir": str(artifacts), "manifest_present": False, "passed": False}
        return report, {"flagged": []}
    raw_manifest = manifest_path.read_bytes()
    manifest = json.loads(raw_manifest)
    listed = set(manifest.get("outputs", {})) | {"manifest.json"}
    on_disk = sorted(p.relative_to(artifacts).as_posix() for p in artifacts.rglob("*") if p.is_file())
    unlisted = sorted(set(on_disk) - listed)
    missing = sorted(listed - set(on_disk))
    mismatched = sorted(rel for rel in set(on_disk) & set(manifest.get("outputs", {}))
                        if hashlib.sha256((artifacts / rel).read_bytes()).hexdigest() != manifest["outputs"][rel])

    records = [json.loads(line) for line in inventory.read_text(encoding="utf-8").splitlines() if line.strip()]
    sources = op.Sources(corpus, records)
    names = op.publication_names(sources, records)

    packages = {}
    for rel in on_disk:
        if rel.endswith("/evidence_package.json"):
            try:
                package = json.loads((artifacts / rel).read_text(encoding="utf-8"))
                packages[package["opportunity"]["opportunity_id"]] = package
            except (json.JSONDecodeError, KeyError, TypeError):
                pass
    message_ids = pv.artifact_message_ids(list(packages.values()))

    flagged, details, rule_counts = [], [], Counter()
    commercial_texts: list[str] = []
    totals: Counter = Counter()
    by_type: Counter = Counter()
    review: Counter = Counter()
    lower_tokens: set[str] = set()
    for rel in on_disk:
        data = (artifacts / rel).read_bytes()
        kind = ("trace" if rel.endswith(".trace.json") else
        "jsonl" if rel.endswith(".jsonl") else
        "markdown" if rel.endswith(".md") else
        "json" if rel.endswith(".json") else "other")
        by_type[kind] += 1
        result = pv.file_findings(rel, data, message_ids, names)
        totals["strings"] += result["strings"]
        totals["lines"] += result["lines"]
        totals["segments"] += result["segments"]
        review.update(result["review_tokens"])
        try:
            commercial_kind = ("jsonl" if rel.endswith(".jsonl") else
                   "json" if rel.endswith(".json") else "text")
            commercial_texts += commercial_ids.published_strings(data.decode("utf-8"), commercial_kind)
        except (UnicodeDecodeError, json.JSONDecodeError):
            commercial_texts.append(data.decode("utf-8", "replace"))
        text = pv.mask_message_ids(data.decode("utf-8", "replace"), message_ids).lower()
        lower_tokens |= {t for t in re.findall(r"[a-z][a-z'\-]+", text) if t in names["firsts"] or t in names["lasts"]}
        for finding in result["findings"]:
            flagged.append({"file": rel, **finding})
            rule_counts.update(finding["rules"])
        details += [{"file": rel, **d} for d in result["details"]]

    pending = [{"id": p["id"], "status": p["status"], "opportunity_id": p["opportunity_id"], "case_id": p["case_id"],
                "field": p["field"], "reviewed_term": p.get("reviewed_term"), "files": p["files"], "note": p["note"],
                "place": _pending_status(p, packages)} for p in PENDING_REVIEW]
    citations = [c for p in packages.values() for c in p.get("citations", [])]
    commercial = commercial_summary(
        commercial_texts, records, rule_counts,
        quotes_masked=sum(1 for c in citations if c.get("quote") and c["quote"].get("text_status") == commercial_ids.MASKED))
    commercial["note"] = ("markers count occurrences in every artifact file (JSON: string values and keys; Markdown: "
                          "every line); known identifiers are the numbers a label marks anywhere in the inventory, "
                          "built in memory and never listed")
    report = {
        "audited_dir": str(artifacts),
        "manifest_present": True,
        "artifacts_manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(),
        "artifacts_inputs_digest": manifest.get("inputs", {}).get("digest"),
        "protection": "partial",
        "limitation": LIMITATION,
        "name_dictionary_size": {k: len(names[k]) for k in ("firsts", "lasts", "pairs")},
        "publication_guard": guard_summary(names, rule_counts),
        "files_on_disk": len(on_disk),
        "files_listed_in_manifest": len(listed),
        "files_audited": len(on_disk),
        "files_by_type": dict(sorted(by_type.items())),
        "unlisted_files": unlisted,
        "missing_files": missing,
        "hash_mismatches": mismatched,
        "json_strings_checked": totals["strings"],
        "markdown_lines_checked": totals["lines"],
        "trace_segments_checked": totals["segments"],
        "message_ids_masked": len(message_ids),
        "flagged_items": len(flagged),
        "flags_by_rule": dict(sorted(rule_counts.items())),
        "flagged": flagged,
        "review_layer": {
            "capitalized_dictionary_tokens": {"occurrences": sum(review.values()), "distinct": len(review)},
            "lowercase_dictionary_tokens_distinct": len(lower_tokens),
            "blocking": False,
            "note": "capitalized words from the header name dictionary in any position, including sentence starts "
                    "and text after a colon, which the blocking rules skip; mostly common words that are also "
                    "names; counted for review, never listed in this report",
        },
        "citations": len(citations),
        "published_quotes": sum(1 for c in citations if c.get("quote")),
        "pending_review": pending,
        "commercial_identifiers": commercial,
        "passed": (not flagged and not unlisted and not missing and not mismatched
                   and commercial["unlabelled_known_left"] == 0
                   and not any(p["place"] in ("term_published", "term_not_registered") for p in pending)),
    }
    return report, {"flagged": details}


def markdown_artifacts(report: dict) -> str:
    if not report.get("manifest_present"):
        return "# Privacy audit of `output/artifacts/`\n\nNo manifest.json: nothing was audited. Result: FAILED"
    review = report["review_layer"]
    rows = [
        ("Artifact manifest SHA-256", f"`{report['artifacts_manifest_sha256']}`"),
        ("Artifact inputs digest", f"`{report['artifacts_inputs_digest']}`"),
        ("Declared protection", report["protection"]),
        ("Name dictionary (first names / last names / pairs)",
         " / ".join(str(report["name_dictionary_size"][k]) for k in ("firsts", "lasts", "pairs"))),
        ("Files on disk / listed in the manifest / audited",
         f"{report['files_on_disk']} / {report['files_listed_in_manifest']} / {report['files_audited']}"),
        ("Files by type", ", ".join(f"{k} {v}" for k, v in report["files_by_type"].items())),
        ("Unlisted files / missing files / hash mismatches",
         f"{len(report['unlisted_files'])} / {len(report['missing_files'])} / {len(report['hash_mismatches'])}"),
        ("JSON strings checked (keys, identifiers and paths included)", report["json_strings_checked"]),
        ("Markdown lines checked (only exact Message-IDs masked)", report["markdown_lines_checked"]),
        ("Trace segments checked (template keys and pointers only)", report["trace_segments_checked"]),
        ("Items flagged by the rules", report["flagged_items"]),
        ("Flags by rule", ", ".join(f"{k} {v}" for k, v in report["flags_by_rule"].items()) or "none"),
        ("Review layer: capitalized dictionary words (occurrences / distinct, not listed)",
         f"{review['capitalized_dictionary_tokens']['occurrences']} / {review['capitalized_dictionary_tokens']['distinct']}"),
        ("Review layer: lowercase dictionary words (distinct, not listed)", review["lowercase_dictionary_tokens_distinct"]),
        ("Citations / published quotes", f"{report['citations']} / {report['published_quotes']}"),
        *_guard_rows(report),
        *_commercial_rows(report),
        ("Pending manual decisions", len(report["pending_review"])),
        ("Result", "no item flagged" if report["passed"] else "FAILED: inspect locally with --artifacts --details"),
    ]
    pending = [f"- `{p['id']}` ({p['status']}, place {p['place']}): field `{p['field']}` of case `{p['case_id']}` "
               f"in {', '.join(f'`{f}`' for f in p['files'])}. {p['note'][0].upper() + p['note'][1:]}."
               for p in report["pending_review"]]
    lines = [
        "# Privacy audit of `output/artifacts/`",
        "",
        "Generated by `scripts/privacy_audit.py --artifacts --markdown`. Aggregate statistics only: this report "
        "holds no name, token, quote, subject or address from the corpus.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python -m observation_agent.ingest                      # corpus/ -> data/cache/inventory.jsonl",
        "python -m observation_agent.artifacts                   # data/analysis/ -> output/artifacts/",
        "python scripts/privacy_audit.py --artifacts             # JSON statistics; exit status 1 if anything fails",
        f"python scripts/privacy_audit.py --artifacts --markdown > {ARTIFACTS_REPORT}",
        "```",
        "",
        "The script is read-only. `tests/test_artifact_privacy.py` runs the same audit and checks that this "
        "report matches the current `output/artifacts/`.",
        "",
        "## What is checked",
        "",
        "Every file in `output/artifacts/`, whether or not the artifact manifest lists it. A file on disk that the "
        "manifest does not list, a listed file that is missing and a hash that differs from the manifest each fail "
        "the audit. The blocking rules are the production rules of `opportunities.py` (email address, phone "
        "number, attested name pair, name-like pair, capitalized first-name token), an `@` outside a "
        "Message-ID and a meter, contract or deal number left after its label; known identifiers left without a "
        "label are counted as in the analysis audit and must be zero. In JSON files every string is checked, keys, identifiers and paths included; only the `@` "
        "check skips fields named `message_id`. In Markdown files every line is checked after masking only the "
        "exact Message-IDs of the evidence packages; paths and case ids stay in. Trace files must hold only "
        "template keys and JSON pointers.",
        "",
        "A review layer counts, without blocking or listing, capitalized words from the header name dictionary in "
        "any position, including the start of a sentence and text after a colon, where the blocking rules do not "
        "look.",
        "",
        "## Result",
        "",
        "| Measure | Value |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in rows],
        "",
        "## Pending manual decisions",
        "",
        *(pending or ["None."]),
        "",
        "## Limitation",
        "",
        f"The protection is partial. {report['limitation']}",
        "",
        "## Local inspection (`--details`)",
        "",
        "`python scripts/privacy_audit.py --artifacts --details` also prints the flagged text to stderr. That "
        "output can contain personal names from the corpus. It is for local inspection only and must never be "
        "copied into this report or any versioned file.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only privacy audit of opportunities.json.")
    parser.add_argument("--markdown", action="store_true", help="print the aggregate report as Markdown")
    parser.add_argument("--details", action="store_true",
                        help="SENSITIVE: also print flagged strings and matching tokens to stderr, "
                             "for local inspection only; never save or version this output")
    parser.add_argument("--artifacts", action="store_true",
                        help="audit every file in the artifact directory instead of opportunities.json")
    parser.add_argument("--artifacts-dir", type=Path, default=ARTIFACTS)
    args = parser.parse_args(argv)
    if args.artifacts:
        report, details = audit_artifacts(args.artifacts_dir)
        print(markdown_artifacts(report) if args.markdown else json.dumps(report, indent=2))
        if args.details:
            print("=" * 72 + "\nSENSITIVE - local inspection only. May contain personal names from the corpus.\n"
                  "Do not save, paste or version this output.\n" + "=" * 72, file=sys.stderr)
            print(json.dumps(details, indent=2), file=sys.stderr)
        return 0 if report["passed"] else 1
    report, details = audit()
    print(markdown(report) if args.markdown else json.dumps(report, indent=2))
    if args.details:
        print("=" * 72 + "\nSENSITIVE - local inspection only. May contain personal names from the corpus.\n"
              "Do not save, paste or version this output.\n" + "=" * 72, file=sys.stderr)
        print(json.dumps(details, indent=2), file=sys.stderr)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
