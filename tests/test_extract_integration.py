"""Extraction inside the analysis pipeline, and on real corpus messages.

The pipeline tests run a small synthetic corpus through the real ingestion
step. The real-message tests copy selected files from corpus/ through the same
step, so they exercise the actual parser, inventory schema and extractors.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from observation_agent import commercial_ids
from observation_agent.analysis import extract, loader, pipeline
from observation_agent.analysis.pipeline import OUTPUT_FILES, analyze
from observation_agent.corpus_paths import MailboxMap
from observation_agent.ingest import ingest

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "corpus"
METADATA_OUTPUTS = [
    "messages.jsonl", "threads.jsonl", "participants.json", "relationships.json", "subjects.json",
    "frequency.json", "process_candidates.json", "summary.json", "report.md",
]
EXTRACTION_OUTPUTS = ["extractions.jsonl", "flow_review.jsonl", "extraction_summary.json"]


def write_mail(path: Path, *, subject: str, body: str, message_id: str, day: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"Message-ID: {message_id}\nDate: Mon, {day} Jan 2001 08:00:00 -0600\nFrom: ops@example.com\n"
        f"To: desk@example.com\nSubject: {subject}\nX-From: Ops Desk\nX-Folder: Inbox\n\n{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def inventory(tmp_path):
    corpus = tmp_path / "corpus"
    write_mail(corpus / "ops" / "1.", subject="Meter 226681", message_id="<m1@example.com>", day=1,
               body="The meter flowed:\n1/5/99 1,000\n1/6/99 2,500\n")
    write_mail(corpus / "ops" / "2.", subject="Deal 120000", message_id="<m2@example.com>", day=2,
               body="Is there another deal to replace deal #856909?")
    write_mail(corpus / "ops" / "3.", subject="FW: volumes", message_id="<m3@example.com>", day=3,
               body="See below.\n\n-----Original Message-----\nFrom: field\n\nWe measured 556 MMBtu at meter 8826.")
    write_mail(corpus / "ops" / "4.", subject="Lunch", message_id="<m4@example.com>", day=4,
               body="Lunch on Friday?")
    path = tmp_path / "cache" / "inventory.jsonl"
    ingest(corpus, path)
    return path


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_pipeline_writes_validated_extractions_with_provenance(inventory, tmp_path):
    out = tmp_path / "analysis"
    result = analyze(inventory, out)
    for name in EXTRACTION_OUTPUTS:
        assert (out / name).exists()

    records = {r["path"]: r for r in read_jsonl(inventory)}
    extracted = read_jsonl(out / "extractions.jsonl")
    review = read_jsonl(out / "flow_review.jsonl")
    for item in extracted + review:
        source = records[item["path"]]
        assert item["message_id"] == source["message_id"]
        for span in item["evidence"]:
            # Published spans are verbatim, or masked from the text at the same offsets.
            assert commercial_ids.original_span(source[span["field"]], span) is not None

    flows = [r for r in extracted if r["extraction_type"] == "flow"]
    assert [(f["path"], f["value"]["total_volume_mmbtu"]) for f in flows] == [("mailbox_01/1.", 3500.0)]
    question = next(r for r in extracted if r["extraction_type"] == "relation")
    assert question["evidence_status"] == "hypothesis"
    # The quoted MMBtu figure is listed for review only, flagged as quoted.
    assert [(r["path"], r["kind"], r["in_quoted_text"]) for r in review] == [("mailbox_01/3.", "flow_format_unrecognized", True)]

    summary = json.loads((out / "extraction_summary.json").read_text())
    assert summary["spans_validated"] == sum(len(i["evidence"]) for i in extracted + review)
    assert summary["citations_validated"] == len(extracted) + len(review)
    assert result["extraction"]["extractions"] == len(extracted)


def test_extraction_leaves_the_metadata_outputs_unchanged(inventory, tmp_path, monkeypatch):
    with_extraction = tmp_path / "with"
    analyze(inventory, with_extraction)
    monkeypatch.setattr(extract, "extract_all", lambda records: ([], []))
    without = tmp_path / "without"
    analyze(inventory, without)
    for name in METADATA_OUTPUTS:
        assert (with_extraction / name).read_bytes() == (without / name).read_bytes(), name


def test_forced_rerun_is_byte_identical_and_skipped_when_current(inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(inventory, out)
    first = {name: (out / name).read_bytes() for name in OUTPUT_FILES}
    assert analyze(inventory, out)["status"] == "up_to_date"
    analyze(inventory, out, force=True)
    assert {name: (out / name).read_bytes() for name in OUTPUT_FILES} == first


def test_a_bad_span_stops_the_run_before_any_output(inventory, tmp_path, monkeypatch):
    real = extract.extract_all

    def tampered(records):
        extracted, review = real(records)
        extracted[0]["evidence"][0]["text"] = "not in the message"
        return extracted, review

    monkeypatch.setattr(extract, "extract_all", tampered)
    out = tmp_path / "analysis"
    with pytest.raises(ValueError, match="span does not match"):
        analyze(inventory, out)
    assert not any((out / name).exists() for name in OUTPUT_FILES + ["manifest.json"])


def test_code_version_covers_every_extraction_source(monkeypatch):
    seen = []
    monkeypatch.setattr(loader, "_source_digest", lambda *names: seen.extend(names) or "x")
    pipeline.code_version()
    required = {"analysis/extract.py", "entities.py", "relations.py", "extraction.py", "evidence.py", "parser.py"}
    assert required <= set(seen)


def test_editing_an_extractor_changes_the_code_version(tmp_path, monkeypatch):
    package = tmp_path / "observation_agent"
    shutil.copytree(loader.PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(loader, "PACKAGE_DIR", package)
    before = pipeline.code_version()
    for name in extract.EXTRACTOR_SOURCES + ("analysis/extract.py",):
        path = package / name
        original = path.read_bytes()
        path.write_bytes(original + b"\n# edited\n")
        assert pipeline.code_version() != before, name
        path.write_bytes(original)
    assert pipeline.code_version() == before


def test_changed_extraction_config_triggers_a_rerun(inventory, tmp_path, monkeypatch):
    out = tmp_path / "analysis"
    analyze(inventory, out)
    monkeypatch.setattr(extract, "EXTRACTION_CONFIG", {**extract.EXTRACTION_CONFIG, "schema_version": 99})
    assert analyze(inventory, out)["status"] == "analyzed"


# --- representative real corpus messages ----------------------------------------

REAL = [
    "mailbox_01/logistics/1346.",  # daily entries in the sender's own text
    "mailbox_01/logistics/1499.",  # single-date flow
    "mailbox_01/logistics/1988.",  # period total
    "mailbox_01/logistics/1963.",  # daily entries only inside a quoted chain
    "mailbox_01/logistics/2103.",  # deal replacement, source from the subject
    "mailbox_01/logistics/804.",   # expired deal: "is there a new deal to replace it."
    "mailbox_01/logistics/838.",   # "If so, is there another deal to replace deal #[BUSINESS_ID] ..."
    "mailbox_01/logistics/85.",    # contract termination and replacement, in a quoted chain
    "mailbox_01/logistics/2005.",  # "has recorded flow of 16 Mmbtus": unsupported format
]


@pytest.fixture(scope="module")
def real_records(tmp_path_factory):
    if not CORPUS.is_dir():
        pytest.skip("corpus/ is not available")
    # Public paths are resolved through the resolver, like every read of a raw
    # file; the copy keeps the public directory names, which map to themselves.
    mailboxes = MailboxMap.from_corpus(CORPUS)
    base = tmp_path_factory.mktemp("real")
    for name in REAL:
        target = base / "corpus" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mailboxes.real_file(CORPUS, name), target)
    ingest(base / "corpus", base / "inventory.jsonl")
    return read_jsonl(base / "inventory.jsonl")


@pytest.fixture(scope="module")
def real(real_records):
    extracted, review = extract.extract_all(real_records)
    extract.validate_spans(extracted + review, real_records)
    by_path: dict[str, list[dict]] = {}
    for item in extracted + review:
        by_path.setdefault(item["path"], []).append(item)
    return by_path


def only(items, extraction_type):
    (item,) = [i for i in items if i.get("extraction_type") == extraction_type]
    return item


def test_real_flow_formats(real):
    daily = only(real["mailbox_01/logistics/1346."], "flow")
    assert (daily["subtype"], daily["value"]["flow_days"], daily["value"]["total_volume_mmbtu"]) == ("daily_entries", 10, 203.0)
    assert daily["value"]["total_basis"] == "computed" and not daily["in_quoted_text"]

    single = only(real["mailbox_01/logistics/1499."], "flow")["value"]
    assert (single["flow_date"], single["total_volume_mmbtu"], single["total_basis"]) == ("1999-01-05", 1703.0, "stated")

    period = only(real["mailbox_01/logistics/1988."], "flow")["value"]
    assert (period["period_start"], period["period_end"], period["total_volume_mmbtu"]) == ("1999-09-05", "1999-09-06", 3962.0)
    assert period["flow_days"] is None


def test_real_quoted_flow_is_never_the_senders_statement(real):
    flow = only(real["mailbox_01/logistics/1963."], "flow")
    assert flow["in_quoted_text"] is True
    assert all(s["field"] == "body" and s["in_quoted_text"] for s in flow["evidence"])


def test_real_relations(real):
    # The deal numbers are read from the evidence spans, never written in this file:
    # the source comes from the subject, the target from the sender's own text.
    replaces = only(real["mailbox_01/logistics/2103."], "relation")
    value, spans = replaces["value"], {e["role"]: e for e in replaces["evidence"]}
    assert replaces["evidence_status"] == "inferred"
    assert (spans["source"]["field"], spans["target"]["field"]) == ("subject", "own_text")
    assert value["source_entity"] in re.findall(r"\d{5,9}", spans["source"]["text"])
    assert value["target_entity"] in re.findall(r"\d{5,9}", spans["target"]["text"])
    assert value["source_entity"] != value["target_entity"] and len(value["source_entity"]) == len(value["target_entity"]) == 6
    for path, digits in (("mailbox_01/logistics/804.", 5), ("mailbox_01/logistics/838.", 6)):
        question = only(real[path], "relation")
        assert question["subtype"] == "replacement_requested", path
        assert question["evidence_status"] == "hypothesis", path
        (target,) = question["evidence"]
        assert question["value"]["source_entity"] is None, path
        assert question["value"]["target_entity"] in re.findall(r"\d{5,9}", target["text"]), path
        assert len(question["value"]["target_entity"]) == digits, path

    contracts = [i for i in real["mailbox_01/logistics/85."] if i.get("extraction_type") == "relation"]
    assert sorted(c["subtype"] for c in contracts) == ["replaces", "terminated"]
    assert all(c["in_quoted_text"] for c in contracts)


def test_real_unsupported_flow_format_is_flagged_not_extracted(real):
    items = real["mailbox_01/logistics/2005."]
    assert not any(i.get("extraction_type") == "flow" for i in items)
    (flag,) = [i for i in items if i.get("kind") == "flow_format_unrecognized"]
    assert [c["text"] for c in flag["evidence"]][:2] == ["flow of 16", "Mmbtus"]
    assert "value" not in flag
