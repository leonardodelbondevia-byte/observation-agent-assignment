"""Dashboard: endpoints, navigation, evidence integrity and privacy.

The real-data tests read the versioned outputs, the raw corpus and the local
inventory, and skip when the inventory is absent (run ingestion first). They
assert structure and agreement with the source files; no corpus text is
written into this file. No model, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

from observation_agent import commercial_ids
from observation_agent.analysis import opportunities as op
from observation_agent.dashboard import data as dash
from observation_agent.dashboard.server import STATIC_DIR, build_server

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
OPPORTUNITIES = ROOT / "data" / "analysis" / "opportunities.json"
NO_NAMES = {"firsts": set(), "lasts": set(), "pairs": set()}
FORBIDDEN_KEYS = {"case_name", "from", "to", "cc", "x_from", "body", "own_text", "subject", "manual_source_paths"}


# --- pure functions, no data needed ----------------------------------------------


def test_context_is_short_and_cut_at_word_boundaries():
    text = "alpha beta gamma " * 20 + "Meter 123456" + " delta epsilon zeta" * 20
    start = text.index("Meter 123456")
    ctx = dash.quote_context(text, start, start + len("Meter 123456"), NO_NAMES, width=40)
    assert ctx["status"] == "shown"
    assert len(ctx["before"]) <= 40 and len(ctx["after"]) <= 40
    assert ctx["before"].endswith(" ") and not ctx["before"].startswith(("lpha", "eta", "amma"))
    assert text[start - len(ctx["before"]):start] == ctx["before"]
    assert text[start + 12:start + 12 + len(ctx["after"])] == ctx["after"]


def test_context_is_withheld_for_a_salutation_an_address_or_a_known_surname():
    names = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}
    for text in ("Jane:\n\nMeter 1 flowed.", "Meter 1 flowed, ask Doe.", "Meter 1 flowed, see ops@example.com",
                 "Meter 1 flowed, call 713-555-0100", "Meter 1 flowed per Jane Doe"):
        start = text.index("Meter 1")
        assert dash.quote_context(text, start, start + 7, names)["status"] == "withheld_privacy", text
    start = "Meter 1 flowed.".index("Meter 1")
    assert dash.quote_context("Meter 1 flowed.", start, start + 7, names)["status"] == "shown"
    assert dash.quote_context("Meter 1", 0, 7, names) == {"status": "none", "before": "", "after": ""}


def test_privacy_gate_checks_text_but_not_identifiers():
    names = {"firsts": {"jane"}, "lasts": {"doe"}, "pairs": {("jane", "doe")}}
    dash.privacy_gate({"message_id": "<1.JavaMail.jdoe@host>", "path": "doe-j/inbox/1.", "name": "meter <n>"}, names)
    for bad in ({"description": "handled by Jane Doe"}, {"note": "write to ops@example.com"}):
        with pytest.raises(dash.DashboardError):
            dash.privacy_gate(bad, names)


def test_static_page_loads_only_local_resources_and_no_inline_code():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"https?://", html)
    assert "<style" not in html and not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert not re.search(r"\son\w+=", html)  # no inline event handlers
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "eval(" not in js and not re.search(r"https?://(?!www\.w3\.org/2000/svg)", js)


def test_frontend_routes_match_the_api_routes():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for api in ("/api/overview", "/api/method", "/api/opportunity/${id}", "/api/opportunity/${id}/month/${month}",
                "/api/case/${id}", "/api/message?path="):
        assert api in js, api
    for route in (r"#\/totals", r"#\/method", r"#\/opportunity\/(op-[0-9a-f]{12})", r"\/month\/(\d{4}-\d{2})",
                  r"#\/case\/([a-z0-9_]+)", r"#\/message\/([^/]+)\/([^/]+)"):
        assert route in js, route


def test_frontend_never_labels_money_as_monthly_or_proven():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "usd_per_month" not in js and "totals.monthly" not in js and "ROI" not in js.replace("no ROI", "")
    assert "Not calculated" in js and "None reported" in js


# --- real data -------------------------------------------------------------------


@pytest.fixture(scope="module")
def board():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    return dash.Dashboard(ROOT)


@pytest.fixture(scope="module")
def doc():
    return json.loads(OPPORTUNITIES.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def server(board):
    srv = build_server(board, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def get(base, path, method="GET"):
    request = urllib.request.Request(base + path, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def get_json(base, path):
    status, _, body = get(base, path)
    assert status == 200, (path, status)
    return json.loads(body)


def message_url(path, message_id):
    return f"/api/message?path={quote(path, safe='')}&message_id={quote(message_id, safe='')}"


def test_server_binds_to_localhost_only(server):
    assert server.startswith("http://127.0.0.1:")


def test_static_files_and_security_headers(server):
    for path, kind in (("/", "text/html"), ("/static/app.js", "text/javascript"), ("/static/style.css", "text/css")):
        status, headers, _ = get(server, path)
        assert status == 200 and headers["Content-Type"].startswith(kind)
        assert "default-src 'self'" in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff" and headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("path", [
    "/static/../data/analysis/opportunities.json", "/static/%2e%2e/README.md", "/data/analysis/opportunities.json",
    "/corpus/mailbox_01/logistics/1.", "/api/opportunity/op-000000000000", "/api/opportunity/../../etc/passwd",
    "/api/case/no_such_case", "/api/case/..%2f..%2fREADME.md", "/api/opportunity/op-000000000000/month/2000-01",
    "/api/message", "/api/message?path=..%2F..%2FREADME.md&message_id=x", "/api/unknown",
])
def test_unknown_or_uncited_paths_are_404(server, path):
    assert get(server, path)[0] == 404


def test_only_get_and_head_are_allowed(server):
    assert get(server, "/api/overview", method="POST")[0] == 405
    assert get(server, "/api/overview", method="DELETE")[0] == 405
    status, _, body = get(server, "/api/overview", method="HEAD")
    assert status == 200 and body == b""


def test_a_real_path_with_the_wrong_message_id_is_404(server, doc):
    e = doc["opportunities"][0]["evidence"][0]
    assert get(server, message_url(e["path"], "<not-the-id@example.com>"))[0] == 404


def test_overview_reports_the_pipeline_figures_unchanged(server, doc):
    ov = get_json(server, "/api/overview")
    assert ov["totals"]["window"] == doc["totals"]["window"]
    assert ov["totals"]["monthly"] is None and doc["totals"]["monthly"] is None
    assert ov["totals"]["proven_savings"] is None
    assert ov["totals"]["counted_opportunities"] == doc["totals"]["counted_opportunities"]["window"]
    assert ov["totals"]["groups_meeting_frequency_rule"] == 0 and ov["totals"]["groups"] == 4
    assert ov["scope_statement"] == doc["scope_statement"]
    by_id = {o["opportunity_id"]: o for o in doc["opportunities"]}
    for row in ov["case_groups"]:
        o = by_id[row["opportunity_id"]]
        assert row["window"] == o["effort"]["window"] and row["count"] == o["frequency"]["incidents"]
        assert row["frequency_rule"] == o["frequency"]["monthly_rate_status"]


def test_case_groups_and_recurring_patterns_stay_apart(server, doc):
    ov = get_json(server, "/api/overview")
    assert len(ov["case_groups"]) == 4 and len(ov["recurring_patterns"]) == 12
    assert {r["category"] for r in ov["case_groups"]} == {"exception_handling"}
    assert {r["category"] for r in ov["recurring_patterns"]} == {"recurring_process"}
    for row in ov["recurring_patterns"]:
        # Patterns carry no money; their only rate is an observed count, and only where the rule is met.
        assert "window" not in row and not any("usd" in k or "hours" in k for k in row)
        if row["frequency_rule"] != "sufficient":
            assert row["observed_occurrences_per_month"] is None
    ranks = [r["rank"] for r in ov["case_groups"] + ov["recurring_patterns"]]
    assert ranks == sorted(ranks) == list(range(1, 17))


def test_no_response_carries_a_monthly_or_proven_money_value(board):
    def walk(node, key=None):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("monthly", "usd_per_month", "proven_savings"):
                    assert v is None, k
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
    for _, response in board.all_responses():
        walk(response)


def test_every_link_target_resolves(server, doc):
    """Navigation: everything the page links to exists (opportunities, months, cases, messages)."""
    ov = get_json(server, "/api/overview")
    for row in ov["case_groups"] + ov["recurring_patterns"]:
        o = get_json(server, f"/api/opportunity/{row['opportunity_id']}")
        for month in o["frequency"]["incidents_by_month"]:
            m = get_json(server, f"/api/opportunity/{row['opportunity_id']}/month/{month}")
            assert len(m["units"]) == m["count"] == o["frequency"]["incidents_by_month"][month]
        for cid in o["source"]["case_ids"]:
            c = get_json(server, f"/api/case/{cid}")
            for x in c["citations"]:
                assert get(server, message_url(x["path"], x["message_id"]))[0] == 200
        for e in o["evidence"]:
            assert get(server, message_url(e["path"], e["message_id"]))[0] == 200
        for x in o["shared_evidence"]:
            assert set(x["also_in"]) <= set(o["names"])
    for series in ov["incidents_by_month"]["series"]:
        for month in series["counts"]:
            assert month in ov["incidents_by_month"]["months"]


def test_month_drill_down_matches_the_pipeline_units(board, doc):
    for o in doc["opportunities"]:
        for month, count in o["frequency"]["incidents_by_month"].items():
            m = board.month(o["opportunity_id"], month)
            assert m["units"] == [u for u in o["frequency"]["units"] if u["month"] == month]
            assert len(m["units"]) == count


def test_message_view_reverifies_against_the_raw_file_and_the_inventory(board, doc):
    records = {json.loads(line)["path"]: json.loads(line) for line in INVENTORY.read_text(encoding="utf-8").splitlines()}
    published = {(e["path"], e["quote"]["text"]) for o in doc["opportunities"] for e in o["evidence"] if e["quote"]}
    served = set()
    for (path, mid) in board.cited:
        m = board.message(path, mid)
        assert m["raw_message_id_check"] == "match"
        for q in m["quotes"]:
            served.add((path, q["text"]))
            assert q["raw_check"] in ("literal", "quoted_printable_decoded") and q["inventory_check"] == "match"
            ctx = q["context"]
            if ctx["status"] == "shown":
                # The context is the inventory text right around the quote, nothing else.
                # A marker ([METER_ID] and the like) stands for the masked number at that place.
                def pattern(text):
                    out = re.escape(text)
                    for marker in commercial_ids.MARKERS:
                        out = out.replace(re.escape(marker), r"(?:\d{3}-)?\d{4,12}")
                    return f"({out})"
                found = re.search(pattern(ctx["before"]) + pattern(q["text"]) + pattern(ctx["after"]),
                                  records[path][q["field"]])
                assert found
                # The window is measured on the original text; a marker may be longer than its number.
                original_before, original_after = found.group(1), found.group(3)
                assert len(original_before) <= dash.CONTEXT_CHARS and len(original_after) <= dash.CONTEXT_CHARS
            else:
                assert ctx["before"] is None or ctx["before"] == ""
    # Exactly the published quotes are served: none added, none lost.
    assert served == published


def test_no_response_exposes_bodies_headers_or_case_names(board):
    for name, response in board.all_responses():
        text = json.dumps(response)
        def keys(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    yield k
                    yield from keys(v)
            elif isinstance(node, list):
                for v in node:
                    yield from keys(v)
        assert not FORBIDDEN_KEYS & set(keys(response)), name
        assert "X-From" not in text and "\nFrom:" not in text and "\nTo:" not in text, name


def test_every_response_passes_the_privacy_gate_and_holds_no_address(board):
    assert board.self_check() > 300
    for name, response in board.all_responses():
        def walk(node, key=None):
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, k)
            elif isinstance(node, list):
                for v in node:
                    walk(v, key)
            elif isinstance(node, str) and key != "message_id":
                assert not op._EMAIL.search(node), (name, key)
                assert not op._PHONE.search(node), (name, key)
        walk(response)


def test_shown_context_holds_no_known_name(board):
    for (path, mid) in board.cited:
        for q in board.message(path, mid)["quotes"]:
            if q["context"]["status"] == "shown":
                assert not dash.name_tokens(q["context"]["before"] + " " + q["context"]["after"], board.names)


def test_privacy_audit_status_is_reported_and_current(server):
    method = get_json(server, "/api/method")
    assert method["privacy_audit"]["available"] and method["privacy_audit"]["current"]
    assert method["privacy_audit"]["flagged"] == "0"
    assert any("not reported" in g or "not measured" in g for g in method["gaps"])


# --- exploration features: search index, filters' inputs, methodology, data version ----


def test_frontend_exploration_features_stay_local_and_safe():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "/api/search" in js and r"#\/report" in js
    # CSV cells a spreadsheet could read as a formula are neutralized.
    assert r"/^[=+\-@\t\r]/" in js
    # The PDF summary is the browser's print dialog: no PDF library, nothing fetched from outside.
    assert "window.print()" in js and "import " not in js and "<script" not in js
    assert 'id="gsearch-input"' in html and 'role="combobox"' in html


def test_search_index_holds_every_navigable_item_by_name_and_id_only(server, board, doc):
    index = get_json(server, "/api/search")
    assert [o["opportunity_id"] for o in index["opportunities"]] == [
        o["opportunity_id"] for o in sorted(doc["opportunities"], key=lambda o: o["rank"])]
    assert {c["case_id"] for c in index["cases"]} == set(board.cases)
    assert {(m["path"], m["message_id"]) for m in index["messages"]} == set(board.cited)
    assert index["excluded_candidates"] == doc["excluded_candidates"]
    allowed = {"opportunities": {"opportunity_id", "name", "rank", "category", "confidence"},
               "cases": {"case_id", "opportunity_id", "group_name", "exception_type", "support_status"},
               "messages": {"path", "mailbox", "date", "message_id"},
               "excluded_candidates": {"candidate_id", "reason"}}
    for kind, entries in index.items():
        for entry in entries:
            assert set(entry) <= allowed[kind], (kind, entry)
    # Every result opens: case groups and patterns, cases, cited messages.
    for c in index["cases"]:
        assert get(server, f"/api/case/{c['case_id']}")[0] == 200
        if c["opportunity_id"]:
            assert c["case_id"] in board.ops[c["opportunity_id"]]["source"]["case_ids"]
    for m in index["messages"][::25]:
        assert get(server, message_url(m["path"], m["message_id"]))[0] == 200


def test_overview_rows_carry_the_pipeline_counts_per_month(server, doc):
    ov = get_json(server, "/api/overview")
    by_id = {o["opportunity_id"]: o for o in doc["opportunities"]}
    for row in ov["case_groups"] + ov["recurring_patterns"]:
        f = by_id[row["opportunity_id"]]["frequency"]
        assert row["incidents_by_month"] == f["incidents_by_month"]
        assert row["observation_window"] == f["observation_window"]
        assert sum(row["incidents_by_month"].values()) == row["count"]


def test_confidence_levels_describe_what_the_pipeline_assigned(server, doc):
    levels = {x["level"]: x for x in get_json(server, "/api/method")["confidence_levels"]}
    assert set(levels) == {"high", "medium", "low"}
    assert sum(x["opportunities"] for x in levels.values()) == len(doc["opportunities"])
    for o in doc["opportunities"]:
        level = o["confidence"]["level"]
        assert set(o["confidence"]["reasons"]) <= set(levels[level]["reasons"])
        if o["category"] == "exception_handling":
            assert level == "low"
        else:
            assert level in ("medium", "low") and "capped at medium: no effort data" in o["confidence"]["reasons"]
    assert levels["high"]["opportunities"] == 0


def test_data_version_matches_the_served_files(server):
    import hashlib
    ov = get_json(server, "/api/overview")
    manifest = json.loads((ROOT / "data" / "analysis" / "manifest.json").read_text(encoding="utf-8"))
    assert ov["data_version"] == {
        "code_version": manifest["code_version"],
        "opportunities_sha256": hashlib.sha256(OPPORTUNITIES.read_bytes()).hexdigest(),
        "inventory_sha256": manifest["inventory_sha256"],
    }


# --- traceability: which quote belongs to which citation, and why some have none ------------


def _evidence_entries(doc):
    return [(o, e) for o in doc["opportunities"] for e in o["evidence"]]


def test_headline_breakdown_adds_up_to_the_verified_message_ids(server, doc):
    eq = get_json(server, "/api/overview")["validation"]["evidence_quotes"]
    v = doc["validation"]
    assert eq["citations"] == v["citations_checked"] == len(_evidence_entries(doc))
    assert eq["message_ids_verified"] == v["raw_message_id_matches"]
    assert eq["quotes_published"] == v["raw_quote_literal"] + v["raw_quote_qp_decoded"]
    assert eq["withheld_privacy"] == v["quotes_withheld_privacy"]
    assert eq["quotes_published"] + eq["withheld_privacy"] + eq["no_publishable_quote"] == eq["citations"]
    assert sum(eq["no_publishable_quote_reasons"].values()) == eq["no_publishable_quote"]


def test_every_citation_of_a_message_carries_its_own_quote_or_reason(server, board, doc):
    from observation_agent.dashboard.data import QUOTE_REASONS
    by_message = {}
    for o, e in _evidence_entries(doc):
        by_message.setdefault((e["path"], e["message_id"]), []).append((o, e))
    for (path, mid), entries in by_message.items():
        msg = get_json(server, message_url(path, mid))
        assert msg["raw_file_check"] == "found" and msg["raw_message_id_check"] == "match"
        refs = msg["references"]
        assert [(r["opportunity_id"], r["case_id"], r["candidate_id"], r["role"]) for r in refs] == [
            (o["opportunity_id"], e["case_id"], e["candidate_id"], e["role"]) for o, e in entries]
        for r, (o, e) in zip(refs, entries):
            if e["quote"]:
                assert r["quote_note"] is None
                assert msg["quotes"][r["quote_index"]]["text"] == e["quote"]["text"]
            else:
                assert r["quote_index"] is None and r["quote_status"] == e["quote_status"]
                assert r["quote_note"]["text"] == QUOTE_REASONS[r["quote_note"]["code"]]
                assert (r["quote_note"]["code"] == "withheld_privacy") == (e["quote_status"] == "withheld_privacy")


def test_reasons_for_a_missing_quote_follow_the_published_spans(board, doc):
    for _, e in _evidence_entries(doc):
        note = board.quote_note(e)
        if e["quote"]:
            assert note is None
            continue
        spans = board.case_spans.get((e["case_id"], e["path"]), [])
        if note["code"] == "no_linked_span":
            assert e["case_id"] and not spans
        elif note["code"] == "spans_not_publishable":
            assert spans and not any(re.search(r"[A-Za-z][A-Za-z'\-]+", t) for t in spans)


def test_message_cited_twice_keeps_each_quote_with_its_own_citation(server, doc):
    # 1106 is cited by a case group (restatement, no quote) and by a recurring pattern
    # (occurrence, quoted by subject): the quote must belong to the pattern only.
    path = "mailbox_01/logistics/1106."
    entries = [(o, e) for o, e in _evidence_entries(doc) if e["path"] == path]
    msg = get_json(server, message_url(path, entries[0][1]["message_id"]))
    by_kind = {r["category"]: r for r in msg["references"]}
    assert by_kind["exception_handling"]["quote_index"] is None
    assert by_kind["exception_handling"]["quote_note"]["code"] == "no_linked_span"
    pattern = by_kind["recurring_process"]
    assert pattern["role"] == "occurrence" and msg["quotes"][pattern["quote_index"]]["field"] == "subject"


def test_single_event_without_quote_is_still_verified(server, doc):
    # teco_m1 cites only 1626: the event that dates the incident, verified, with no quote.
    path = "mailbox_01/logistics/1626."
    ((o, e),) = [(o, e) for o, e in _evidence_entries(doc) if e["path"] == path]
    msg = get_json(server, message_url(path, e["message_id"]))
    (ref,) = msg["references"]
    assert (ref["case_id"], ref["role"], ref["quote_index"]) == ("teco_m1", "event", None)
    assert ref["quote_note"]["code"] == "no_linked_span" and msg["quotes"] == []
    assert msg["raw_file_check"] == "found" and msg["raw_message_id_check"] == "match"
    case = get_json(server, "/api/case/teco_m1")
    assert [(c["path"], c["quote"], c["quote_note"]["code"]) for c in case["citations"]] == [(path, None, "no_linked_span")]


def test_case_citations_show_the_quote_of_their_group_evidence(server, board, doc):
    for o, e in _evidence_entries(doc):
        if not e["case_id"]:
            continue
        case = get_json(server, f"/api/case/{e['case_id']}")
        (c,) = [c for c in case["citations"] if c["path"] == e["path"]]
        assert c["quote"] == (e["quote"]["text"] if e["quote"] else None)
        assert c["quote_status"] == e["quote_status"]


def test_frontend_says_message_ids_not_quotes():
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "Message-IDs verified against raw files" in js and "Message-IDs, not quotes" in js
    assert "Citations checked against raw files" not in js and "No quote available" not in js
    assert "Published quote for this citation" in js and '"m-evidence"' in js
