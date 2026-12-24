"""Dashboard, stages 1 and 2: the command, the root check, the headline
indicators and the impact view.

Every figure is compared with the file it comes from: the dashboard reads and
labels, it does not recompute. Real-data tests skip when the inventory is
absent. No model, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from observation_agent.dashboard import data as dash
from observation_agent.dashboard.server import route

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
ANALYSIS = ROOT / "data" / "analysis"
SELECTION = ROOT / "output" / "artifacts" / "selection.json"


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# --- stage 1: command and root check ---------------------------------------------------


def test_entry_point_is_registered_next_to_the_others():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["observation-dashboard"] == "observation_agent.dashboard.server:main"
    for name in ("observation-ingest", "observation-analyze", "observation-artifacts", "observation-run"):
        assert name in scripts


def test_outside_the_project_root_the_dashboard_exits_2_and_creates_nothing(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-m", "observation_agent.dashboard", "--port", "0"], cwd=tmp_path,
                            env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "is not the project root" in result.stderr and "--root" in result.stderr
    assert result.stdout == "" and list(tmp_path.iterdir()) == []


# --- stage 2: indicators -----------------------------------------------------------------


@pytest.fixture(scope="module")
def board():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return dash.Dashboard(ROOT)


def test_headline_counts_come_unchanged_from_the_pipeline(board):
    summary = _read(ANALYSIS / "summary.json")
    doc = _read(ANALYSIS / "opportunities.json")
    p = route(board, "/api/overview")["pipeline"]
    assert p["messages"] == {"finding_type": "observed", "files": summary["observed"]["inventory_records"],
                             "unique": summary["observed"]["unique_messages"],
                             "duplicates": summary["observed"]["duplicate_files"]}
    assert p["threads"]["finding_type"] == "inferred"
    assert p["threads"]["total"] == summary["inferred"]["threads"]
    assert p["threads"]["multi_message"] == summary["inferred"]["multi_message_threads"]
    assert p["process_candidates"]["total"] == summary["inferred"]["process_candidates"]
    assert p["process_candidates"]["by_kind"] == summary["inferred"]["candidates_by_kind"]
    assert p["opportunities"]["total"] == len(doc["opportunities"])
    assert p["opportunities"]["case_groups"] + p["opportunities"]["recurring_patterns"] == len(doc["opportunities"])


def test_selected_opportunities_come_from_the_artifact_selection(board):
    if not SELECTION.is_file():
        pytest.skip("no artifacts; run observation-artifacts first")
    selection = _read(SELECTION)
    s = route(board, "/api/overview")["pipeline"]["selected"]
    assert s["available"] and s["consistent_with_opportunities"]
    assert s["opportunity_ids"] == [r["opportunity_id"] for r in selection["opportunities"] if r["selected"]]
    assert s["count"] == len(s["opportunity_ids"])
    assert {r["opportunity_id"] for r in s["not_selected"]} | set(s["opportunity_ids"]) == \
        {r["opportunity_id"] for r in selection["opportunities"]}
    assert "rationale" not in s["rules"]


def test_without_artifacts_the_selection_is_unavailable_not_guessed(tmp_path):
    if not INVENTORY.is_file():
        pytest.skip("no inventory")
    board = dash.Dashboard(ROOT, artifacts_dir=tmp_path / "none")
    s = board.overview()["pipeline"]["selected"]
    assert s["available"] is False and s["count"] is None and s["opportunity_ids"] == []
    assert route(board, "/api/impact")["rows"] and not any(r["selected_for_artifacts"]
                                                           for r in board.impact()["rows"])


def test_overview_shows_its_limitations_on_the_screen(board):
    ov = route(board, "/api/overview")
    assert ov["limitations"] == dash.OVERVIEW_LIMITATIONS and len(ov["limitations"]) >= 3


def test_impact_figures_are_the_published_ones_with_their_finding_type(board):
    doc = _read(ANALYSIS / "opportunities.json")
    impact = route(board, "/api/impact")
    window = doc["totals"]["window"]
    t = impact["totals"]
    assert {k: v for k, v in t["hours"].items() if k != "finding_type"} == window["total_hours"]
    assert {k: v for k, v in t["usd"].items() if k != "finding_type"} == window["total_usd"]
    assert t["hours"]["finding_type"] == t["usd"]["finding_type"] == "estimate"
    assert t["automatable_usd"]["finding_type"] == t["automatable_hours"]["finding_type"] == "hypothesis"
    assert t["counted_opportunities"] == doc["totals"]["counted_opportunities"]["window"]
    assert impact["hourly_rate_usd"] == doc["config"]["hourly_rate_usd"] == 85
    by_id = {o["opportunity_id"]: o for o in doc["opportunities"]}
    assert [r["opportunity_id"] for r in impact["rows"]] == sorted(t["counted_opportunities"],
                                                                   key=lambda i: by_id[i]["rank"])
    for row in impact["rows"]:
        o = by_id[row["opportunity_id"]]
        assert row["incidents"] == {"finding_type": "observed", "value": o["frequency"]["incidents"],
                                    "unit": o["frequency"]["unit"]}
        assert {k: v for k, v in row["usd"].items() if k != "finding_type"} == o["effort"]["window"]["total_usd"]
        assert {k: v for k, v in row["automatable_usd"].items() if k != "finding_type"} == \
            o["effort"]["window"]["automatable_usd_hypothesis"]
    # The base sums of the rows add up to the published total (rounded once, by the pipeline).
    assert abs(sum(r["usd"]["base"] for r in impact["rows"]) - t["usd"]["base"]) < 0.05


def test_monthly_values_proven_savings_and_roi_stay_unavailable(board):
    impact = board.impact()
    assert impact["monthly"] is None and impact["proven_savings"] is None and impact["roi"] is None
    assert {u["figure"] for u in impact["unavailable"]} == {"monthly", "proven_savings", "roi"}
    assert all(u["value"] is None and u["reason"] for u in impact["unavailable"])
    for row in impact["rows"]:
        assert row["monthly"] is None and row["proven_savings"] is None and row["proven_status"] == "not_validated"
    assert impact["limitations"] == dash.IMPACT_LIMITATIONS


def test_new_responses_pass_the_privacy_gate_and_are_in_the_self_check(board):
    names = [name for name, _ in board.all_responses()]
    assert "impact" in names and "overview" in names
    dash.privacy_gate(board.impact(), board.names)
    dash.privacy_gate(board.overview(), board.names)
    text = json.dumps([board.impact(), board.overview()["pipeline"]])
    assert "@" not in text


# --- what each count of an opportunity measures -----------------------------------------


def test_each_count_shown_for_an_opportunity_matches_its_stated_definition(board):
    # The page states: reviewer cases (Cases table), incidents (cases with a resolved event
    # citation; the others named as not counted), cited messages (distinct messages of the
    # Evidence table) and threads (distinct threads of those messages). Each is checked
    # here against cases.json, so the definitions on the screen cannot drift from the data.
    cases = {c["case_id"]: c for c in _read(ANALYSIS / "cases.json")["cases"]}
    opportunities = _read(ANALYSIS / "opportunities.json")["opportunities"]
    groups = 0
    for summary in opportunities:
        o = board.opportunity(summary["opportunity_id"])
        f = o["frequency"]
        paths = {e["path"] for e in o["evidence"]}
        assert f["messages"] == len(paths), o["opportunity_id"]
        assert f["incidents"] == len([u for u in f["units"] if u["month"]]), o["opportunity_id"]
        if o["category"] != "exception_handling":
            continue
        groups += 1
        mine = [cases[c["case_id"]] for c in o["cases"]]
        with_event = {c["case_id"] for c in mine
                      if any(x["resolved"] and x["role"] == "event" for x in c["citations"])}
        assert {u["unit_id"] for u in f["units"]} == with_event
        assert f["incidents"] == len(with_event) <= len(o["cases"])
        threads = {x["thread_id"] for c in mine for x in c["citations"] if x["resolved"]}
        assert f["threads"] == len(threads)
        assert paths == {x["path"] for c in mine for x in c["citations"] if x["resolved"]}
    assert groups == 4


def test_contract_deal_coverage_counts_four_different_units(board):
    # The case reported in the visual inspection: 10 cases, 9 incidents, 14 messages, 13 threads.
    o = board.opportunity("op-d0dcaf3a104b")
    f = o["frequency"]
    assert (len(o["cases"]), f["incidents"], f["messages"], f["threads"]) == (10, 9, 14, 13)
    counted = {u["unit_id"] for u in f["units"]}
    assert [c["case_id"] for c in o["cases"] if c["case_id"] not in counted] == ["hughes_1_cmp"]
