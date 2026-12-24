"""A small synthetic project for the /observe tests, and scripted agent answers.

The answers stand in for a subagent in tests only; nothing here is an output."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from observation_agent import ingest
from observation_agent.analysis import pipeline
from analysis_fixtures import BASE

PERSON = "Zelda Quimby"     # fictitious


def body(i: int) -> str:
    return (f"Please send the daily volume report {i} to the scheduling desk.\n"
            f"The report is late again, still waiting on the plant.\n"
            f"Ask {PERSON} about item {i}.\nMeter 98{i:03d} was corrected today.\n")


def write_corpus(root: Path, count: int = 40) -> None:
    for i in range(count):
        folder = root / "corpus" / ("oscar-o" if i % 2 else "papa-p") / "inbox"
        folder.mkdir(parents=True, exist_ok=True)
        when = BASE + timedelta(days=9 * i)
        (folder / f"{i}.").write_text(
            f"Message-ID: <{i}.test@example>\nDate: {when.strftime('%a, %d %b %Y %H:%M:%S +0000')}\n"
            f"From: sender\nTo: desk\nSubject: Volume report number {i}\n"
            f"X-From: {PERSON}\nX-To: Desk\n\n{body(i)}")


def make_project(root: Path, count: int = 40) -> Path:
    write_corpus(root, count)
    data = root / "data"
    ingest.ingest(root / "corpus", data / "cache" / "inventory.jsonl")
    pipeline.analyze(data / "cache" / "inventory.jsonl", data / "analysis", corpus_dir=root / "corpus")
    return root


def number(path: str) -> int:
    return int(path.rsplit("/", 1)[1].rstrip("."))


def answer(batch: dict, evidence: list[dict] | None = None, **changes) -> dict:
    paths = batch["paths"][:12]
    if evidence is None:
        evidence = [{"path": p, "quote": f"Please send the daily volume report {number(p)} to the scheduling desk."}
                    for p in paths]
    out = {"batch_id": batch["batch_id"], "checkpoints": batch["checkpoints"], "unread": [], "observations": [
        {"process": "request the daily volume report", "kind": "report_preparation", "evidence": evidence,
         "stall": {"reason": "waiting on plant data", "evidence": [
             {"path": paths[0], "quote": "The report is late again, still waiting on the plant."}]},
         "confidence": "high"}]}
    return {**out, **changes}


def dump(value) -> str:
    return value if isinstance(value, str) else json.dumps(value)
