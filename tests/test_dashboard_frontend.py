"""Dashboard, stage 5: the interface files.

Static checks of what the browser receives: local resources only, no HTML
injection, both themes, every new view wired to its API route, and wording
that never turns an estimate into a result or an interval into a processing
time. The visual inspection itself is done in a real browser (see the stage 5
report); these tests guard the rules. No model, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import math
import re
import threading
import urllib.request
from pathlib import Path

import pytest

from observation_agent.dashboard import data as dash
from observation_agent.dashboard.server import STATIC, STATIC_DIR, build_server

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "data" / "cache" / "inventory.jsonl"
JS = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
THEME = (STATIC_DIR / "theme.js").read_text(encoding="utf-8")
CSS = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")


def test_theme_script_is_served_from_the_fixed_list_and_loads_first():
    assert STATIC["/static/theme.js"] == ("theme.js", "text/javascript; charset=utf-8")
    head = HTML.split("</head>")[0]
    assert head.index('src="/static/theme.js"') < head.index('href="/static/style.css"')
    assert "defer" not in re.search(r'<script src="/static/theme.js"[^>]*>', head).group(0)


def test_scripts_stay_local_and_never_inject_html():
    for source in (JS, THEME):
        assert "innerHTML" not in source and "outerHTML" not in source and "insertAdjacentHTML" not in source
        assert "eval(" not in source and "document.write" not in source
        assert not re.search(r"https?://(?!www\.w3\.org/2000/svg)", source)
    assert "fetch(" not in THEME
    assert not re.search(r"https?://", CSS) and "@import" not in CSS


def test_both_themes_define_every_token_the_light_theme_overrides():
    dark = re.search(r":root \{(.*?)\n\}", CSS, re.S).group(1)
    light = re.search(r':root\[data-theme="light"\] \{(.*?)\n\}', CSS, re.S).group(1)
    dark_tokens = set(re.findall(r"(--[a-z0-9-]+):", dark))
    light_tokens = set(re.findall(r"(--[a-z0-9-]+):", light))
    assert light_tokens <= dark_tokens
    for token in ("--bg", "--surface", "--ink", "--accent", "--series-1", "--series-4", "--grid", "--axis"):
        assert token in light_tokens
    # The theme toggle has an accessible name and both icons.
    assert 'id="theme-toggle"' in HTML and "aria-label=" in HTML
    assert "icon-sun" in HTML and "icon-moon" in HTML


def _tokens(theme: str) -> dict[str, str]:
    dark = dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6});", re.search(r":root \{(.*?)\n\}", CSS, re.S).group(1)))
    if theme == "dark":
        return dark
    light = re.search(r':root\[data-theme="light"\] \{(.*?)\n\}', CSS, re.S).group(1)
    return {**dark, **dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6});", light))}


def _contrast(a: str, b: str) -> float:
    def lum(hx: str) -> float:
        rgb = [int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b_ = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_chart_series_reach_3_to_1_and_text_reaches_4_5_to_1(theme):
    t = _tokens(theme)
    surfaces = [t[k] for k in ("--bg", "--surface", "--surface-2", "--surface-3")]
    chart_grounds = surfaces[:3]  # marks sit on the page, cards and hovered rows, never on chips
    for k in ("--series-1", "--series-2", "--series-3", "--series-4"):
        assert min(_contrast(t[k], s) for s in chart_grounds) >= 3.0, (theme, k, t[k])
    for k in ("--ink", "--ink-2", "--ink-3", "--accent", "--accent-strong", "--good", "--warn", "--critical"):
        assert min(_contrast(t[k], s) for s in surfaces) >= 4.5, (theme, k, t[k])
    assert len({t[f"--series-{i}"] for i in range(1, 5)}) == 4


# Colour-blindness separation, ported from the data-viz palette validator the palette was checked with
# (validate_palette.py): Machado, Oliveira & Fernandes (2009) simulation at severity 1.0 in linear RGB,
# then Euclidean distance in OKLab x 100. Its thresholds: CVD Delta E >= 8 is the target (6-8 is legal
# only with secondary encoding), and a pair below 15 under normal vision fails outright.
_MACHADO = {
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
}
_CVD_TARGET, _NORMAL_FLOOR = 8.0, 15.0


def _delta_e(a: str, b: str, kind: str | None = None) -> float:
    def oklab(hx: str) -> tuple[float, float, float]:
        rgb = [int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        if kind:
            rgb = [max(0.0, min(1.0, sum(m * c for m, c in zip(row, rgb)))) for row in _MACHADO[kind]]
        r, g, b_ = rgb
        l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b_) ** (1 / 3)
        m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b_) ** (1 / 3)
        s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b_) ** (1 / 3)
        return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
                1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
                0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)
    return 100 * math.dist(oklab(a), oklab(b))


def test_cvd_simulation_matches_the_reference_validator():
    # The reference palette documents its dark yellow/orange pair as failing (deutan 3.5, normal 9.8):
    # the ported simulation must reproduce that, so the separation test below can fail.
    assert round(_delta_e("#d28e05", "#e76624", "deutan"), 1) == 3.5
    assert round(_delta_e("#d28e05", "#e76624"), 1) == 9.8
    assert _delta_e("#d28e05", "#e76624", "deutan") < _CVD_TARGET


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_chart_series_stay_apart_under_simulated_red_green_colour_blindness(theme):
    # Every pair, not only neighbours: the four series share charts and legends in any order.
    t = _tokens(theme)
    series = [t[f"--series-{i}"] for i in range(1, 5)]
    for i, a in enumerate(series):
        for b in series[i + 1:]:
            for kind in ("protan", "deutan"):
                assert _delta_e(a, b, kind) >= _CVD_TARGET, (theme, kind, a, b, round(_delta_e(a, b, kind), 1))
            assert _delta_e(a, b) >= _NORMAL_FLOOR, (theme, "normal", a, b, round(_delta_e(a, b), 1))


def test_every_view_is_routed_and_uses_its_api():
    for nav in ("#/opportunities", "#/impact", "#/intervals", "#/artifacts", "#/method"):
        assert f'href="{nav}"' in HTML
    for api in ("/api/impact", "/api/bottlenecks", "/api/artifacts", "/api/artifact/${m[1]}/${m[2]}"):
        assert api in JS, api
    for route in (r"#\/opportunities$", r"#\/impact$", r"#\/intervals$", r"#\/artifacts$",
                  r"#\/artifact\/(op-[0-9a-f]{12})\/([a-z_]+\.md)$"):
        assert route in JS, route


def test_wording_keeps_estimates_hypotheses_and_intervals_honest():
    # Unavailable figures stay unavailable.
    assert "Not calculated" in JS and "None reported" in JS and "Return on investment" in JS
    assert "usd_per_month" not in JS and "totals.monthly" not in JS and "ROI" not in JS.replace("no ROI", "")
    # Intervals are never presented as processing or resolution time.
    for phrase in re.findall(r"[^.\"`]*processing time[^.\"`]*", JS):
        assert "not processing time" in phrase, phrase
    assert "resolution time" not in JS.lower()
    # No statistic below the minimum sample: the view prints "Not computed" with n.
    assert "Not computed (n" in JS
    # Finding types are labelled on the new views.
    for label in ('observed: "Observed"', 'estimate: "Estimate"', 'hypothesis: "Hypothesis"', 'unavailable: "Unavailable"'):
        assert label in JS


def test_the_filter_counter_counts_the_rows_the_tables_show():
    # One selection feeds the counter, the tables, the chart and the empty states.
    view = JS[JS.index("async function viewOverview("):JS.index("async function viewTotals(")]
    assert "const groups = ov.case_groups.filter((r) => rowMatches(r, f));" in view
    assert "const patterns = ov.recurring_patterns.filter((r) => rowMatches(r, f));" in view
    assert 'rows: groups,' in view and 'rows: patterns,' in view
    assert "groups.length ? [rangeRows(groups" in view and "patterns.length ? patternsTable" in view
    assert "groups.some((g) => g.opportunity_id === sr.opportunity_id)" in view       # chart series
    assert ('filterBar(ctx, f, { groups: f.kind === "recurring_process" ? 0 : groups.length, '
            'patterns: f.kind === "exception_handling" ? 0 : patterns.length })') in view
    assert view.count("rowMatches(") == 2


def test_each_opportunity_count_is_labelled_with_its_unit():
    helper = JS[JS.index("function countingUnits("):JS.index("async function viewOpportunity(")]
    for label in ('"Reviewer cases", o.cases.length', '"Incidents", f.incidents', '"Cited messages", f.messages',
                  '"Threads", f.threads', '"Occurrences", f.incidents', "Not counted: "):
        assert label in helper, label
    assert "not expected to match" in helper
    view = JS[JS.index("async function viewOpportunity("):JS.index("async function viewOpportunity(") + 4000]
    assert "out.push(countingUnits(o));" in view
    assert "so appearances are not messages" in JS


def test_every_empty_selection_says_which_filter_excludes_the_rows():
    helper = JS[JS.index("function whyNoRows("):JS.index("function periodLabel(")]
    # Each active filter is tried alone through the same rowMatches; nothing is recomputed.
    assert "rows.filter((r) => rowMatches(r, { ...NO_FILTER, ...part }))" in helper
    for reason in ("the selected opportunity is not a ${noun}", "no ${noun} has confidence",
                   "no ${noun} has a counted ${unit}", "each filter keeps some ${noun}s"):
        assert reason in helper, reason
    overview = JS[JS.index("async function viewOverview("):JS.index("async function viewTotals(")]
    report = JS[JS.index("async function viewReport("):JS.index("// ---------- context panel")]
    assert overview.count('whyNoRows(ov.case_groups, f, "case group", "incident")') == 2
    assert overview.count('whyNoRows(ov.recurring_patterns, f, "recurring pattern", "occurrence")') == 1
    assert report.count("whyNoRows(") == 2 and 'emptyState("No case group in this selection", null)' not in report
    # The old texts that named no cause are gone, and so is the misleading period cause.
    assert "Adjust or clear the filters to see the case groups." not in JS
    assert '"Adjust or clear the filters."' not in JS
    assert 'hasPeriod(f) ? `Nothing was counted ${periodLabel(f)} for the selected case groups.` : "Adjust the filters."' not in JS


def test_identifiers_are_not_broken_mid_word():
    rule = re.search(r"^\.mono \{[^}]*\}", CSS, re.M).group(0)
    assert "break-all" not in rule and "overflow-wrap: break-word" in rule


def test_documents_are_rendered_from_text_nodes_only():
    renderer = JS[JS.index("function docRenderer"):JS.index("async function viewArtifact(")]
    assert "createTextNode" in renderer and "innerHTML" not in renderer
    assert 'h("pre", { text:' in renderer  # code fences keep their text verbatim


@pytest.fixture(scope="module")
def server():
    if not INVENTORY.is_file():
        pytest.skip("no inventory; run python -m observation_agent.ingest first")
    srv = build_server(dash.Dashboard(ROOT), port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def test_static_files_are_served_with_the_security_headers(server):
    for path in ("/", "/static/app.js", "/static/theme.js", "/static/style.css"):
        with urllib.request.urlopen(server + path, timeout=10) as r:
            assert r.status == 200
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
            assert r.headers["X-Content-Type-Options"] == "nosniff"
