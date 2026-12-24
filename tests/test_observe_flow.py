"""/observe from the first batch to publication, with scripted answers in place of
the agents. Synthetic corpus, everything in temporary directories. No model."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from observation_agent.observe import cli, contracts, drafts, effort, prompts, publish, scoring
from observation_agent.observe.flow import Flow, Paths
import observe_fixtures
from observe_fixtures import PERSON, answer, dump, make_project

ROOT = Path(__file__).resolve().parent.parent
DRAFT = """# Daily volume report checklist

## Before you start

1. Ask for the report as the desk does: "Please send the daily volume report" [E1, E2].
2. Check whether the plant data arrived [E3].

## Open points

- [TO CONFIRM: who receives the report]

""" + "Repeat the request while the report is missing [E4]. " * 5


def tree(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()} if folder.exists() else {}


class Run:
    """Plays the part of Claude Code: next, answers, collect."""

    def __init__(self, root: Path):
        self.root = root

    @property
    def flow(self) -> Flow:
        return Flow(Paths(self.root))

    def scripted(self, stage: str, key: str) -> str:
        flow = self.flow
        if stage == "observe":
            return dump(answer(next(b for b in flow.plan["batches"] if b["batch_id"] == key)))
        if stage == "synthesize":
            return dump({"processes": [{"label": "daily volume report requests", "description": "The desk asks for the report.",
                                        "observation_ids": list(flow.refs), "open_questions": ["Who receives it?"]}],
                         "unassigned": []})
        return DRAFT if stage == "draft" else dump({"complete": True, "findings": []})

    def step(self, change=None) -> dict:
        tasks = self.flow.next_tasks(99)
        for task in tasks["tasks"]:
            raw = (change or self.scripted)(tasks["stage"], task["id"])
            file = Path(task["answer_file"])
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(raw)
        return self.flow.collect({}) if tasks["tasks"] else tasks

    def until(self, stage: str) -> "Run":
        for _ in range(6):
            if self.flow.stage().name == stage:
                return self
            assert self.step()["refused"] == {}
        raise AssertionError(stage)


@pytest.fixture(scope="module")
def ready(tmp_path_factory):
    """A run in which every stage is done and nothing is published yet."""
    root = make_project(tmp_path_factory.mktemp("flow"))
    Flow(Paths(root)).make_plan()
    Run(root).until("publish")
    return root


@pytest.fixture
def run(ready, tmp_path):
    shutil.copytree(ready, tmp_path / "p")
    return Run(tmp_path / "p")


def published(run: Run) -> dict:
    return json.loads((run.root / "output/observe/opportunities.json").read_text())


def test_a_complete_run_publishes_verified_results_and_touches_nothing_else(run):
    before = {name: tree(run.root / name) for name in ("corpus", "data/analysis", "output/artifacts")}
    result = publish.publish(run.flow)
    assert result["status"] == "published" and result["drafts"] == 1
    assert publish.verify(run.flow) == {"status": "verified", "problems": [], "citations_checked": 26}
    assert {name: tree(run.root / name) for name in before} == before
    document = published(run)
    opportunity, = document["opportunities"]
    assert document["validation"]["files_covered"] == 40 and opportunity["occurrences"] == 24
    for e in opportunity["evidence"]:
        assert e["path"] and e["message_id"] and e["quote"]["raw_check"] == "literal"
    text = "".join(p.read_text() for p in (run.root / "output/observe").rglob("*") if p.is_file())
    assert PERSON not in text and "oscar-o" not in text and "papa-p" not in text


def test_the_figures_follow_from_the_table_and_the_count(run):
    publish.publish(run.flow)
    document = published(run)
    o = document["opportunities"][0]
    months = o["window"]["months"]
    for index, s in enumerate(effort.SCENARIOS):
        hours = Decimal(effort.MINUTES[o["kind"]][index] * o["occurrences"]) / 60 / months
        assert o["estimate"]["hours_per_month"][s] == float(round(hours + Decimal("1e-12"), 2))
        assert o["estimate"]["usd_per_month"][s] == float(round(hours * 85 + Decimal("1e-12"), 2))
    assert o["estimate"]["status"] == "hypothesis" and document["totals"]["proven_savings"] is None
    assert document["totals"]["usd_per_month"] == o["estimate"]["usd_per_month"]


def test_publishing_again_changes_nothing_and_no_agent_is_needed(run):
    publish.publish(run.flow)
    before = tree(run.root / "output")
    assert run.flow.next_tasks(99) == {"stage": "publish", "tasks": []}
    assert publish.publish(run.flow)["status"] == "up_to_date" and tree(run.root / "output") == before


@pytest.mark.parametrize("prefix", ["b-", "s-", "d-", "r-"])
def test_an_incomplete_run_is_never_published(run, prefix):
    next((run.root / "data/cache/observe/results").glob(f"{prefix}*.json")).unlink()
    with pytest.raises(publish.PublishError, match="run_is_not_complete"):
        publish.publish(run.flow)
    assert not (run.root / "output/observe").exists()
    assert len(run.flow.next_tasks(99)["tasks"]) == 1       # only the missing work is offered


def test_a_plan_that_leaves_a_message_out_is_never_published(run):
    file = run.root / "data/cache/observe/plan.json"
    plan = json.loads(file.read_text())
    plan["coverage"].pop()
    file.write_text(json.dumps(plan))
    with pytest.raises(publish.PublishError, match="coverage_is_not_complete"):
        publish.publish(run.flow)


def test_a_stored_quote_that_was_tampered_with_is_never_published(run):
    for file in (run.root / "data/cache/observe/results").glob("b-*.json"):
        file.write_text(file.read_text().replace("Please send the daily", "Please burn the daily"))
    # Every later stage agrees with the changed words; only the raw message does not.
    while run.flow.stage().name != "publish":
        assert run.step(lambda *a: run.scripted(*a).replace("Please send", "Please burn"))["refused"] == {}
    with pytest.raises(publish.PublishError, match="quote_check_failed"):
        publish.publish(run.flow)
    assert not (run.root / "output/observe").exists()


def test_verify_notices_a_changed_or_added_file(run):
    publish.publish(run.flow)
    (run.root / "output/observe/extra.md").write_text("x")
    (run.root / "output/observe/report.md").write_text("x")
    assert publish.verify(run.flow)["problems"] == ["changed:report.md", "not_listed:extra.md"]


def test_a_replaced_version_is_kept(run):
    publish.publish(run.flow)
    old = (run.root / "output/observe/opportunities.json").read_text()
    key = next((run.root / "data/cache/observe/results").glob("r-*.json"))
    oid = published(run)["opportunities"][0]["opportunity_id"]
    key.write_text(json.dumps({"complete": True, "findings": [{"ref": f"{oid}:draft3", "kind": "x", "severity": "block"}]}))
    assert publish.publish(run.flow)["drafts"] == 0
    kept, = (run.root / "data/cache/observe/published").glob("*/opportunities.json")
    assert kept.read_text() == old and publish.verify(run.flow)["status"] == "verified"


def test_a_quote_with_a_price_at_sign_is_withheld_and_keeps_its_place(tmp_path, monkeypatch):
    plain, priced = "report 0 to the scheduling desk.", "report 0 to the scheduling desk @ $36."
    body = observe_fixtures.body
    monkeypatch.setattr(observe_fixtures, "body", lambda i: body(i).replace(plain, priced))
    root = make_project(tmp_path / "p")
    Flow(Paths(root)).make_plan()
    run = Run(root)
    while run.flow.stage().name != "publish":
        assert run.step(lambda *a: run.scripted(*a).replace(plain, priced))["refused"] == {}
    before = {e["path"]: e for e in run.flow.scored["opportunities"][0]["evidence"]}
    assert publish.publish(run.flow)["status"] == "published"
    document = published(run)
    evidence = document["opportunities"][0]["evidence"]
    held, = [e for e in evidence if e["quote"] is None]
    old = before[held["path"]]
    assert old["quote"]["text"].endswith(priced) and held["quote_status"] == "withheld_privacy"
    assert held["message_id"] == old["message_id"]
    assert held["withheld_span"] == {k: old["quote"][k] for k in ("field", "start", "end")}
    assert all(e == before[e["path"]] for e in evidence if e is not held)
    assert document["validation"]["privacy_review"]["quotes_withheld_at_sign"] == 1
    assert publish.verify(run.flow)["status"] == "verified"


def test_withholding_at_signs_hides_no_other_finding_and_keeps_the_minimum(run):
    flow = run.flow
    documents, _, _ = publish.apply_review(flow.scored["opportunities"], {}, [])
    evidence = documents[0]["evidence"]
    evidence[0]["quote"]["text"] = f"Ask {PERSON} @ 2:00"
    assert publish.withhold_at_signs(documents, flow.checker.names) == 0 and evidence[0]["quote"]
    with pytest.raises(publish.PublishError, match="privacy_check_failed"):
        publish.check_text({"x.json": json.dumps(documents)}, set(), flow.checker.names)
    for e in evidence:
        e["quote"]["text"] = "the price is @ $36"
    with pytest.raises(publish.PublishError, match="too_few_quotes_after_withholding"):
        publish.withhold_at_signs(documents, flow.checker.names)


# --- review ----------------------------------------------------------------------


def finding(document, ref, severity="block"):
    return {"ref": f"{document['opportunity_id']}:{ref}", "kind": "a name", "severity": severity}


def test_the_review_can_only_withhold(run):
    flow = run.flow
    documents, written = flow.scored["opportunities"], flow.accepted_drafts()
    one = documents[0]
    kept, left, counts = publish.apply_review(documents, written, [finding(one, "E1"), finding(one, "stall1")])
    assert kept[0]["evidence"][0]["quote"] is None and kept[0]["stalls"] == [] and left == {}
    assert counts["quotes_withheld"] == 1 and one["evidence"][0]["quote"] is not None
    assert publish.apply_review(documents, written, [finding(one, "name")])[0] == []
    assert publish.apply_review(documents, written, [finding(one, "draft1")])[1] == {}
    assert drafts.repeats("Look at 98-0001 first.", ["98-0001 expired"])
    assert drafts.repeats('They wrote "please extend the deal today".', ["Can you please extend the deal today?"])
    assert not drafts.repeats("Extend the deal [E10].", ["98-0001 expired on the 3rd"])
    all_quotes = [finding(one, e["evidence_id"]) for e in one["evidence"]]
    assert publish.apply_review(documents, written, all_quotes)[2]["opportunities_withheld"] == 1
    kept, left, counts = publish.apply_review(documents, written, [finding(one, "E1", "review")])
    assert kept[0]["evidence"][0]["quote"] and len(left) == 1 and counts["marked_for_review"] == 1


@pytest.mark.parametrize("value, code", [
    ({"complete": False, "findings": []}, "review_not_complete"),
    ({"complete": True, "findings": [{"ref": "ob-x:E1", "kind": "x", "severity": "block"}]}, "unknown_ref"),
    ({"complete": True, "findings": [{"ref": "a", "kind": "x", "severity": "fine"}]}, "wrong_finding"),
])
def test_a_bad_review_is_refused(value, code):
    with pytest.raises(contracts.Refused, match=code):
        contracts.review(json.dumps(value), {"a"})


# --- synthesis ----------------------------------------------------------------------


def process(ids, **changes):
    return {"label": "a task", "description": "It is done.", "observation_ids": ids, "open_questions": [], **changes}


@pytest.mark.parametrize("processes, unassigned, code", [
    ([process(["o001"])], [], "observation_missing"),
    ([process(["o001", "o002"]), process(["o002"])], [], "observation_used_twice"),
    ([process(["o001", "o002"])], ["o002"], "observation_used_twice"),
    ([process(["o001", "o002", "o099"])], [], "unknown_observation_id"),
    ([process([])], ["o001", "o002"], "process_without_observations"),
    ([process(["o001", "o002"], hours=3)], [], "wrong_process_fields"),
])
def test_a_synthesis_must_use_every_observation_once(processes, unassigned, code):
    with pytest.raises(contracts.Refused, match=code):
        contracts.synthesis(json.dumps({"processes": processes, "unassigned": unassigned}), {"o001", "o002"})


def test_a_name_in_a_process_is_refused_and_a_third_refusal_fails_the_work(run):
    item = run.flow.synthesis_item()
    (run.root / f"data/cache/observe/results/{item.key}.json").unlink()

    def named(stage, key):
        return dump({"processes": [process(list(run.flow.refs), description=f"Ask {PERSON} first.")], "unassigned": []})
    for _ in range(3):
        assert run.step(named)["refused"] == {item.key: "process_1_fails_the_privacy_rules"}
    assert run.flow.next_tasks(9)["failed"] == [item.key] and run.flow.next_tasks(9)["tasks"] == []
    assert cli.main(["--root", str(run.root), "next"]) == 1
    assert cli.main(["--root", str(run.root), "retry", item.key]) == 0
    assert len(run.flow.next_tasks(9)["tasks"]) == 1


# --- scoring --------------------------------------------------------------------------


def scorer_with(count, day=lambda i: 1 + i, thread=lambda i: i, quoted=False):
    messages = [{"path": f"mailbox_01/a/{i}.", "message_id": f"<{i}>", "mailbox": "mailbox_01", "thread_id": f"t{thread(i)}",
                 "when": f"2001-01-{day(i):02d}T10:00:00+00:00", "date_quality": "ok", "from": [], "to": [], "cc": []}
                for i in range(count)]
    refs = {"o001": {"observation_id": "o-1", "process": "x", "kind": "other", "stall": None, "evidence": [
        {"path": m["path"], "message_id": m["message_id"], "in_quoted_text": quoted, "quote": {"text": "some quote"},
         "quote_status": "validated"} for m in messages]}}
    return scoring.Scorer(messages, set()), refs


@pytest.mark.parametrize("options, occurrences, missing", [
    ({}, 6, []), ({"thread": lambda i: 0}, 1, ["too_few_occurrences", "too_few_days"]),
    ({"day": lambda i: 5}, 6, ["too_few_days"]),
    ({"quoted": True}, 0, ["too_few_occurrences", "too_few_days", "too_few_quotes_to_show"]),
])
def test_what_counts_as_an_occurrence(options, occurrences, missing):
    scorer, refs = scorer_with(6, **options)
    document, _ = scorer.opportunity(process(["o001"]), refs)
    assert document["occurrences"] == occurrences and scoring.missing_support(document) == missing


def test_a_thread_shared_by_two_opportunities_is_counted_once_in_the_total():
    scorer, refs = scorer_with(6)
    refs["o002"] = {**refs["o001"], "observation_id": "o-2"}
    built = scorer.build({"processes": [process(["o001"]), process(["o002"])], "unassigned": []}, refs)
    assert len(built["opportunities"]) == 2 and built["totals"]["shared_occurrences_counted_once"] == 6
    assert built["totals"]["usd_per_month"] == built["opportunities"][0]["estimate"]["usd_per_month"]


def test_the_exception_minutes_equal_the_reviewed_assumptions():
    with (ROOT / "data" / "manual" / "effort_assumptions.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert effort.MINUTES["exception_handling"] == tuple(sum(int(r[f"{s}_minutes"]) for r in rows) for s in effort.SCENARIOS)
    assert all(low <= base <= high for low, base, high in effort.MINUTES.values())


# --- drafts ----------------------------------------------------------------------------


@pytest.mark.parametrize("change, code", [
    (lambda t: t.replace("[E4]", "[E99]"), "unknown_evidence_id"),
    (lambda t: t + "\nThis takes 45 minutes [E1].\n", "number_not_in_package"),
    (lambda t: t + '\nThey said "the plant is never late at all" [E1].\n', "quote_not_in_package"),
    (lambda t: t + "\n## New section\n\nNothing cited here.\n", "section_without_evidence"),
    (lambda t: t + "\nThis will save time [E1].\n", "claims_a_saving"),
    (lambda t: t + f"\nAsk {PERSON} first [E1].\n", "privacy_"),
    (lambda t: t.removeprefix("# "), "no_title"),
    (lambda t: re.sub(r"\[E.*?\]", "[TO CONFIRM: x]", t), "fewer_than_3_citations"),
    (lambda t: t + "\ncaf\u00e9 [E1]\n", "not_ascii"), (lambda t: "# x\n", "draft_length"),
])
def test_a_draft_cannot_go_beyond_its_package(run, change, code):
    flow = run.flow
    pack = drafts.package(flow.scored["opportunities"][0])
    assert drafts.problems(DRAFT, pack, flow.checker.names) == []
    assert any(p.startswith(code) for p in drafts.problems(change(DRAFT), pack, flow.checker.names))


def test_a_refusal_for_a_first_name_tells_the_next_agent_what_to_avoid():
    assert "first names" in prompts.task(Path("x"), "privacy_first_name_token")
    assert "first names" not in prompts.task(Path("x"), "not_json")


def test_the_package_holds_no_path_message_id_or_dollar(run):
    text = drafts.package_text(drafts.package(run.flow.scored["opportunities"][0]))
    assert "mailbox_" not in text and "@" not in text and "usd" not in text


# --- the package never reaches a model ---------------------------------------------------


def test_no_observe_module_can_start_a_program_or_use_the_network():
    for file in (ROOT / "src/observation_agent/observe").glob("*.py"):
        text = file.read_text(encoding="utf-8")
        assert text.isascii(), file.name
        assert not re.search(r"^\s*(import|from)\s+(subprocess|socket|http|urllib|anthropic|openai|requests)\b", text, re.M), file.name
    for template in (prompts.OBSERVER, prompts.SYNTHESIZER, prompts.DRAFTER, prompts.REVIEWER):
        assert "data" in template or "messages" in template
