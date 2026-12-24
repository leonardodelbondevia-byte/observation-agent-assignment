"""The shared report names no person, and outputs kept out of Git can be
regenerated and verified against the versioned manifest."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from observation_agent.analysis import pipeline
from observation_agent.analysis.pipeline import LOCAL_ONLY_OUTPUTS, OUTPUT_FILES, analyze, redact_addresses, verify
from observation_agent.ingest import ingest

ROOT = Path(__file__).resolve().parent.parent
ADDRESS = re.compile(r"[\w.'+-]+@[\w-]+(?:\.[\w-]+)+")


def write_mail(path: Path, *, sender: str, to: str, subject: str, day: int, body: str, x_from: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"Message-ID: <{path.parent.name}-{path.name}@example.com>\nDate: Mon, {day} Jan 2001 08:00:00 -0600\n"
        f"From: {sender}\nTo: {to}\nSubject: {subject}\nX-From: {x_from}\nX-Folder: Inbox\n\n{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def inventory(tmp_path):
    corpus = tmp_path / "corpus"
    for day in range(1, 7):
        write_mail(corpus / "ops" / f"{day}.", sender="jane.doe@example.com", to="desk@example.org",
                   subject=f"Nomination for {day}/01", day=day, body=f"Nominated volume {day},000 MMBtu.",
                   x_from="Doe, Jane </O=EXAMPLE/OU=NA/CN=RECIPIENTS/CN=Jdoe>")
    write_mail(corpus / "desk" / "1.", sender="desk@example.org", to="jdoe@example.com",
               subject="RE: Nomination for 1/01", day=1, body="Confirmed.", x_from="Desk")
    path = tmp_path / "inventory.jsonl"
    ingest(corpus, path)
    return path


def test_redact_addresses_keeps_only_the_domain():
    assert redact_addresses("+1: Jane.Doe@Example.COM takes part") == "+1: [address at example.com] takes part"
    assert redact_addresses("no address here") == "no address here"


def test_report_names_no_address_outside_citations(inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(inventory, out)
    report = (out / "report.md").read_text()
    prose = [line for line in report.splitlines() if not line.startswith("  - `")]
    assert not [line for line in prose if ADDRESS.search(line)]
    assert "jane" not in report.lower() and "doe" not in "\n".join(prose).lower()
    # Technical conclusions survive: ranks, domains, counts, candidates, aliases.
    assert "| 1 | example.org | 1 | 6 | 0 | 0 |" in report
    # jane.doe@ and jdoe@ are linked by the Exchange name: counted, not named.
    assert "| 2 | example.com | 6 | 0 | 0 | 1 |" in report
    assert "Core participants: " in report and "domains: example.com" in report
    assert "address pairs may belong to one person" in report
    # Citations still carry the corpus path and Message-ID.
    assert "- `mailbox_02/1.` <ops-1.@example.com>" in report
    # The local per-address files still hold the full findings.
    participants = json.loads((out / "participants.json").read_text())
    assert any(p["address"] == "jane.doe@example.com" for p in participants["participants"])


def test_verify_passes_without_writing_and_without_local_only_files(inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(inventory, out)
    for name in LOCAL_ONLY_OUTPUTS:
        (out / name).unlink()
    before = sorted(p.name for p in out.iterdir())

    result = verify(inventory, out)
    assert result["status"] == "verified"
    assert all(result["inputs"].values()) and result["regenerated_manifest_identical"]
    assert {n for n, o in result["outputs"].items() if o["local_copy"] == "absent"} == set(LOCAL_ONLY_OUTPUTS)
    assert all(o["regenerated_matches"] for o in result["outputs"].values())
    assert sorted(p.name for p in out.iterdir()) == before

    # A normal run restores them byte for byte.
    analyze(inventory, out)
    assert verify(inventory, out)["status"] == "verified"
    assert all(o["local_copy"] == "matches" for o in verify(inventory, out)["outputs"].values())


def test_verify_detects_edited_outputs_inputs_and_manifest(inventory, tmp_path):
    out = tmp_path / "analysis"
    analyze(inventory, out)

    (out / "report.md").write_text("edited\n")
    result = verify(inventory, out)
    assert result["status"] == "mismatch" and result["outputs"]["report.md"]["local_copy"] == "differs"
    analyze(inventory, out, force=True)

    manifest = json.loads((out / "manifest.json").read_text())
    manifest["outputs"]["extractions.jsonl"] = "0" * 64
    (out / "manifest.json").write_text(json.dumps(manifest))
    result = verify(inventory, out)
    assert result["status"] == "mismatch" and not result["outputs"]["extractions.jsonl"]["regenerated_matches"]
    analyze(inventory, out, force=True)

    lines = inventory.read_text().splitlines()
    inventory.write_text("\n".join(lines[:-1]) + "\n")
    assert verify(inventory, out)["inputs"]["inventory_sha256"] is False


def test_verify_cli_exit_status(inventory, tmp_path, capsys):
    out = tmp_path / "analysis"
    analyze(inventory, out)
    assert pipeline.main(["--inventory", str(inventory), "--output-dir", str(out), "--no-manual", "--no-corpus", "--verify"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "verified"
    (out / "summary.json").write_text("{}\n")
    assert pipeline.main(["--inventory", str(inventory), "--output-dir", str(out), "--no-manual", "--no-corpus", "--verify"]) == 1


def test_gitignore_keeps_exactly_the_local_only_outputs_out():
    ignored = {
        line.strip() for line in (ROOT / ".gitignore").read_text().splitlines()
        if line.strip().startswith("data/analysis/")
    }
    assert ignored == {f"data/analysis/{name}" for name in LOCAL_ONLY_OUTPUTS}
    assert set(LOCAL_ONLY_OUTPUTS) < set(OUTPUT_FILES)
