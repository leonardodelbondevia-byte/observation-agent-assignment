"""Publish a complete, validated run to output/observe/. All or nothing.

Everything is built and checked in memory first. The manifest is written last,
and a version that is about to be replaced is copied to the local state before.
"""
from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter
from pathlib import Path

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.artifacts import privacy
from observation_agent.observe import config, drafts, effort, scoring
from observation_agent.observe.flow import Flow
from observation_agent.observe.store import now, sha256_file, to_json, write_atomic

SCHEMA_VERSION = 1
WITHHELD = "withheld_review"
SCOPE = ("Recurring work that agents observed in the archive, with quotes that code checked against the raw messages. "
         "Each count is a floor: it holds only occurrences that were quoted and validated. Hours and dollars are "
         "hypotheses built on unvalidated minutes per occurrence. Nothing here is a measured or proven saving.")


class PublishError(RuntimeError):
    """The run may not be published. The message holds codes only."""


def apply_review(documents: list[dict], written: dict[str, dict], findings: list[dict]) -> tuple[list[dict], dict, dict]:
    """Withhold what the reviewer blocked, and a draft that repeats any of it.

    The reviewer reads every line of a draft too, so a draft survives a blocked
    quote only when none of its own lines is blocked and it repeats nothing.
    """
    blocked: dict[str, set[str]] = {}
    for f in findings:
        if f["severity"] == "block":
            oid, ref = f["ref"].split(":", 1)
            blocked.setdefault(oid, set()).add(ref)
    counts = {"quotes_withheld": 0, "texts_removed": 0, "opportunities_withheld": 0, "drafts_withheld": 0,
              "marked_for_review": sum(f["severity"] == "review" for f in findings)}
    kept, kept_drafts = [], {}
    for document in copy.deepcopy(documents):
        oid = document["opportunity_id"]
        refs = blocked.get(oid, set())
        gone = []
        for e in document["evidence"]:
            if e["evidence_id"] in refs and e["quote"]:
                gone.append(e["quote"]["text"])
                e["quote"], e["quote_status"] = None, WITHHELD
        stalls = [s for i, s in enumerate(document["stalls"], 1) if f"stall{i}" not in refs]
        removed = [s for i, s in enumerate(document["stalls"], 1) if f"stall{i}" in refs]
        withheld = gone + [s["reason"] for s in removed]
        withheld += [e["quote"]["text"] for s in removed for e in s["evidence"] if e["quote"]]
        questions = [q for i, q in enumerate(document["open_questions"], 1) if f"question{i}" not in refs]
        counts["quotes_withheld"] += len(gone)
        counts["texts_removed"] += len(document["stalls"]) - len(stalls) + len(document["open_questions"]) - len(questions)
        document["stalls"], document["open_questions"] = stalls, questions
        for e in (e for s in stalls for e in s["evidence"]):    # the same words may also support a stall
            if e["quote"] and any(g in e["quote"]["text"] or e["quote"]["text"] in g for g in gone):
                e["quote"], e["quote_status"] = None, WITHHELD
        has_draft = oid in written
        if refs & {"name", "description"} or scoring.missing_support(document):
            counts["opportunities_withheld"] += 1
            counts["drafts_withheld"] += has_draft
            continue
        kept.append(document)
        if has_draft and (any(r.startswith("draft") for r in refs)
                          or drafts.repeats(written[oid]["markdown"], withheld)):
            counts["drafts_withheld"] += 1
        elif has_draft:
            kept_drafts[oid] = written[oid]
    return kept, kept_drafts, counts


def withhold_at_signs(documents: list[dict], names: dict) -> int:
    """Withhold, in place, each quote whose only finding is an "@" (a price, a place or a time).

    Path, Message-ID and position stay. A quote with any other finding is left
    alone, so check_text still stops the publication.
    """
    count = 0
    for document in documents:
        for e in document["evidence"] + [e for s in document["stalls"] for e in s["evidence"]]:
            if e["quote"] and privacy.text_rules(e["quote"]["text"], names) == [privacy.AT_SIGN_RULE]:
                e["withheld_span"] = {k: e["quote"][k] for k in ("field", "start", "end")}
                e["quote"], e["quote_status"] = None, "withheld_privacy"
                count += 1
        if scoring.missing_support(document):
            raise PublishError("too_few_quotes_after_withholding")
    return count


def check_quotes(documents: list[dict], flow: Flow) -> int:
    """Every published citation again, from the published text back to the raw file."""
    sources, checked = flow.checker.sources, 0
    for document in documents:
        for e in document["evidence"] + [e for s in document["stalls"] for e in s["evidence"]]:
            try:
                sources.check_message_id(e["path"], e["message_id"])
            except op.OpportunityError:
                raise PublishError("citation_check_failed") from None
            if e["quote"]:
                original = sources.original_quote(e["path"], e["quote"])
                if original is None or sources.raw_quote_check(e["path"], original) is None:
                    raise PublishError("quote_check_failed")
            checked += 1
    return checked


def report(document: dict) -> str:
    totals = document["totals"]
    lines = ["# Observed processes", "", document["scope"], "",
             f"Estimated handling effort, all opportunities: {totals['hours_per_month']['base']} hours and "
             f"${totals['usd_per_month']['base']} per month (range ${totals['usd_per_month']['low']} to "
             f"${totals['usd_per_month']['high']}). Hypothesis, not a proven saving.", "",
             "| Rank | Process | Occurrences | Frequency | Hours/month | USD/month | Confidence |",
             "|---:|---|---:|---|---:|---:|---|"]
    for o in document["opportunities"]:
        lines.append(f"| {o['rank']} | {o['name'].replace('|', '/')} | {o['occurrences']} | {o['frequency']['basis']} | "
                     f"{o['estimate']['hours_per_month']['base']} | {o['estimate']['usd_per_month']['base']} | "
                     f"{o['confidence']} |")
    for o in document["opportunities"]:
        lines += ["", f"## {o['rank']}. {o['name']}", "", o["description"], ""]
        lines += [f"- Waits: {s['reason']}" for s in o["stalls"]]
        shown = [e for e in o["evidence"] if e["quote"] and e["role"] == "occurrence"][:3]
        lines += [f"- {e['evidence_id']} `{e['path']}`: {' '.join(e['quote']['text'].split())}"
                  for e in shown]
    return "\n".join(lines) + "\n"
def check_text(files: dict[str, str], message_ids: set[str], names: dict) -> None:
    """The production privacy rules over every file. The error names files and rules only."""
    bad = []
    for name, text in files.items():
        if name.endswith(".md"):
            found = privacy.markdown_findings(text, message_ids, names)[0]
        else:
            rows = [json.loads(line) for line in text.splitlines()] if name.endswith(".jsonl") else json.loads(text)
            found = privacy.json_findings(rows, names)[0]
        rules = sorted({r for f in found for r in f["rules"]} | set(commercial_ids.findings(text)))
        if rules:
            bad.append(f"{name}:{'+'.join(rules)}")
    if bad:
        raise PublishError("privacy_check_failed " + ", ".join(sorted(bad)))


def cited_ids(documents: list[dict]) -> set[str]:
    return {e["message_id"] for d in documents for e in d["evidence"]}


def build(flow: Flow) -> dict[str, str]:
    """Every file to publish, checked. Raises instead of returning a partial run."""
    if flow.stage().name != "publish":
        raise PublishError("run_is_not_complete")
    planned = {b["batch_id"] for b in flow.plan["batches"]}
    coverage = flow.plan["coverage"]
    delivered = {c["path"] for c in coverage if c.get("batches") and set(c["batches"]) <= planned}
    covered = delivered | {c["path"] for c in coverage if c.get("duplicate_of") in delivered}
    if covered != {r["path"] for r in flow.records}:
        raise PublishError("coverage_is_not_complete")

    scored = flow.scored
    documents, written, review = apply_review(scored["opportunities"], flow.accepted_drafts(), flow.findings())
    if not documents:
        raise PublishError("no_opportunity_with_enough_evidence")
    review["quotes_withheld_at_sign"] = withhold_at_signs(documents, flow.checker.names)
    # Ranks and totals again, over what is really published.
    for rank, document in enumerate(documents, 1):
        document["rank"] = rank
        draft = written.get(document["opportunity_id"])
        document["draft"] = f"drafts/{document['opportunity_id']}/{draft['artifact']}.md" if draft else None
    synthesis = flow.store.result(flow.synthesis_item().key)
    exact = {d["opportunity_id"]: (d, more) for d, more in
             (flow.scorer.opportunity(p, flow.refs) for p in synthesis["processes"])}
    totals = scoring.Scorer.totals([exact[d["opportunity_id"]] for d in documents])
    checked = check_quotes(documents, flow)

    counts, dropped = Counter(), Counter()
    for key in planned:
        result = flow.store.result(key)
        counts.update(result["counts"])
        dropped.update(result["dropped"])
    main = {
        "schema_version": SCHEMA_VERSION, "scope": SCOPE, "rate_usd_per_hour": effort.RATE_USD_PER_HOUR,
        "effort_basis": effort.BASIS, "minutes_per_occurrence": {k: list(v) for k, v in effort.MINUTES.items()},
        "thresholds": {"min_occurrences": config.MIN_OCCURRENCES, "min_days": config.MIN_DAYS,
                       "min_shown_quotes": config.MIN_SHOWN_QUOTES,
                       "draft_min_occurrences": config.DRAFT_MIN_OCCURRENCES,
                       "draft_min_shown_quotes": config.DRAFT_MIN_SHOWN_QUOTES, "max_drafts": config.MAX_DRAFTS},
        "totals": totals,
        "validation": {"files_covered": len(covered), "batches": len(planned), **dict(sorted(counts.items())),
                       "dropped": dict(sorted(dropped.items())), "processes_proposed": scored["processes_proposed"],
                       "observations_unassigned": scored["observations_unassigned"], "excluded": scored["excluded"],
                       "privacy_review": review, "published_citations_checked": checked},
        "opportunities": documents,
    }
    files = {"opportunities.json": to_json(main), "report.md": report(main), "coverage.json": to_json(
        {"files": len(covered), "messages": coverage, "quoted_segments_omitted": flow.plan["omissions"]})}
    for oid, draft in written.items():
        title, _, rest = draft["markdown"].partition("\n")
        files[f"drafts/{oid}/{draft['artifact']}.md"] = f"{title}\n\n{drafts.NOTICE}{rest}"
    check_text(files, cited_ids(documents), flow.checker.names)
    return files


def publish(flow: Flow) -> dict:
    files = build(flow)
    totals = json.loads(files["opportunities.json"])["totals"]
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()
    out = flow.paths.output
    if (out / "manifest.json").is_file():
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        if manifest["content_sha256"] == digest and not problems_on_disk(out):
            return {"status": "up_to_date", "totals": totals}
        keep_previous(flow, manifest)
    flow.store.log("published", content_sha256=digest)
    files["run_log.jsonl"] = "".join(json.dumps(r, sort_keys=True) + "\n" for r in flow.store.ledger())
    check_text({"run_log.jsonl": files["run_log.jsonl"]}, set(), flow.checker.names)
    for name, text in files.items():
        write_atomic(out / name, text)
    write_atomic(out / "manifest.json", to_json({
        "schema_version": SCHEMA_VERSION, "published_at": now(), "content_sha256": digest,
        "inventory_sha256": flow.plan["inventory_sha256"],
        "outputs": {n: hashlib.sha256(t.encode("utf-8")).hexdigest() for n, t in sorted(files.items())}}))
    return {"status": "published", "files": len(files) + 1, "drafts": sum(n.startswith("drafts/") for n in files),
            "totals": totals}


def keep_previous(flow: Flow, manifest: dict) -> None:
    """Copy the version on disk to the local state; its drafts then make room for the new ones."""
    out, target = flow.paths.output, flow.store.base / "published" / manifest["content_sha256"][:12]
    for name in [*manifest["outputs"], "manifest.json"]:
        file = out / name
        if file.is_file():
            write_atomic(target / name, file.read_text(encoding="utf-8"))
            if name.startswith("drafts/"):
                file.unlink()


def problems_on_disk(out: Path) -> list[str]:
    if not (out / "manifest.json").is_file():
        return ["manifest_missing"]
    listed = json.loads((out / "manifest.json").read_text(encoding="utf-8"))["outputs"]
    found = [f"missing:{n}" for n in listed if not (out / n).is_file()]
    found += [f"changed:{n}" for n, sha in listed.items() if (out / n).is_file() and sha256_file(out / n) != sha]
    on_disk = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} - {"manifest.json"}
    return found + [f"not_listed:{n}" for n in sorted(on_disk - set(listed))]


def verify(flow: Flow) -> dict:
    """Check the published files: hashes, every citation against the raw files, privacy. Writes nothing."""
    out = flow.paths.output
    found = problems_on_disk(out)
    checked = 0
    if not found:
        documents = json.loads((out / "opportunities.json").read_text(encoding="utf-8"))["opportunities"]
        names = json.loads((out / "manifest.json").read_text(encoding="utf-8"))["outputs"]
        try:
            checked = check_quotes(documents, flow)
            check_text({n: (out / n).read_text(encoding="utf-8") for n in names}, cited_ids(documents), flow.checker.names)
        except PublishError as error:
            found.append(str(error))
    return {"status": "verified" if not found else "failed", "problems": found, "citations_checked": checked}
