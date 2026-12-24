import json

import pytest

from observation_agent.analysis import pipeline
from observation_agent.analysis.pipeline import OUTPUT_FILES, analyze, check_evidence
from observation_agent.ingest import ingest


def write_mail(path, *, sender, to, subject, date, body, message_id):
    path.parent.mkdir(parents=True, exist_ok=True)
    date_line = f"Date: {date}\n" if date else ""
    path.write_text(
        f"Message-ID: {message_id}\n{date_line}From: {sender}\nTo: {to}\n"
        f"Subject: {subject}\nX-From: Sender\nX-Folder: Inbox\n\n{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def synthetic_inventory(tmp_path):
    """A small raw corpus run through the real ingestion step."""
    corpus = tmp_path / "corpus"
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
    for i, month in enumerate(months):
        write_mail(
            corpus / "ops" / "sent" / f"{i}.",
            sender="ops@example.com",
            to="desk@example.com",
            subject=f"Nomination for {i + 1}/01",
            date=f"Mon, {i + 1} {month} 2001 08:00:00 -0600",
            body=f"Nominated volume for {i + 1}/01 is {i + 1},000 MMBtu.",
            message_id=f"<nom-{i}@example.com>",
        )
    write_mail(
        corpus / "desk" / "inbox" / "1.",
        sender="desk@example.com",
        to="ops@example.com",
        subject="RE: Nomination for 1/01",
        date="Mon, 1 Jan 2001 10:30:00 -0600",
        body="Confirmed.",
        message_id="<reply-1@example.com>",
    )
    write_mail(
        corpus / "desk" / "inbox" / "2.",
        sender="desk@example.com",
        to="ops@example.com",
        subject="Undated note",
        date=None,
        body="No date on this one.",
        message_id="<undated@example.com>",
    )
    inventory = tmp_path / "cache" / "inventory.jsonl"
    ingest(corpus, inventory)
    return inventory


def test_end_to_end_outputs_and_traceability(synthetic_inventory, tmp_path):
    out = tmp_path / "analysis"
    result = analyze(synthetic_inventory, out)

    assert result["status"] == "analyzed"
    for name in OUTPUT_FILES + ["manifest.json"]:
        assert (out / name).exists(), name

    summary = json.loads((out / "summary.json").read_text())
    assert summary["observed"]["unique_messages"] == 8
    assert summary["observed"]["date_quality"] == {"missing": 1, "ok": 7}
    assert summary["inferred"]["threads"] == 7
    assert summary["evidence_citations_checked"] > 0

    candidates = json.loads((out / "process_candidates.json").read_text())["candidates"]
    nomination = next(c for c in candidates if c["label"] == "nomination for <period>")
    assert nomination["observed"]["occurrences"] == 6
    assert nomination["observed"]["messages"] == 7
    assert nomination["observed"]["occurrences_with_replies"] == 1
    assert nomination["observed"]["median_response_hours"] == 2.5

    # Every cited path exists in the inventory with the cited Message-ID.
    inventory = {
        r["path"]: r["message_id"]
        for r in map(json.loads, synthetic_inventory.read_text().splitlines())
    }
    for citation in nomination["evidence"]:
        assert inventory[citation["path"]] == citation["message_id"]

    report = (out / "report.md").read_text()
    assert "## Observed facts" in report and "## Inferred findings" in report
    assert "nomination for <period>" in report


def test_rerun_is_skipped_and_forced_rerun_is_byte_identical(synthetic_inventory, tmp_path):
    out = tmp_path / "analysis"
    inventory_before = synthetic_inventory.read_bytes()
    analyze(synthetic_inventory, out)
    snapshot = {name: (out / name).read_bytes() for name in OUTPUT_FILES + ["manifest.json"]}

    assert analyze(synthetic_inventory, out)["status"] == "up_to_date"

    forced = analyze(synthetic_inventory, out, force=True)
    assert forced["status"] == "analyzed"
    assert forced["features_reused"] == 8
    assert {name: (out / name).read_bytes() for name in snapshot} == snapshot
    # The inventory is input only.
    assert synthetic_inventory.read_bytes() == inventory_before


def test_tampered_output_or_new_code_triggers_a_rerun(synthetic_inventory, tmp_path, monkeypatch):
    out = tmp_path / "analysis"
    analyze(synthetic_inventory, out)

    (out / "report.md").write_text("edited by hand\n")
    assert analyze(synthetic_inventory, out)["status"] == "analyzed"

    monkeypatch.setattr(pipeline, "code_version", lambda: "changed")
    assert analyze(synthetic_inventory, out)["status"] == "analyzed"


def test_changed_inventory_triggers_a_rerun(synthetic_inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(synthetic_inventory, out)
    lines = synthetic_inventory.read_text().splitlines()
    synthetic_inventory.write_text("\n".join(lines[:-1]) + "\n")
    result = analyze(synthetic_inventory, out)
    assert result["status"] == "analyzed"
    assert result["observed"]["unique_messages"] == 7


def test_check_evidence_rejects_unknown_or_mismatched_citations():
    messages = [{"path": "a/1", "message_id": "<1@x>"}]
    assert check_evidence({"evidence": [{"path": "a/1", "message_id": "<1@x>"}]}, messages) == 1
    with pytest.raises(ValueError, match="unknown path"):
        check_evidence([{"path": "a/2", "message_id": "<1@x>"}], messages)
    with pytest.raises(ValueError, match="mismatch"):
        check_evidence([{"path": "a/1", "message_id": "<2@x>"}], messages)


def test_cli_reports_missing_inventory(tmp_path):
    with pytest.raises(SystemExit):
        pipeline.main(["--inventory", str(tmp_path / "missing.jsonl"), "--output-dir", str(tmp_path / "out")])


def test_changed_criteria_trigger_a_rerun(synthetic_inventory, tmp_path, monkeypatch):
    from observation_agent.analysis import patterns

    out = tmp_path / "analysis"
    analyze(synthetic_inventory, out)
    monkeypatch.setattr(patterns, "CRITERIA", {**patterns.CRITERIA, "min_occurrences": 99})
    assert analyze(synthetic_inventory, out)["status"] == "analyzed"


def test_every_aggregate_finding_carries_evidence(synthetic_inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(synthetic_inventory, out)
    frequency = json.loads((out / "frequency.json").read_text())
    people = json.loads((out / "participants.json").read_text())
    findings = (
        frequency["monthly"]
        + frequency["by_weekday_local"]
        + frequency["by_hour_local"]
        + frequency["top_senders_monthly"]
        + people["participants"]
        + people["domains"]
        + people["mailbox_anchors"]
    )
    for finding in findings:
        assert finding["finding_type"] == "observed"
        assert len(finding["evidence"]) == finding.get("messages", len(finding["evidence"]))
