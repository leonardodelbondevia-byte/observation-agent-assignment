from pathlib import Path

import pytest

from observation_agent.dashboard.data import NotFound
from observation_agent.dashboard.observe_data import ObserveData
from observation_agent.dashboard.server import route

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def observe():
    return ObserveData(ROOT)


def test_observe_overview_uses_published_totals(observe):
    result = observe.overview()
    assert result["opportunity_count"] == 110
    assert result["draft_count"] == 6
    assert result["totals"]["hours_per_month"]["base"] == 15.7
    assert result["totals"]["usd_per_month"]["base"] == 1334.55


def test_observe_ranking_and_filters(observe):
    result = observe.opportunities(confidence="high")
    assert result["count"] > 0
    assert all(x["confidence"] == "high" for x in result["items"])
    assert result["items"] == sorted(result["items"], key=lambda x: x["rank"])


def test_observe_detail_only_includes_validated_quotes(observe):
    first = observe.opportunities()["items"][0]
    detail = observe.opportunity(first["opportunity_id"])
    assert detail["evidence"]
    assert all(x["quote_status"] == "validated" for x in detail["evidence"])
    assert all(x["quote"] for x in detail["evidence"])


def test_observe_draft_matches_manifest(observe):
    first = next(x for x in observe.opportunities()["items"] if x["draft"])
    draft = observe.draft(first["opportunity_id"])
    assert draft["validation"] == "valid"
    assert draft["content"]


def test_observe_rejects_unknown_opportunity(observe):
    with pytest.raises(NotFound):
        observe.opportunity("op-000000000000")


def test_observe_routes_are_read_only_data_routes(observe):
    class EmptyDashboard:
        pass
    assert route(EmptyDashboard(), "/api/observe/overview", observe)["opportunity_count"] == 110
    assert route(EmptyDashboard(), "/api/observe/opportunities?confidence=high", observe)["count"] > 0


def test_observe_detail_and_draft_routes_accept_ob_ids(observe):
    class EmptyDashboard:
        pass
    assert route(EmptyDashboard(), "/api/observe/opportunity/ob-3cc020105537", observe)["rank"] == 1
    assert route(EmptyDashboard(), "/api/observe/draft/ob-3cc020105537", observe)["validation"] == "valid"
