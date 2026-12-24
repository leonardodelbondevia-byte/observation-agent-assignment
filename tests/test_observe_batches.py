"""/observe batches, cache and resume. Synthetic messages, plus the real inventory
when it is present (read only, outputs in temporary directories). No model."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from analysis_fixtures import BASE, days, record
from observation_agent.observe import batches, cli, config, effort, prompts
from observation_agent.observe.store import Store, StoreError

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data/cache/inventory.jsonl"


def many(count=400, size=900):
    return [record(f"mailbox_0{1 + i % 2}/inbox/{i}.", subject=f"Topic {i % 40}", when=BASE + days(i),
                   body=f"Message number {i}. " + f"word{i} " * (size // 8)) for i in range(count)]


def quoted(body_of: str, own="See below."):
    return f"{own}\n\n-----Original Message-----\nFrom: A\nSent: today\nTo: B\nSubject: x\n\n{body_of}"


def test_every_message_is_covered_once_and_batches_stay_small():
    records = many() + [record("mailbox_01/inbox/copy.", duplicate_of="mailbox_01/inbox/0.")]
    plan = batches.build_plan(records)
    assert [c["path"] for c in plan.coverage] == sorted(r["path"] for r in records)
    assert Counter(c["status"] for c in plan.coverage) == {"in_batch": 400, "duplicate_of": 1}
    assert len(plan.batches) > 3 and all(len(b.text) <= config.BATCH_MAX_CHARS for b in plan.batches)
    texts = {b.batch_id: b.text for b in plan.batches}
    for item in plan.coverage:
        for key in item.get("batches", []):
            assert f"=== MESSAGE {item['path']} |" in texts[key]


def test_a_huge_message_is_split_and_not_truncated():
    lines = [f"line {i} of a long table" for i in range(20_000)]
    plan = batches.build_plan([record("mailbox_01/inbox/1.", body="\n".join(lines))])
    joined = "".join(b.text for b in plan.batches)
    assert len(plan.batches) > 5 and re.findall(r"^line \d+ of a long table$", joined, re.M) == lines
    assert all(len(b.text) <= config.BATCH_MAX_CHARS for b in plan.batches)


@pytest.mark.parametrize("text", ["a " * 5000, "x" * 5000, "short\n" + "word " * 900 + "\nend"])
def test_wrapping_changes_whitespace_only(text):
    wrapped = batches.wrap(text)
    assert max(map(len, wrapped.split("\n"))) <= config.LINE_MAX_CHARS
    assert re.sub(r"\s", "", wrapped) == re.sub(r"\s", "", text)


def test_quoted_text_is_omitted_only_when_it_is_delivered_elsewhere():
    original = "Please confirm the volumes for March before noon."
    def with_own(path, body):
        r = record(path, body=body)
        r["own_text"] = body.split("\n\n-----")[0]
        return r
    records = [record("mailbox_01/a/1.", body=original), with_own("mailbox_01/a/2.", quoted(original)),
               with_own("mailbox_01/a/3.", quoted("Only here: the pipeline is full.")),
               with_own("mailbox_01/a/4.", quoted("Only here: the pipeline is full."))]
    plan = batches.build_plan(records)
    text = "".join(b.text for b in plan.batches)
    assert text.count(original) == 1 and text.count("Only here: the pipeline is full.") == 1
    assert [(o["path"], o["reason"]) for o in plan.omissions] == [
        ("mailbox_01/a/2.", "in_own_text_of_a_message"), ("mailbox_01/a/4.", "in_an_earlier_quoted_segment")]


def test_a_doubtful_quoted_segment_is_delivered():
    original = "Please confirm the volumes for March before noon."
    odd = "Hi\n\n-----Original Message-----\nThis sentence stands before the header and exists nowhere else.\nSubject: x\n\n" + original
    empty = "Hi\n\n-----Original Message-----\nFrom: A\nSubject: only a subject line\n"
    records = [record("mailbox_01/a/1.", body=original)]
    for i, body in enumerate((odd, empty), 2):
        records.append({**record(f"mailbox_01/a/{i}.", body=body), "own_text": "Hi"})
    plan = batches.build_plan(records)
    text = "".join(b.text for b in plan.batches)
    assert not plan.omissions and "exists nowhere else" in text and "only a subject line" in text


def test_the_plan_is_deterministic_and_one_change_redoes_few_batches():
    records = many(1200)
    first = [b.batch_id for b in batches.build_plan(records).batches]
    assert first == [b.batch_id for b in batches.build_plan(list(reversed(records))).batches]
    records[600] = {**records[600], "body": "changed " * 200, "own_text": "changed " * 200}
    second = [b.batch_id for b in batches.build_plan(records).batches]
    assert first != second and len(set(second) - set(first)) <= 4 < len(first)


def test_new_instructions_redo_every_batch(tmp_path):
    agent = tmp_path / "a.md"
    agent.write_text("one")
    before = prompts.agent_salt(agent)
    agent.write_text("two")
    ids = [{b.batch_id for b in batches.build_plan(many(50), s).batches} for s in (before, prompts.agent_salt(agent))]
    assert not ids[0] & ids[1]


def test_checkpoints_are_in_the_text_in_order():
    for batch in batches.build_plan(many(300)).batches:
        assert re.findall(r"^\[\[checkpoint (\w+)\]\]$", batch.text, re.M) == batch.checkpoints
        assert len(batch.checkpoints) == config.CHECKPOINTS


def test_an_unparsed_file_stops_the_plan():
    with pytest.raises(batches.BatchError):
        batches.build_plan([record("mailbox_01/a/1."), {"path": "mailbox_01/a/2.", "error": "ValueError"}])


# --- store and commands ---------------------------------------------------------


@pytest.fixture
def project(tmp_path):
    (tmp_path / "data/cache").mkdir(parents=True)
    (tmp_path / "data/cache/inventory.jsonl").write_text("".join(json.dumps(r) + "\n" for r in many(600)))
    return tmp_path


def call(project, capsys, *args):
    code = cli.main(["--root", str(project), *args])
    out = capsys.readouterr()
    return code, json.loads(out.out) if out.out else out.err


def test_a_finished_batch_is_never_offered_again(project, capsys):
    _, summary = call(project, capsys, "plan")
    assert summary["files"] == 600 and summary["done"] == 0
    _, first = call(project, capsys, "next", "-n", "2")
    assert len(first["tasks"]) == 2
    store = Store(project / "data/cache/observe")
    key = first["tasks"][0]["id"]
    store.save_result(key, {"observations": []})
    _, again = call(project, capsys, "plan")
    assert again["done"] == 1 and again["pending"] == summary["batches"] - 1
    _, tasks = call(project, capsys, "next", "-n", "999")
    assert key not in [t["id"] for t in tasks["tasks"]] and len(tasks["tasks"]) == again["pending"]


def test_a_cut_result_file_is_unfinished_work_and_a_cut_ledger_line_is_skipped(project, capsys):
    call(project, capsys, "plan")
    store = Store(project / "data/cache/observe")
    key = store.plan()["batches"][0]["batch_id"]
    store.result_file(key).parent.mkdir(parents=True)
    store.result_file(key).write_text('{"observ')
    with store.ledger_file.open("a") as file:
        file.write('{"event": "ref')
    assert key in store.progress()["pending"] and len(store.ledger()) == 1


def test_a_batch_fails_after_the_allowed_attempts_and_can_be_retried(project, capsys):
    call(project, capsys, "plan")
    store = Store(project / "data/cache/observe")
    key = store.plan()["batches"][0]["batch_id"]
    for _ in range(config.MAX_ATTEMPTS):
        assert key in store.progress()["pending"]
        store.log("refused", key, reason="test")
    assert store.progress()["failed"] == [key]
    store.log("retry_allowed", key)
    assert key in store.progress()["pending"]


def test_a_changed_inventory_needs_a_new_plan(project, capsys):
    call(project, capsys, "plan")
    with (project / "data/cache/inventory.jsonl").open("a") as file:
        file.write(json.dumps(record("mailbox_01/inbox/new.")) + "\n")
    assert call(project, capsys, "next")[0] == 1


def test_work_ids_cannot_leave_the_state_folder(tmp_path):
    for bad in ("../x", "b-12", "/etc/passwd", "b-0123456789ab/../x"):
        with pytest.raises(StoreError):
            Store(tmp_path).answer_file(bad)


def test_the_prompt_holds_no_message_text(project, capsys):
    call(project, capsys, "plan")
    _, tasks = call(project, capsys, "next", "-n", "1")
    task = tasks["tasks"][0]
    assert "Message number" not in task["prompt"] and len(task["prompt"]) < 600
    text = Store(project / "data/cache/observe").batch_file(task["id"]).read_text()
    head, _, messages = text.partition(prompts.END)
    assert task["id"] in head and all(kind in head for kind in effort.KINDS)
    assert "Message number" not in head and messages.startswith("=== MESSAGE ")


def test_the_real_corpus_is_covered_in_full():
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    records = batches.read_inventory(INVENTORY)
    plan = batches.build_plan(records)
    assert Counter(c["status"] for c in plan.coverage) == {"in_batch": 3237, "duplicate_of": 3}
    assert all(len(b.text) <= config.BATCH_MAX_CHARS for b in plan.batches)
    squeezed = {b.batch_id: re.sub(r"\s", "", b.text) for b in plan.batches}
    where = {c["path"]: c.get("batches") for c in plan.coverage}
    for r in records:       # the sender's own words are always delivered, in whatever batch
        if where[r["path"]] and len(r["own_text"]) < config.PART_MAX_CHARS // 2:
            assert any(re.sub(r"\s", "", r["own_text"]) in squeezed[k] for k in where[r["path"]]), r["path"]
