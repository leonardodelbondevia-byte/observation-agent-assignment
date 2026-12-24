"""Dashboard, stage 3: intervals between responses.

Synthetic threads test the statistics, the sample minimums and that no
private field survives loading ("Jane Doe" and ops@example.com are
fictitious). The real-data tests check the rules hold on the pipeline's
threads. No model, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from observation_agent.dashboard import bottlenecks as b
from observation_agent.dashboard import data as dash
from observation_agent.dashboard.server import route

ROOT = Path(__file__).resolve().parent.parent
ANALYSIS = ROOT / "data" / "analysis"
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
NAMES = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}


def _thread(tid, hours, paths, confidence="high"):
    """A thread line as threads.jsonl writes it, with private fields filled in."""
    return {"thread_id": tid, "subject": "Budget with Jane Doe", "subject_normalized": "budget with jane doe",
            "participants": ["ops@example.com"], "senders": ["ops@example.com"], "mailboxes": ["doe-j"],
            "reconstruction": {"confidence": confidence, "method": "m", "reason": "r"},
            "response_hours": hours, "message_count": len(paths),
            "sequence": [{"step": i + 1, "path": p, "message_id": f"<{i}.x@host>", "from": ["ops@example.com"],
                          "to": ["ops@example.com"], "date": None} for i, p in enumerate(paths)]}


def _opportunity(oid, rank, category, unit_paths=(), candidate_ids=()):
    return {"opportunity_id": oid, "name": f"opportunity {rank}", "rank": rank, "category": category,
            "frequency": {"units": [{"unit_id": "u", "month": "2000-01",
                                     "messages": [{"path": p, "message_id": "<m@h>"} for p in unit_paths]}]},
            "source": {"candidate_ids": list(candidate_ids), "case_ids": []}}


# --- statistics and sample rules -------------------------------------------------------


def test_no_statistic_below_ten_intervals():
    for n in (0, 1, 9):
        s = b.summarize([float(i) for i in range(n)])
        assert s["n"] == n and s["median_hours"] is None and s["p90_hours"] is None
        assert s["median_status"] == s["p90_status"] == "insufficient_sample"


def test_median_from_ten_and_p90_only_from_twenty():
    s = b.summarize([float(i) for i in range(1, 11)])
    assert s["median_hours"] == 5.5 and s["median_status"] == "computed"
    assert s["p90_hours"] is None and s["p90_status"] == "insufficient_sample"
    s = b.summarize([float(i) for i in range(1, 20)])
    assert s["n"] == 19 and s["p90_hours"] is None
    s = b.summarize([float(i) for i in range(1, 21)])
    assert s["n"] == 20 and s["median_hours"] == 10.5 and s["p90_hours"] == 18.0


def test_p90_is_nearest_rank_and_an_observed_value():
    values = [0.5, 3.0, 7.25, 100.0] * 5 + [2.0] * 5
    p90 = b.p90_nearest_rank(values)
    assert p90 in values
    ordered = sorted(values)
    assert sum(v <= p90 for v in ordered) >= 0.9 * len(ordered)
    assert sum(v < p90 for v in ordered) < 0.9 * len(ordered)


def test_distribution_buckets_have_closed_lower_bounds():
    d = b.distribution([0.0, 0.99, 1.0, 3.99, 4.0, 23.9, 24.0, 71.9, 72.0, 167.9, 168.0, 900.0])
    assert [x["count"] for x in d] == [2, 2, 2, 2, 2, 2]
    assert d[-1]["upper_hours"] is None


# --- loading and linking ------------------------------------------------------------------


def test_loading_keeps_no_subject_sender_address_or_mailbox(tmp_path):
    path = tmp_path / "threads.jsonl"
    path.write_text(json.dumps(_thread("t-1", [1.0], ["a/1.", "a/2."])) + "\n", encoding="utf-8")
    loaded = b.load_threads(path)
    assert loaded == [{"thread_id": "t-1", "confidence": "high", "response_hours": [1.0], "paths": ["a/1.", "a/2."]}]


def test_per_opportunity_statistics_only_with_enough_intervals():
    threads = [_thread("t-big", [float(i) for i in range(1, 26)], ["g/1.", "g/2."]),
               _thread("t-small", [2.0, 4.0, 6.0], ["s/1.", "s/2."], confidence="medium"),
               _thread("t-none", [], ["n/1."])]
    loaded = [{"thread_id": t["thread_id"], "confidence": t["reconstruction"]["confidence"],
               "response_hours": t["response_hours"], "paths": [s["path"] for s in t["sequence"]]} for t in threads]
    opportunities = [_opportunity("op-000000000001", 1, "exception_handling", unit_paths=["g/2."]),
                     _opportunity("op-000000000002", 2, "exception_handling", unit_paths=["s/1.", "n/1."]),
                     _opportunity("op-000000000003", 3, "recurring_process", candidate_ids=["pc-1"])]
    result = b.build(loaded, opportunities, {"pc-1": ["t-small", "t-missing"]})
    rows = {r["opportunity_id"]: r for r in result["opportunities"]}
    big, small, pattern = rows["op-000000000001"], rows["op-000000000002"], rows["op-000000000003"]
    assert big["n"] == 25 and big["median_hours"] == 13.0 and big["p90_hours"] == 23.0
    assert small["n"] == 3 and small["threads_linked"] == 2 and small["threads_with_intervals"] == 1
    assert small["median_hours"] is None and small["p90_hours"] is None
    assert pattern["n"] == 3 and pattern["threads_linked"] == 1 and pattern["median_hours"] is None
    assert result["overall"]["n"] == 28 and result["threads"] == {"total": 3, "with_intervals": 2}
    assert result["by_reconstruction_confidence"]["medium"]["n"] == 3
    assert result["opportunities_with_median"] == 1 and result["opportunities_with_p90"] == 1


def test_response_says_it_is_not_processing_time_and_carries_its_limitations():
    result = b.build([], [], {})
    assert result["is_processing_time"] is False
    assert "not the time a process step took" in result["measure"]
    assert result["limitations"] == b.LIMITATIONS
    assert result["min_n"] == {"median": 10, "p90": 20}
    assert result["overall"] == {"n": 0, "median_hours": None, "p90_hours": None,
                                 "median_status": "insufficient_sample", "p90_status": "insufficient_sample"}


def test_built_response_holds_no_private_field_and_passes_the_gate():
    t = _thread("t-1", [float(i) for i in range(30)], ["a/1.", "a/2."])
    loaded = [{"thread_id": "t-1", "confidence": "high", "response_hours": t["response_hours"],
               "paths": ["a/1.", "a/2."]}]
    result = b.build(loaded, [_opportunity("op-000000000001", 1, "exception_handling", ["a/1."])], {})
    text = json.dumps(result)
    assert "Jane" not in text and "@" not in text and '"subject' not in text and "doe-j" not in text
    assert "a/1." not in text  # paths are used for linking only
    dash.privacy_gate(result, NAMES)


# --- real data ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def board():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return dash.Dashboard(ROOT)


def test_real_statistics_follow_the_sample_rules(board):
    result = route(board, "/api/bottlenecks")
    raw = [json.loads(line) for line in (ANALYSIS / "threads.jsonl").read_text(encoding="utf-8").splitlines()]
    values = [h for t in raw for h in t["response_hours"]]
    assert result["overall"]["n"] == len(values) and result["threads"]["total"] == len(raw)
    assert result["overall"]["median_hours"] == b.summarize(values)["median_hours"]
    assert sum(x["count"] for x in result["distribution"]) == len(values)
    for row in result["opportunities"] + list(result["by_reconstruction_confidence"].values()):
        assert (row["median_hours"] is not None) == (row["n"] >= b.MIN_N_MEDIAN)
        assert (row["p90_hours"] is not None) == (row["n"] >= b.MIN_N_P90)
    assert len(result["opportunities"]) == 16


def test_real_response_is_in_the_self_check_and_exposes_no_thread_content(board):
    assert "bottlenecks" in [name for name, _ in board.all_responses()]
    text = json.dumps(board.bottlenecks)
    assert "@" not in text and '"subject' not in text and '"from"' not in text and "JavaMail" not in text
    dash.privacy_gate(board.bottlenecks, board.names)
