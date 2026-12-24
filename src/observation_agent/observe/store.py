"""Local state of /observe: batches, answers, results and the ledger.

Everything is under data/cache/observe/, which Git ignores: batch files hold
message text. A result is stored under the id of its batch, and the id covers
the text and the instructions, so finished work is reused only while both are
unchanged. Results of batches that are no longer planned stay on disk, unused.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from observation_agent.observe import config, prompts
from observation_agent.observe.batches import Plan

_KEY = re.compile(r"^[a-z]{1,3}-[0-9a-f]{12}$")


class StoreError(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def to_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Store:
    def __init__(self, base: Path):
        self.base = Path(base)
        self.plan_file = self.base / "plan.json"
        self.ledger_file = self.base / "ledger.jsonl"

    # --- plan ---------------------------------------------------------------

    def save_plan(self, plan: Plan, inventory_sha256: str) -> dict:
        for batch in plan.batches:
            file = self.batch_file(batch.batch_id)
            text = prompts.observer(batch.batch_id, len(batch.paths)) + batch.text
            if not file.is_file() or file.read_text(encoding="utf-8") != text:
                write_atomic(file, text)
        document = {
            "format_version": config.FORMAT_VERSION, "inventory_sha256": inventory_sha256,
            "batches": [{"batch_id": b.batch_id, "mailbox": b.mailbox, "messages": len(b.paths), "chars": len(b.text),
                         "paths": b.paths, "checkpoints": b.checkpoints} for b in plan.batches],
            "coverage": plan.coverage, "omissions": plan.omissions,
        }
        write_atomic(self.plan_file, to_json(document))
        return document

    def plan(self) -> dict:
        if not self.plan_file.is_file():
            raise StoreError("no plan yet; run the plan command first")
        return json.loads(self.plan_file.read_text(encoding="utf-8"))

    # --- files by key ---------------------------------------------------------

    def _file(self, folder: str, key: str, suffix: str) -> Path:
        if not _KEY.match(key):
            raise StoreError("not a valid work id")
        return self.base / folder / f"{key}{suffix}"

    def batch_file(self, key: str) -> Path:
        return self._file("batches", key, ".txt")

    def answer_file(self, key: str) -> Path:
        """Where the raw answer of an agent is put, before any check."""
        return self._file("answers", key, ".txt")

    def put_task(self, key: str, text: str) -> None:
        file = self.batch_file(key)
        if not file.is_file() or file.read_text(encoding="utf-8") != text:
            write_atomic(file, text)

    def result_file(self, key: str) -> Path:
        return self._file("results", key, ".json")

    def result(self, key: str) -> dict | None:
        file = self.result_file(key)
        if not file.is_file():
            return None
        try:
            return json.loads(file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:    # an interrupted disk write is unfinished work
            return None

    def save_result(self, key: str, result: dict) -> None:
        write_atomic(self.result_file(key), to_json(result))

    def archive(self, key: str) -> None:
        """Keep the raw answer behind an accepted result."""
        self.set_aside(key, "accepted")

    def set_aside(self, key: str, folder: str = "refused") -> None:
        """Keep an answer for inspection and make room for the next one."""
        file = self.answer_file(key)
        number = 1
        while (target := self._file(folder, key, f".{number}.txt")).exists():
            number += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        file.replace(target)

    # --- ledger ---------------------------------------------------------------

    def log(self, event: str, key: str | None = None, **fields) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        record = {"ts": now(), "event": event, **({"id": key} if key else {}), **fields}
        with self.ledger_file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def ledger(self) -> list[dict]:
        if not self.ledger_file.is_file():
            return []
        out = []
        for line in self.ledger_file.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:    # a line cut by an interruption
                continue
        return out

    def last_refusal(self) -> dict[str, str]:
        return {r["id"]: r["reason"] for r in self.ledger() if r.get("event") == "refused"}

    def refusals(self) -> dict[str, int]:
        """Refused answers per work id since the last explicit retry."""
        counts: dict[str, int] = {}
        for record in self.ledger():
            if record.get("event") == "refused":
                counts[record["id"]] = counts.get(record["id"], 0) + 1
            elif record.get("event") == "retry_allowed":
                counts.pop(record.get("id"), None)
        return counts

    def progress(self) -> dict[str, list[str]]:
        """Planned batch ids by state. Only a stored result counts as done."""
        refused = self.refusals()
        out: dict[str, list[str]] = {"done": [], "pending": [], "failed": []}
        for batch in self.plan()["batches"]:
            key = batch["batch_id"]
            state = ("done" if self.result(key) is not None
                     else "failed" if refused.get(key, 0) >= config.MAX_ATTEMPTS else "pending")
            out[state].append(key)
        return out
