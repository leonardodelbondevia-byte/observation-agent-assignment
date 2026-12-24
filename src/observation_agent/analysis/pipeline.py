"""Run every analysis over the inventory and write the results.

The inventory is read, never written. Outputs go to their own directory and
are byte-identical for an unchanged inventory. A manifest records the input
hash and analysis version: when both match and every output is intact, the run
is skipped. Per-message features are cached by sha256 and reused otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

from observation_agent.analysis import (
    cases,
    extract,
    frequency,
    loader,
    opportunities,
    participants,
    patterns,
    subjects,
    threads,
)
from observation_agent.corpus_paths import MailboxMap
from observation_agent import commercial_ids
from observation_agent.privacy_guard import NO_MAILBOXES, Guard, mask_published

DEFAULT_INVENTORY = Path("data/cache/inventory.jsonl")
DEFAULT_OUTPUT_DIR = Path("data/analysis")
DEFAULT_MANUAL_DIR = Path("data/manual")
DEFAULT_CORPUS_DIR = Path("corpus")

OUTPUT_FILES = [
    "messages.jsonl",
    "threads.jsonl",
    "participants.json",
    "relationships.json",
    "subjects.json",
    "frequency.json",
    "process_candidates.json",
    "summary.json",
    "report.md",
    # Body extraction (analysis/extract.py). Confirmed extractions and the
    # flow review list are separate files: review items carry no value.
    "extractions.jsonl",
    "flow_review.jsonl",
    "extraction_summary.json",
    # Operational cases (analysis/cases.py), from the read-only files in
    # data/manual/. A case is a reviewer's assertion; links mark which of
    # them are evidence and which are context.
    "cases.json",
    "case_links.jsonl",
    "case_summary.json",
    # Consolidated opportunities (analysis/opportunities.py). Built only when
    # the raw corpus is available: every citation is checked against it.
    "opportunities.json",
]


def code_version() -> str:
    """Analysis version plus a digest of the source of every analysis module
    (extract.py included), the parser module (QUOTE_MARKER) and every body
    extractor that extract.py calls (entities, relations, extraction, evidence).

    Any code change invalidates previous outputs, so a skipped run can never
    hide results produced by older logic.
    """
    names = sorted(
        {f"analysis/{p.name}" for p in Path(__file__).parent.glob("*.py")} | set(extract.EXTRACTOR_SOURCES)
        # Raw citation checks resolve public paths through corpus_paths; the
        # publication guard and masking live in privacy_guard.
        | {"corpus_paths.py", "privacy_guard.py"}
    )
    return f"{loader.ANALYSIS_VERSION}-{loader._source_digest(*names)}"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sum_counts(*blocks: dict) -> dict:
    return {key: sum(b[key] for b in blocks) for key in blocks[0]}


def _union_counts(*blocks: dict) -> dict:
    keys = sorted({k for b in blocks for k in b})
    return {key: sum(b.get(key, 0) for b in blocks) for key in keys}


def _write(path: Path, text: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _jsonl(items: list[dict]) -> str:
    return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)


def _load_feature_cache(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    cache = {}
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                item = json.loads(line)
                cache[item["path"]] = item
    return cache


def _manifest_is_current(output_dir: Path, inventory_hash: str, manual: dict | None, raw_checked: bool) -> bool:
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.exists():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if (
        manifest.get("code_version") != code_version()
        or manifest.get("inventory_sha256") != inventory_hash
        or manifest.get("criteria") != patterns.CRITERIA
        or manifest.get("extraction_config") != extract.EXTRACTION_CONFIG
        or manifest.get("case_config") != cases.CASE_CONFIG
        or manifest.get("manual_inputs") != manual
        or manifest.get("opportunity_config") != opportunities.OPPORTUNITY_CONFIG
        or manifest.get("raw_corpus_checked") != raw_checked
    ):
        return False
    for name in OUTPUT_FILES:
        path = output_dir / name
        if not path.exists() or _sha256_file(path) != manifest.get("outputs", {}).get(name):
            return False
    return True


def _iter_refs(node):
    """Every citation in a finding tree: any dict with both path and message_id."""
    if isinstance(node, dict):
        if "path" in node and "message_id" in node:
            yield node
        for value in node.values():
            yield from _iter_refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_refs(value)


def check_evidence(findings, messages: list[dict]) -> int:
    """Fail loudly if any citation does not resolve to an analyzed message.

    Returns the number of citations checked.
    """
    known = {m["path"]: m["message_id"] for m in messages}
    checked = 0
    for citation in _iter_refs(findings):
        if citation["path"] not in known:
            raise ValueError(f"citation to unknown path: {citation['path']}")
        if citation["message_id"] != known[citation["path"]]:
            raise ValueError(f"Message-ID mismatch for {citation['path']}")
        checked += 1
    return checked


def build_summary(
    load_stats, messages, thread_list, people, edges, domains, subject_data, freq, candidates, aliases=()
) -> dict:
    multi = [t for t in thread_list if t["message_count"] > 1]
    return {
        "observed": {
            **{k: v for k, v in load_stats.items() if not k.startswith("features_")},
            "date_quality": dict(sorted(Counter(m["date_quality"] for m in messages).items())),
            "timezone_assumed": sum(1 for m in messages if m["timezone_assumed"]),
            "first_date": freq["first_date"],
            "last_date": freq["last_date"],
            "months_with_messages": len(freq["monthly"]),
            "mailboxes": dict(sorted(Counter(m["mailbox"] for m in messages).items())),
            "participants": len(people),
            "senders": sum(1 for p in people if p["messages_sent"]),
            "domains": len(domains),
            "relationships": len(edges),
            "reciprocal_relationships": sum(1 for e in edges if e["reciprocal"]) // 2,
            "replies": sum(1 for m in messages if m["is_reply"]),
            "forwards": sum(1 for m in messages if m["is_forward"]),
            "messages_without_subject": subject_data["messages_without_subject"],
            "distinct_normalized_subjects": subject_data["distinct_normalized_subjects"],
            "distinct_subject_templates": subject_data["distinct_templates"],
            "recurring_normalized_subjects": len(subject_data["recurring_normalized_subjects"]),
            "recurring_subject_templates": len(subject_data["recurring_templates"]),
        },
        "inferred": {
            "threads": len(thread_list),
            "multi_message_threads": len(multi),
            "threads_by_reconstruction_confidence": dict(
                sorted(Counter(t["reconstruction"]["confidence"] for t in thread_list).items())
            ),
            "largest_thread_messages": max((t["message_count"] for t in thread_list), default=0),
            "process_candidates": len(candidates),
            "candidates_by_kind": dict(sorted(Counter(c["kind"] for c in candidates).items())),
            "candidates_by_confidence": dict(sorted(Counter(c["confidence"] for c in candidates).items())),
            "possible_address_aliases": len(aliases),
            "possible_address_aliases_by_confidence": dict(sorted(Counter(a["confidence"] for a in aliases).items())),
            "addresses_merged": 0,
        },
    }


def _cite(ref: dict) -> str:
    return f"`{ref['path']}` {ref['message_id'] or '(no Message-ID)'}"


# The report is meant to be shared, so it names no person: addresses are
# reduced to their domain and alias pairs are only counted. The full
# per-address findings stay in participants.json and process_candidates.json,
# which are regenerated locally and not published (see README, Privacy).
_ADDRESS = re.compile(r"[\w.'+-]+@([\w-]+(?:\.[\w-]+)+)")


def redact_addresses(text: str) -> str:
    """Replace every email address with its domain only."""
    return _ADDRESS.sub(lambda m: f"[address at {m.group(1).lower()}]", text)


def _domains(addresses) -> str:
    return ", ".join(sorted({a.rsplit("@", 1)[-1].lower() for a in addresses if "@" in a})) or "unknown"


def _alias_counts(aliases: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pair in aliases:
        for side in pair["addresses"]:
            counts[side["address"]] = counts.get(side["address"], 0) + 1
    return counts


def render_report(
    summary: dict,
    candidates: list[dict],
    people: list[dict],
    subject_data: dict,
    top: int = 20,
    aliases: list[dict] = (),
) -> str:
    obs = summary["observed"]
    inf = summary["inferred"]
    lines = [
        "# Email analysis report",
        "",
        "Generated deterministically from the ingestion inventory. No model was used.",
        "Observed facts are counts taken directly from the messages. Inferred findings",
        "(threads, process candidates) are labeled with a confidence and the evidence behind them.",
        "",
        "This report names no person. Email addresses are reduced to their domain and alias",
        "pairs are only counted. Citations keep the corpus path and Message-ID, so every",
        "claim can still be traced to its message.",
        "",
        "## Observed facts",
        "",
        f"- Unique messages: {obs['unique_messages']} ({obs['duplicate_files']} duplicate files collapsed)",
        f"- Date range: {obs['first_date']} to {obs['last_date']} across {obs['months_with_messages']} months",
        f"- Date quality: {obs['date_quality']}",
        f"- Mailboxes: {obs['mailboxes']}",
        f"- Participants: {obs['participants']} addresses ({obs['senders']} senders) in {obs['domains']} domains",
        f"- Sender-to-recipient relationships: {obs['relationships']} ({obs['reciprocal_relationships']} reciprocal pairs)",
        f"- Replies: {obs['replies']}, forwards: {obs['forwards']}, without subject: {obs['messages_without_subject']}",
        f"- Subject templates: {obs['distinct_subject_templates']} distinct, {obs['recurring_subject_templates']} recurring",
        "",
        "### Most active participants",
        "",
        "Counts are per address, ranked by messages. No addresses are merged. The last column",
        "counts the possible aliases inferred for the address (see below).",
        "",
        "| Rank | Domain | Sent | Received (To) | Received (Cc) | Possible aliases (not merged) |",
        "|---:|---|---:|---:|---:|---:|",
    ]
    alias_counts = _alias_counts(list(aliases))
    for rank, person in enumerate(people[:10], start=1):
        lines.append(
            f"| {rank} | {person['domain'] or 'unknown'} | {person['messages_sent']} | "
            f"{person['messages_received_to']} | {person['messages_received_cc']} | "
            f"{alias_counts.get(person['address'], 0)} |"
        )
    lines += [
        "",
        "### Most frequent subject templates",
        "",
        "| Template | Messages | Threads | Months |",
        "|---|---:|---:|---:|",
    ]
    for item in subject_data["recurring_templates"][:10]:
        template = item["subject_template"].replace("|", "\\|")
        lines.append(f"| {template} | {item['messages']} | {item['threads']} | {item['active_months']} |")

    lines += [
        "",
        "## Inferred findings",
        "",
        f"- Threads reconstructed: {inf['threads']} ({inf['multi_message_threads']} with more than one message); "
        f"reconstruction confidence {inf['threads_by_reconstruction_confidence']}",
        f"- Process candidates: {inf['process_candidates']} by kind {inf['candidates_by_kind']}, "
        f"by confidence {inf['candidates_by_confidence']}",
        "",
        "Candidates are repeated patterns, not confirmed processes. Their labels are text",
        "taken from the messages; no purpose, owner or department is assumed.",
        "",
        "### Possible address aliases (not merged)",
        "",
        f"{inf.get('possible_address_aliases', 0)} address pairs may belong to one person, by confidence "
        f"{inf.get('possible_address_aliases_by_confidence', {})}. No header in the corpus states that two",
        "addresses are one person, so nothing is merged and every count stays per address. Medium needs an",
        "Exchange name in the sender's own X-From or two senders under the same full name; a name pattern",
        "alone stays low. The pairs are not listed in this report. Each pair, with every signal's evidence",
        "and counter-evidence, is in `participants.json`, which is regenerated locally and not published.",
        "",
        f"### Top {min(top, len(candidates))} process candidates",
        "",
    ]
    for candidate in candidates[:top]:
        o = candidate["observed"]
        core = o["core_participants"]
        anchors = sum(1 for p in core if p["mailbox_anchor"])
        core_text = (
            f"{len(core)} above 50% of occurrences (domains: {_domains(p['address'] for p in core)}"
            + (f"; {anchors} mailbox anchor{'s' if anchors != 1 else ''}" if anchors else "")
            + ")"
            if core
            else "none above 50%"
        )
        lines += [
            f"#### {candidate['label']} ({candidate['kind']}, {candidate['candidate_id']})",
            "",
            f"- Confidence: **{candidate['confidence']}** (score {candidate['confidence_score']}): "
            + "; ".join(candidate["confidence_reasons"]),
            f"- Observed: {o['occurrences']} occurrences, {o['messages']} messages, "
            f"{o['active_months']} months, {o['first_date']} to {o['last_date']}, cadence {o['cadence']['label']}",
            f"- Core participants: {core_text}",
            *(
                [f"- Stated frequency: {o['stated_frequency']['note']}"]
                if o.get("stated_frequency")
                else []
            ),
            f"- Inference: {candidate['inference']}",
            "- Evidence (first 3 of {}):".format(len(candidate["evidence"])),
        ]
        lines += [f"  - {_cite(ref)}" for ref in candidate["evidence"][:3]]
        lines.append("")
    # Safety net: no address survives outside citation lines, whatever the
    # text above contains (confidence reasons name participants, for example).
    lines = [line if line.startswith("  - `") else redact_addresses(line) for line in lines]
    return "\n".join(lines).rstrip() + "\n"


def analyze(
    inventory: Path,
    output_dir: Path,
    force: bool = False,
    manual_dir: Path | None = None,
    corpus_dir: Path | None = None,
) -> dict:
    """Run every analysis. ``manual_dir`` holds the hand-curated case files;
    without it, the case outputs are written empty. ``corpus_dir`` holds the
    raw messages; without it, opportunities.json is written as skipped,
    because its citations cannot be checked against the raw files."""
    inventory = inventory.resolve()
    output_dir = output_dir.resolve()
    if inventory.parent == output_dir and inventory.name in OUTPUT_FILES + ["manifest.json"]:
        raise ValueError("the output directory would overwrite the inventory")
    output_dir.mkdir(parents=True, exist_ok=True)

    inventory_hash = _sha256_file(inventory)
    manual_dir = manual_dir.resolve() if manual_dir is not None else None
    manual_inputs = cases.manual_hashes(manual_dir)
    corpus_dir = corpus_dir.resolve() if corpus_dir is not None else None
    if corpus_dir is not None and not corpus_dir.is_dir():
        raise FileNotFoundError(f"corpus directory not found: {corpus_dir}")
    raw_checked = corpus_dir is not None
    if not force and _manifest_is_current(output_dir, inventory_hash, manual_inputs, raw_checked):
        summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
        return {"status": "up_to_date", "output_dir": str(output_dir), **summary}

    records = loader.read_inventory(inventory)
    cache = _load_feature_cache(output_dir / "messages.jsonl")
    messages, load_stats = loader.build_messages(records, cache)

    thread_list, membership = threads.analyze_threads(messages)
    for message in messages:
        message["thread_id"] = membership[message["path"]]

    people = participants.analyze_participants(messages)
    edges = participants.analyze_relationships(messages)
    domains = participants.domain_counts(messages)
    anchors = participants.mailbox_anchors(messages)
    aliases = participants.alias_candidates(messages)
    subject_data = subjects.analyze_subjects(messages, membership)
    freq = frequency.analyze_frequency(messages)
    candidates = patterns.find_candidates(messages, thread_list, membership)

    summary = build_summary(
        load_stats, messages, thread_list, people, edges, domains, subject_data, freq, candidates, aliases
    )
    summary["evidence_citations_checked"] = check_evidence(
        [thread_list, people, edges, domains, anchors, aliases, subject_data, freq, candidates], messages
    )

    # Body extraction reads the inventory records, which hold the message text.
    # It is validated in full before any output is written. Its citations are
    # counted in extraction_summary.json, so summary.json is unchanged.
    extracted, flow_review = extract.extract_all(records)
    spans_checked = extract.validate_spans(extracted + flow_review, records)
    extraction_citations = check_evidence([extracted, flow_review], messages)
    extraction_summary = extract.summarize(extracted, flow_review, spans_checked, extraction_citations)

    # Operational cases. The manual files are read, never written; hashes are
    # taken again after reading, so a file edited during the run is caught.
    manual = cases.load_manual(manual_dir) if manual_dir is not None else {"evidence": [], "group_of": {}, "effort": []}
    if cases.manual_hashes(manual_dir) != manual_inputs:
        raise RuntimeError("a manual input file changed during the run")
    case_list, case_links = cases.build_cases(manual, records, messages, thread_list, extracted, candidates)
    case_spans = cases.validate_cases(case_list, case_links, records, messages, thread_list, extracted, candidates)
    case_citations = check_evidence([case_list, case_links], messages)
    case_summary = cases.summarize(case_list, case_links, manual, manual_inputs, case_spans, case_citations)

    # Opportunities. Every citation is checked against the raw file and the
    # inventory inside the module, and again here against the analyzed messages.
    opportunity_doc = opportunities.build_opportunities(
        corpus_dir=corpus_dir, records=records, messages=messages, thread_list=thread_list,
        candidates=candidates, case_list=case_list, case_links=case_links, manual=manual, anchors=anchors,
    )
    check_evidence(opportunity_doc["opportunities"], messages)

    # Publication masking of reviewed terms, after every check above ran on the
    # unmasked records (privacy_guard.mask_published). Counts go to the summaries.
    published_extracted, masked_extracted = mask_published(extracted)
    published_flow_review, masked_flow_review = mask_published(flow_review)
    published_cases, masked_cases = mask_published(case_list)
    published_links, masked_links = mask_published(case_links)
    extraction_summary["publication_masking"] = _sum_counts(masked_extracted, masked_flow_review)
    case_summary["publication_masking"] = _sum_counts(masked_cases, masked_links)

    # Publication masking of commercial identifiers (meter, contract and deal
    # numbers, and the meter numbers inside reviewer case ids), after every
    # check above ran on the original records (commercial_ids). Masked spans
    # keep path, Message-ID, field and offsets. The case id table is in memory only.
    public = commercial_ids.PublicMask((row["case_id"], row["case_name"]) for row in manual["evidence"])

    def commercial(node):
        before = dict(public.counts)
        out = public.publish(node)
        return out, {k: v - before.get(k, 0) for k, v in sorted(public.counts.items()) if v - before.get(k, 0)}

    published_extracted, commercial_extracted = commercial(published_extracted)
    published_flow_review, commercial_flow_review = commercial(published_flow_review)
    published_cases, commercial_cases = commercial(published_cases)
    published_links, commercial_links = commercial(published_links)
    published_opportunities, commercial_opportunities = commercial(opportunity_doc)
    published_case_summary, commercial_case_summary = commercial(case_summary)
    published_extraction_summary, commercial_extraction_summary = commercial(extraction_summary)
    published_summary, _ = commercial(summary)
    published_extraction_summary["publication_masking"]["commercial_identifiers"] = _union_counts(
        commercial_extracted, commercial_flow_review, commercial_extraction_summary)
    published_case_summary["publication_masking"]["commercial_identifiers"] = _union_counts(
        commercial_cases, commercial_links, commercial_case_summary)
    published_opportunities["publication_masking"] = {"commercial_identifiers": commercial_opportunities}
    published_case_summary["publication_masking"]["case_ids_renamed"] = public.renamed_case_ids
    report_text = public.text(render_report(summary, candidates, people, subject_data, aliases=aliases))

    contents = {
        "messages.jsonl": _jsonl(messages),
        "threads.jsonl": _jsonl(thread_list),
        "participants.json": _json(
            {
                "participants": people,
                "domains": domains,
                "mailbox_anchors": anchors,
                "alias_candidates": aliases,
            }
        ),
        "relationships.json": _json({"relationships": edges}),
        "subjects.json": _json(subject_data),
        "frequency.json": _json(freq),
        "process_candidates.json": _json({"criteria": patterns.CRITERIA, "candidates": candidates}),
        "summary.json": _json(published_summary),
        "report.md": report_text,
        "extractions.jsonl": _jsonl(published_extracted),
        "flow_review.jsonl": _jsonl(published_flow_review),
        "extraction_summary.json": _json(published_extraction_summary),
        "cases.json": _json({"support_scope": cases.SUPPORT_SCOPE, "cases": published_cases}),
        "case_links.jsonl": _jsonl(published_links),
        "case_summary.json": _json(published_case_summary),
        "opportunities.json": _json(published_opportunities),
    }
    # Last gate before anything is written: no versioned output may hold an
    # original mailbox name or a reviewed term. Rule names only in the error.
    guard = Guard(MailboxMap.from_corpus(corpus_dir).original_ids()) if corpus_dir is not None else NO_MAILBOXES
    for name in OUTPUT_FILES:
        if name not in LOCAL_ONLY_OUTPUTS:
            rules = guard.findings(contents[name]) + commercial_ids.findings(contents[name])
            if public.original_case_id_found(contents[name]):
                rules.append("original_case_id")
            if rules:
                raise RuntimeError(f"{name} trips the publication guard: {rules}")
    for name in OUTPUT_FILES:
        _write(output_dir / name, contents[name])

    manifest = {
        "code_version": code_version(),
        "inventory": inventory.name,
        "inventory_sha256": inventory_hash,
        "criteria": patterns.CRITERIA,
        "extraction_config": extract.EXTRACTION_CONFIG,
        "case_config": cases.CASE_CONFIG,
        "manual_inputs": manual_inputs,
        "opportunity_config": opportunities.OPPORTUNITY_CONFIG,
        "raw_corpus_checked": raw_checked,
        "outputs": {name: hashlib.sha256(contents[name].encode("utf-8")).hexdigest() for name in OUTPUT_FILES},
    }
    # Written last: an interrupted run never leaves a manifest that claims success.
    if guard.findings(_json(manifest)) or commercial_ids.findings(_json(manifest)):
        raise RuntimeError(f"manifest.json trips the publication guard: {guard.findings(_json(manifest))}")
    _write(output_dir / "manifest.json", _json(manifest))

    return {
        "status": "analyzed",
        "output_dir": str(output_dir),
        "features_reused": load_stats["features_reused"],
        "features_computed": load_stats["features_computed"],
        **published_summary,
        "extraction": {k: v for k, v in published_extraction_summary.items() if k != "config"},
        "cases": {k: v for k, v in published_case_summary.items() if k not in ("config", "manual_inputs")},
        "opportunities": {
            "status": published_opportunities["status"],
            "count": len(published_opportunities["opportunities"]),
            "validation": published_opportunities["validation"],
        },
    }


# Outputs kept out of version control: they hold addresses, display names,
# subjects and communication graphs from the corpus. They are regenerated
# locally, and verify() checks them against the versioned manifest.
LOCAL_ONLY_OUTPUTS = [
    "messages.jsonl",
    "threads.jsonl",
    "participants.json",
    "relationships.json",
    "subjects.json",
    "frequency.json",
    "process_candidates.json",
]


def verify(inventory: Path, output_dir: Path, manual_dir: Path | None = None, corpus_dir: Path | None = None) -> dict:
    """Regenerate every output in a temporary directory and compare it with the
    manifest in ``output_dir``. Nothing in ``output_dir`` is written.

    Checks the inventory hash, the manual file hashes, the code version and
    the three configurations, then the SHA-256 of every regenerated output and
    the regenerated manifest itself. Outputs present in ``output_dir`` must also
    match the manifest; absent ones (the local-only outputs in a fresh clone)
    are reported as absent, not as failures.
    """
    output_dir = output_dir.resolve()
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"no manifest to verify against: {manifest_path}")
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    manual = manual_dir.resolve() if manual_dir is not None else None
    corpus = corpus_dir.resolve() if corpus_dir is not None else None

    inputs = {
        "inventory_sha256": _sha256_file(inventory.resolve()) == manifest.get("inventory_sha256"),
        "manual_inputs": cases.manual_hashes(manual) == manifest.get("manual_inputs"),
        "code_version": code_version() == manifest.get("code_version"),
        "criteria": patterns.CRITERIA == manifest.get("criteria"),
        "extraction_config": extract.EXTRACTION_CONFIG == manifest.get("extraction_config"),
        "case_config": cases.CASE_CONFIG == manifest.get("case_config"),
        "opportunity_config": opportunities.OPPORTUNITY_CONFIG == manifest.get("opportunity_config"),
        "raw_corpus_checked": (corpus is not None) == manifest.get("raw_corpus_checked"),
    }
    expected = manifest.get("outputs", {})
    with tempfile.TemporaryDirectory(prefix="observation-verify-") as work:
        analyze(inventory, Path(work), force=True, manual_dir=manual, corpus_dir=corpus)
        regenerated = {name: _sha256_file(Path(work) / name) for name in OUTPUT_FILES}
        manifest_identical = (Path(work) / "manifest.json").read_bytes() == manifest_bytes

    outputs = {}
    for name in OUTPUT_FILES:
        local = output_dir / name
        outputs[name] = {
            "expected_sha256": expected.get(name),
            "regenerated_matches": regenerated[name] == expected.get(name),
            "local_copy": "absent" if not local.exists()
            else "matches" if _sha256_file(local) == expected.get(name) else "differs",
            "versioned": name not in LOCAL_ONLY_OUTPUTS,
        }
    ok = (
        all(inputs.values())
        and manifest_identical
        and set(expected) == set(OUTPUT_FILES)
        and all(o["regenerated_matches"] and o["local_copy"] != "differs" for o in outputs.values())
    )
    return {
        "status": "verified" if ok else "mismatch",
        "manifest": str(manifest_path),
        "inputs": inputs,
        "regenerated_manifest_identical": manifest_identical,
        "outputs": outputs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze the email inventory deterministically.")
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--manual-dir", type=Path, default=DEFAULT_MANUAL_DIR,
                        help="hand-curated case files, read only (default: data/manual)")
    parser.add_argument("--no-manual", action="store_true", help="skip the case files; case outputs are empty")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR,
                        help="raw messages, read only; opportunity citations are checked against them (default: corpus)")
    parser.add_argument("--no-corpus", action="store_true",
                        help="skip the raw-file checks; opportunities.json is written as skipped")
    parser.add_argument("--force", action="store_true", help="re-run even if outputs are current")
    parser.add_argument(
        "--verify", action="store_true",
        help="regenerate in a temporary directory and compare every output with the manifest in --output-dir; "
        "writes nothing; exit status 1 on any mismatch",
    )
    args = parser.parse_args(argv)

    if not args.inventory.is_file():
        parser.error(f"inventory not found: {args.inventory} (run observation-ingest first)")

    manual_dir = None if args.no_manual else args.manual_dir
    corpus_dir = None if args.no_corpus else args.corpus
    if corpus_dir is not None and not corpus_dir.is_dir():
        parser.error(f"corpus not found: {corpus_dir} (pass --corpus PATH or --no-corpus)")
    if args.verify:
        result = verify(args.inventory, args.output_dir, manual_dir=manual_dir, corpus_dir=corpus_dir)
        json.dump(result, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0 if result["status"] == "verified" else 1
    result = analyze(args.inventory, args.output_dir, force=args.force, manual_dir=manual_dir, corpus_dir=corpus_dir)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
