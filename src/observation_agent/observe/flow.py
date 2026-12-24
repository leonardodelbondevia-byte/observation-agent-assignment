"""Which work comes next, and how each answer is checked.

    observe -> synthesize -> draft -> review -> publish

Each stage starts only when the one before it is complete. Work ids are digests
of what the agent reads and of its instructions, so finished work is reused as
long as both are unchanged, and anything built on a changed result is redone.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Callable

from observation_agent.analysis import opportunities as op
from observation_agent.observe import batches, citations, config, contracts, drafts, prompts, scoring
from observation_agent.observe.batches import _digest
from observation_agent.observe.store import Store, StoreError, sha256_file


class Paths:
    def __init__(self, root: Path, state: Path | None = None):
        self.root = Path(root)
        self.corpus = self.root / "corpus"
        self.inventory = self.root / "data" / "cache" / "inventory.jsonl"
        self.analysis = self.root / "data" / "analysis"
        self.state = Path(state) if state else self.root / "data" / "cache" / "observe"
        self.output = self.root / "output" / "observe"
        self.agents = self.root / ".claude" / "agents"


@dataclass
class Item:
    key: str
    check: Callable[[str], dict]        # raw answer -> stored result, or contracts.Refused


@dataclass
class Stage:
    name: str
    agent: str | None = None
    items: list[Item] = field(default_factory=list)


class Flow:
    """One command's view of the run. Create a new one after any result changes."""

    def __init__(self, paths: Paths):
        self.paths, self.store = paths, Store(paths.state)

    # --- sources, loaded only when needed -------------------------------------

    @cached_property
    def records(self) -> list[dict]:
        if not self.paths.inventory.is_file():
            raise StoreError("no inventory; run observation_agent.run first")
        return batches.read_inventory(self.paths.inventory)

    @cached_property
    def checker(self) -> citations.Checker:
        sources = op.Sources(self.paths.corpus, self.records)
        return citations.Checker(sources, op.publication_names(sources, self.records))

    @cached_property
    def scorer(self) -> scoring.Scorer:
        def read(name):
            file = self.paths.analysis / name
            if not file.is_file():
                raise StoreError(f"{name} is missing from the analysis; run observation_agent.run first")
            return file.read_text(encoding="utf-8")
        messages = [json.loads(line) for line in read("messages.jsonl").splitlines() if line.strip()]
        if {m["path"]: m["sha256"] for m in messages} != {
                r["path"]: r["sha256"] for r in self.records if not r.get("duplicate")}:
            raise StoreError("the analysis does not match the inventory; run observation_agent.run first")
        anchors = {a["address"] for a in json.loads(read("participants.json"))["mailbox_anchors"]}
        return scoring.Scorer(messages, anchors, json.loads(read("opportunities.json")))

    def _salt(self, agent: str, instructions: str) -> str:
        file = self.paths.agents / f"{agent}.md"
        return _digest(instructions, file.read_text(encoding="utf-8") if file.is_file() else "")

    # --- plan -------------------------------------------------------------------

    def make_plan(self) -> dict:
        plan = batches.build_plan(self.records, prompts.agent_salt(self.paths.agents / "batch-observer.md"))
        document = self.store.save_plan(plan, sha256_file(self.paths.inventory))
        summary = {
            "files": len(plan.coverage), "coverage": dict(Counter(c["status"] for c in plan.coverage)),
            "batches": len(plan.batches), "chars": sum(b["chars"] for b in document["batches"]),
            "largest_batch_chars": max((b["chars"] for b in document["batches"]), default=0),
            "quoted_segments_omitted": dict(sorted(Counter(o["reason"] for o in plan.omissions).items())),
            **{k: len(v) for k, v in self.store.progress().items()}}
        self.store.log("plan", **summary)
        return summary

    @cached_property
    def plan(self) -> dict:
        plan = self.store.plan()
        if plan["inventory_sha256"] != sha256_file(self.paths.inventory):
            raise StoreError("the inventory changed after the plan; run the plan command again")
        return plan

    # --- stages -------------------------------------------------------------------

    def _done(self, items: list[Item]) -> bool:
        return all(self.store.result(i.key) is not None for i in items)

    def _task(self, prefix: str, agent: str, instructions: str, data: str) -> str:
        text = prompts.with_task(instructions, data)
        key = f"{prefix}-{_digest(self._salt(agent, instructions), text)[:12]}"
        self.store.put_task(key, text)
        return key

    def stage(self) -> Stage:
        """The first stage with unfinished work, or ``publish``."""
        observe = [Item(b["batch_id"], lambda raw, b=b: citations.check_batch(raw, b, self.checker))
                   for b in self.plan["batches"]]
        if not self._done(observe):
            return Stage("observe", "batch-observer", observe)
        synthesize = self.synthesis_item()
        if not self._done([synthesize]):
            return Stage("synthesize", "process-synthesizer", [synthesize])
        draft = [item for item, _ in self.draft_items()]
        if not self._done(draft):
            return Stage("draft", "artifact-drafter", draft)
        review = self.review_items()
        if not self._done(review):
            return Stage("review", "privacy-reviewer", review)
        return Stage("publish")

    @cached_property
    def refs(self) -> dict[str, dict]:
        return scoring.observation_refs([self.store.result(b["batch_id"]) for b in self.plan["batches"]])

    def synthesis_item(self) -> Item:
        if not self.refs:
            raise StoreError("no validated observation; there is nothing to publish")
        key = self._task("s", "process-synthesizer", prompts.SYNTHESIZER.format(count=len(self.refs)),
                         scoring.synthesis_lines(self.refs))

        def check(raw: str) -> dict:
            data = contracts.synthesis(raw, set(self.refs))
            for index, process in enumerate(data["processes"], 1):
                texts = [process["label"], process["description"], *process["open_questions"]]
                contracts.need(all(t.isascii() for t in texts), f"process_{index}_is_not_ascii")
                # Also checked as a table cell, where a first word is not the start of a sentence.
                contracts.need(all(self.checker.label(t) for t in texts) and self.checker.label("| " + process["label"]),
                               f"process_{index}_fails_the_privacy_rules")
            return data
        return Item(key, check)

    @cached_property
    def scored(self) -> dict:
        return self.scorer.build(self.store.result(self.synthesis_item().key), self.refs)

    def draft_items(self) -> list[tuple[Item, str]]:
        """(work item, opportunity id) for each opportunity above the drafting threshold."""
        out = []
        for document in drafts.selected(self.scored["opportunities"]):
            pack = drafts.package(document)

            def check(raw: str, pack=pack) -> dict:
                text = raw.strip() + "\n"
                found = drafts.problems(text, pack, self.checker.names)
                contracts.need(not found, "+".join(found))
                return {"opportunity_id": pack["opportunity_id"], "artifact": pack["artifact"], "markdown": text}
            key = self._task("d", "artifact-drafter", prompts.DRAFTER.format(artifact=pack["artifact"]),
                             drafts.package_text(pack))
            out.append((Item(key, check), document["opportunity_id"]))
        return out

    def accepted_drafts(self) -> dict[str, dict]:
        return {oid: self.store.result(item.key) for item, oid in self.draft_items()}

    def review_items(self) -> list[Item]:
        groups, size = [[]], 0
        written = self.accepted_drafts()
        for document in self.scored["opportunities"]:
            lines = review_lines(document, written.get(document["opportunity_id"]))
            length = sum(map(len, lines))
            if groups[-1] and size + length > config.REVIEW_MAX_CHARS:
                groups.append([])
                size = 0
            groups[-1] += lines
            size += length
        out = []
        for lines in filter(None, groups):
            refs = {line.split("\t", 1)[0] for line in lines}
            key = self._task("r", "privacy-reviewer", prompts.REVIEWER.format(count=len(lines)), "\n".join(lines) + "\n")
            out.append(Item(key, lambda raw, refs=refs: contracts.review(raw, refs)))
        return out

    def findings(self) -> list[dict]:
        return [f for item in self.review_items() for f in self.store.result(item.key)["findings"]]

    # --- commands -----------------------------------------------------------------

    def next_tasks(self, number: int) -> dict:
        stage = self.stage()
        if stage.agent is None:
            return {"stage": stage.name, "tasks": []}
        refused, last = self.store.refusals(), self.store.last_refusal()
        open_items = [i for i in stage.items if self.store.result(i.key) is None]
        failed = [i.key for i in open_items if refused.get(i.key, 0) >= config.MAX_ATTEMPTS]
        pending = [i for i in open_items if i.key not in failed]
        tasks = []
        for item in pending[:number]:
            self.store.log("dispatched", item.key, agent=stage.agent)
            tasks.append({"id": item.key, "answer_file": str(self.store.answer_file(item.key)),
                          "prompt": prompts.task(self.store.batch_file(item.key).resolve(),
                                                 last.get(item.key) if refused.get(item.key) else None)})
        return {"stage": stage.name, "agent": stage.agent, "done": len(stage.items) - len(open_items),
                "pending": len(pending), "failed": failed, "tasks": tasks}

    def collect(self, agents: dict[str, str]) -> dict:
        stage = self.stage()
        accepted, refused, totals, dropped = 0, {}, Counter(), Counter()
        for item in stage.items:
            file = self.store.answer_file(item.key)
            if self.store.result(item.key) is not None or not file.is_file():
                continue
            who = {"agent": stage.agent, "agent_id": agents.get(item.key)}
            try:
                result = item.check(file.read_text(encoding="utf-8", errors="replace"))
            except contracts.Refused as error:
                refused[item.key] = str(error)
                self.store.set_aside(item.key)
                self.store.log("refused", item.key, reason=str(error), **who)
                continue
            self.store.save_result(item.key, result)
            self.store.archive(item.key)
            self.store.log("accepted", item.key, counts=result.get("counts"), dropped=result.get("dropped"), **who)
            accepted += 1
            totals.update(result.get("counts") or {})
            dropped.update(result.get("dropped") or {})
        return {"stage": stage.name, "accepted": accepted, "refused": refused,
                "remaining": sum(self.store.result(i.key) is None for i in stage.items),
                "counts": dict(totals), "dropped": dict(sorted(dropped.items()))}


def review_lines(document: dict, draft: dict | None) -> list[str]:
    """Every free text of an opportunity, each under a reference the reviewer can name."""
    rows = [("name", document["name"]), ("description", document["description"])]
    rows += [(f"question{i}", q) for i, q in enumerate(document["open_questions"], 1)]
    for i, stall in enumerate(document["stalls"], 1):
        rows.append((f"stall{i}", stall["reason"]))
        rows += [(f"stall{i}", e["quote"]["text"]) for e in stall["evidence"] if e["quote"]]
    rows += [(e["evidence_id"], e["quote"]["text"]) for e in document["evidence"] if e["quote"]]
    if draft:
        rows += [(f"draft{n}", line) for n, line in enumerate(draft["markdown"].splitlines(), 1) if line.strip()]
    return [f"{document['opportunity_id']}:{ref}\t{' '.join(text.split())}" for ref, text in rows]
