"""Agent answers: what is refused whole, what is dropped, what is kept. No model."""
from __future__ import annotations

import json

import pytest

from observation_agent.observe import citations, cli, config, contracts
from observation_agent.observe.flow import Flow, Paths
from observation_agent.observe.store import Store
from observe_fixtures import PERSON, answer, dump, make_project, number


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = make_project(tmp_path_factory.mktemp("observe"))
    assert cli.main(["--root", str(root), "plan"]) == 0
    return root


@pytest.fixture(scope="module")
def checker(project):
    return Flow(Paths(project)).checker


@pytest.fixture
def batch(project):
    return Store(project / "data/cache/observe").plan()["batches"][0]


def check(batch, checker, value):
    return citations.check_batch(dump(value), batch, checker)


def test_valid_evidence_is_kept_with_message_id_and_offsets(batch, checker):
    result = check(batch, checker, answer(batch))
    observation, = result["observations"]
    assert result["dropped"] == {} and len(observation["evidence"]) == 12
    for e in observation["evidence"]:
        record = checker.sources.records[e["path"]]
        assert record[e["field"]][e["start"]:e["end"]] == e["quote"]["text"]
        assert e["message_id"] == record["message_id"] and e["quote_status"] == "validated"
    assert observation["stall"]["reason"] == "waiting on plant data"


def bad_quotes(batch):
    a, b = batch["paths"][:2]
    good = f"Please send the daily volume report {number(a)} to the scheduling desk."
    return {
        "changed": ({"path": a, "quote": good.replace("daily", "weekly")}, "quote_not_in_message"),
        "case": ({"path": a, "quote": good.lower()}, "quote_not_in_message"),
        "joined": ({"path": a, "quote": "Please send the daily ... scheduling desk."}, "quote_not_in_message"),
        "other": ({"path": b, "quote": good}, "quote_from_another_message"),
        "outside": ({"path": "mailbox_09/inbox/1.", "quote": good}, "path_not_in_batch"),
        "original name": ({"path": a.replace("mailbox_01", "oscar-o"), "quote": good}, "path_not_in_batch"),
        "traversal": ({"path": "../" + a, "quote": good}, "path_not_in_batch"),
        "two lines": ({"path": a, "quote": good + "\nThe report is late"}, "quote_length"),
        "short": ({"path": a, "quote": "report"}, "quote_length"),
        "long": ({"path": a, "quote": "x" * 201}, "quote_length"),
    }


@pytest.mark.parametrize("name", ["changed", "case", "joined", "other", "outside", "original name", "traversal",
                                  "two lines", "short", "long"])
def test_a_bad_quote_is_dropped_and_counted(batch, checker, name):
    entry, reason = bad_quotes(batch)[name]
    good = answer(batch)["observations"][0]["evidence"][2:5]
    result = check(batch, checker, answer(batch, evidence=good + [entry]))
    assert result["dropped"] == {reason: 1} and len(result["observations"][0]["evidence"]) == 3
    alone = check(batch, checker, answer(batch, evidence=[entry]))
    assert alone["observations"] == [] and alone["dropped"]["observation_without_evidence"] == 1


def test_a_mostly_invented_answer_is_refused(batch, checker):
    good = answer(batch)["observations"][0]["evidence"]
    invented = [{"path": e["path"], "quote": "This was never written by anyone."} for e in good[:5]]
    with pytest.raises(contracts.Refused, match="most_quotes"):
        check(batch, checker, answer(batch, evidence=good[5:7] + invented))


def test_a_personal_name_withholds_the_quote_and_a_name_in_a_label_drops_it(batch, checker):
    path = batch["paths"][0]
    quote = f"Ask {PERSON} about item {number(path)}."
    evidence, = check(batch, checker, answer(batch, evidence=[{"path": path, "quote": quote}]))["observations"][0]["evidence"]
    assert evidence["quote"] is None and evidence["quote_status"] == "withheld_privacy"
    named = answer(batch)
    named["observations"][0]["process"] = f"ask {PERSON} for the report"
    assert check(batch, checker, named)["dropped"] == {"observation_label_privacy": 1}


def test_quoted_chain_text_is_flagged():
    record = {"own_text": "See below.", "subject": "x", "body": "See below.\n\n-----Original Message-----\nSubject: y\n\nOld words here"}
    assert citations.locate(record, "Old words here") == ("body", record["body"].index("Old words"), True)
    assert citations.locate(record, "See below.") == ("own_text", 0, False)


@pytest.mark.parametrize("change, reason", [
    ({"batch_id": "b-000000000000"}, "wrong_batch_id"), ({"checkpoints": []}, "checkpoints_do_not_match"),
    ({"unread": ["mailbox_01/inbox/1."]}, "unread_messages"), ({"extra": 1}, "wrong_fields"),
    ({"observations": {}}, "wrong_observations"), ({"observations": [{"process": "x"}]}, "wrong_observation_fields"),
])
def test_a_malformed_answer_is_refused_whole(batch, checker, change, reason):
    with pytest.raises(contracts.Refused, match=reason):
        check(batch, checker, answer(batch, **change))


@pytest.mark.parametrize("raw", ["", "Here is the JSON: {}", "[]", "{", "null"])
def test_text_that_is_not_one_json_object_is_refused(batch, checker, raw):
    with pytest.raises(contracts.Refused):
        check(batch, checker, raw)


def test_a_figure_from_a_model_is_refused(batch, checker):
    value = answer(batch)
    value["observations"][0]["hours_per_month"] = 40
    with pytest.raises(contracts.Refused, match="wrong_observation_fields"):
        check(batch, checker, value)


def test_collect_keeps_good_answers_offers_bad_ones_again_and_never_repeats(tmp_path, capsys):
    root = make_project(tmp_path, 300)
    capsys.readouterr()

    def run(*args):
        return cli.main(["--root", str(root), *args]), capsys.readouterr().out

    run("plan")
    store = Store(root / "data/cache/observe")
    first, second = store.plan()["batches"][:2]
    store.answer_file(first["batch_id"]).parent.mkdir()
    store.answer_file(first["batch_id"]).write_text(dump(answer(first)))
    store.answer_file(second["batch_id"]).write_text("sorry")
    code, out = run("collect", "--agent", f"{first['batch_id']}=agent-1")
    out = json.loads(out)
    assert code == 1 and out["accepted"] == 1 and out["refused"] == {second["batch_id"]: "not_json"}
    assert [r["agent_id"] for r in store.ledger() if r["event"] == "accepted"] == ["agent-1"]
    before = store.result_file(first["batch_id"]).stat().st_mtime_ns
    assert json.loads(run("collect")[1])["accepted"] == 0
    assert store.result_file(first["batch_id"]).stat().st_mtime_ns == before
    tasks = json.loads(run("next", "-n", "99")[1])["tasks"]
    assert first["batch_id"] not in [t["id"] for t in tasks]
    assert "refused by the checks: not_json" in next(t["prompt"] for t in tasks if t["id"] == second["batch_id"])
    text = store.ledger_file.read_text()
    assert PERSON not in text and "Please send" not in text and config.MAX_ATTEMPTS == 3
