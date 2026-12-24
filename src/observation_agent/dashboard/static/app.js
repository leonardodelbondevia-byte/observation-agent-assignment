// Observation Agent dashboard. Plain JavaScript, no dependencies.
// Every figure comes from the API exactly as the pipeline computed it; this
// script only formats, filters rows, sorts and draws. Filters select rows and
// months; they never recompute an estimate. Chart geometry and counting the
// units of the selected months are the only arithmetic here.
// Text is always inserted with textContent, never as HTML.
"use strict";

const app = document.getElementById("app");
const tip = document.getElementById("tip");
const cache = new Map();
const OP_ID = /^op-[0-9a-f]{12}$/;
const LEVEL_ORDER = ["high", "medium", "low"];
const KIND_LABEL = { exception_handling: "Documented incidents (case groups)", recurring_process: "Archive occurrences (recurring patterns)" };
// How many opportunity citations have a published quote, and how the rest are accounted for.
const quoteBreakdown = (eq) => `${eq.quotes_published} quotes published + ${eq.withheld_privacy} withheld for privacy + ${eq.no_publishable_quote} without a publishable quote = ${eq.citations} citations`;
const noQuoteLabel = (status) => (status === "withheld_privacy" ? "Quote withheld by the privacy check" : "No publishable quote");
const ROLE_MEANING = {
  event: "An event message of the case: the earliest one dates the incident.",
  restatement: "Restates a message the case already cites; it adds no new event.",
  no_claim_evidence: "Cited by the reviewer and resolved, but none of the case's checkable claims is found in it.",
  occurrence: "One occurrence (thread) of the recurring pattern.",
  unresolved: "The citation could not be resolved to a message.",
};
const kindChip = (category) => (category === "exception_handling" ? chip("Case group", "group") : chip("Recurring pattern", "pattern"));

// ---------- helpers --------------------------------------------------------

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const SVGNS = "http://www.w3.org/2000/svg";
function s(tag, attrs, ...children) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v !== null && v !== undefined) el.setAttribute(k, v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

// Positions go through the CSSOM (allowed by the page's CSP), never a style attribute.
function place(el, props) {
  for (const [k, v] of Object.entries(props)) el.style[k] = v;
  return el;
}

async function api(url) {
  if (!cache.has(url)) {
    cache.set(url, fetch(url).then(async (r) => {
      if (!r.ok) throw new Error(r.status === 404 ? "Not found" : `Request failed (${r.status})`);
      return r.json();
    }));
  }
  try { return await cache.get(url); } catch (e) { cache.delete(url); throw e; }
}

const usdFmt = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const usd0Fmt = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const numFmt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const usd = (v) => (v === null || v === undefined ? "—" : usdFmt.format(v));
const num = (v) => (v === null || v === undefined ? "—" : numFmt.format(v));
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function monthLabel(m) { const [y, mm] = m.split("-"); return `${MONTHS[+mm - 1]} ${y}`; }
function monthRange(first, last) {
  const out = []; let [y, m] = first.split("-").map(Number);
  const [ly, lm] = last.split("-").map(Number);
  while (y < ly || (y === ly && m <= lm)) { out.push(`${y}-${String(m).padStart(2, "0")}`); m += 1; if (m > 12) { m = 1; y += 1; } }
  return out;
}
const humanize = (t) => (t || "").replace(/_/g, " ");
const plural = (n, word) => `${word}${n === 1 ? "" : "s"}`;
let uid = 0;
const nextId = (prefix) => `${prefix}-${++uid}`;

// Axis scale: round tick steps (1, 2, 2.5, 5 x 10^k). Geometry only.
function niceScale(max, count) {
  const raw = Math.max(max, 1e-9) / (count || 4);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * mag;
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(v);
  return { top, ticks };
}

const href = {
  opportunity: (id) => `#/opportunity/${id}`,
  month: (id, m) => `#/opportunity/${id}/month/${m}`,
  case: (id) => `#/case/${id}`,
  message: (path, mid) => `#/message/${encodeURIComponent(path)}/${encodeURIComponent(mid)}`,
};
const link = (url, text, attrs) => h("a", { href: url, ...(attrs || {}) }, text);
const messageLink = (m) => link(href.message(m.path, m.message_id), m.path, { class: "mono" });

function chip(text, kind) { return h("span", { class: `chip${kind ? ` chip-${kind}` : ""}`, text }); }
const hypothesisChip = () => chip("Hypothesis", "hyp");
function statusTag(kind, label) {
  return h("span", { class: `status ${kind}` }, h("span", { class: "dot", "aria-hidden": "true" }), label);
}
function ruleTag(status) {
  return status === "sufficient" ? statusTag("pass", "Rule met") : statusTag("warn", "Rule not met");
}
function button(label, onClick, cls, attrs) {
  return h("button", { type: "button", class: `btn ${cls || "btn-ghost"}`, on: { click: onClick }, ...(attrs || {}) }, label);
}

// An explanation on hover and keyboard focus (and tap); its text is also the accessible name.
function info(text, about) {
  return withTip(h("button", { type: "button", class: "info", "aria-label": `About ${about || "this"}: ${text}` }, "i"), text);
}

function pageHead(opts) {
  const crumbs = opts.crumbs ? h("p", { class: "eyebrow" },
    opts.crumbs.map((c, i) => [i ? h("span", { class: "sep", "aria-hidden": "true", text: "/" }) : null, c])) : null;
  return h("header", { class: "page-head" },
    h("div", { class: "page-head-main" }, crumbs,
      h("h1", { class: opts.mono ? "mono" : null, text: opts.title }),
      opts.lede ? h("p", { class: "lede", text: opts.lede }) : null,
      opts.chips && opts.chips.length ? h("div", { class: "chips" }, opts.chips) : null),
    opts.actions ? h("div", { class: "page-actions" }, opts.actions) : null);
}
function layer(title) { return h("h2", { class: "layer-title", text: title }); }

function card(title, note, body, opts) {
  const o = opts || {};
  return h("section", { class: `card${o.variant ? ` ${o.variant}` : ""}`, id: o.id || null, tabindex: o.id ? "-1" : null },
    title ? h("div", { class: "card-head" },
      h("div", { class: "card-head-text" }, h("h2", { text: title }), note ? h("p", { class: "card-note", text: note }) : null),
      o.action || null) : null,
    ...(Array.isArray(body) ? body : [body]));
}

// A plain table, for short fixed content (and the printable summary).
function table(headers, rows, opts) {
  const o = opts || {};
  const cls = (x) => [x.num ? "num" : null, x.cls || null].filter(Boolean).join(" ") || null;
  const thead = h("thead", {}, h("tr", {}, headers.map((x) => h("th", { class: x.num ? "num" : null, scope: "col" }, x.label))));
  const tbody = h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => h("td", { class: cls(headers[i]), "data-label": headers[i].label }, c)))));
  const tableCls = [o.stack === false ? null : "stack", o.dense ? "dense" : null, o.technical ? "table-technical" : null].filter(Boolean).join(" ");
  return h("div", { class: "table-scroll" }, h("table", { class: tableCls || null }, thead, tbody));
}

function kpi(label, value, sub, opts) {
  const o = opts || {};
  return h("div", { class: `kpi${o.hero ? " kpi-hero" : ""}` },
    h("div", { class: "kpi-label" }, h("span", { text: label }),
      h("span", { class: "kpi-tools" }, o.info ? info(o.info, label) : null, o.chip || null)),
    h("div", { class: `kpi-value${o.muted ? " muted" : ""}`, text: value }),
    o.extra || null,
    sub ? h("div", { class: "kpi-sub", text: sub }) : null,
    o.href ? link(o.href, o.hrefText || "Details →", { class: "kpi-link" }) : null);
}

const list = (items) => h("ul", { class: "plain" }, items.map((t) => h("li", {}, t)));

function emptyState(title, text, action) {
  return h("div", { class: "state state-empty" },
    h("div", { class: "state-icon", "aria-hidden": "true", text: "∅" }),
    h("p", { class: "state-title", text: title }),
    text ? h("p", { class: "state-text", text }) : null,
    action || null);
}

function skeleton() {
  return [h("div", { class: "sk sk-line w20" }), h("div", { class: "sk sk-title" }), h("div", { class: "sk sk-line w60" }),
    h("div", { class: "sk-grid" }, [1, 2, 3].map(() => h("div", { class: "sk sk-card" }))), h("div", { class: "sk sk-block" })];
}

function errorState(e) {
  const missing = e && e.message === "Not found";
  return [h("section", { class: "state state-error", role: "alert" },
    h("div", { class: "state-icon", "aria-hidden": "true", text: "!" }),
    h("h1", { class: "state-title", text: missing ? "This item is not available" : "This view could not be loaded" }),
    h("p", { class: "state-text", text: missing
      ? "It does not exist, or it is not one of the cited messages the dashboard is allowed to show."
      : "The local dashboard server did not answer as expected. Check that it is still running, then try again." }),
    h("div", { class: "state-actions" }, missing ? null : button("Try again", () => render(true), "btn-primary"),
      link("#/", "Back to the overview", { class: "btn btn-ghost" })))];
}

// Tooltips: on hover and keyboard focus; never the only way to read a value.
let tipSource = null;
function withTip(el, text) { el.setAttribute("data-tip", text); return el; }
function showTip(e) {
  const t = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
  if (!t) return;
  tipSource = t;
  tip.textContent = t.getAttribute("data-tip");
  tip.hidden = false;
  const r = t.getBoundingClientRect();
  const x = e.clientX || r.left + r.width / 2;
  const y = e.clientY || r.top;
  tip.style.left = `${Math.max(8, Math.min(x + 14, window.innerWidth - 320))}px`;
  const below = y < 140;
  tip.style.top = below ? `${(e.clientY ? y : r.bottom) + 16}px` : `${Math.max(y - 12 - tip.offsetHeight, 8)}px`;
}
function hideTip() { tip.hidden = true; tipSource = null; }
document.addEventListener("mouseover", showTip);
document.addEventListener("focusin", showTip);
// A tooltip opened by keyboard focus stays until focus moves, whatever the pointer does.
document.addEventListener("mouseout", () => { if (!(tipSource && tipSource === document.activeElement)) hideTip(); });
document.addEventListener("focusout", hideTip);
// Scrolling hides a hover tooltip; a tooltip opened by keyboard focus follows its element.
window.addEventListener("scroll", () => {
  if (tipSource && tipSource === document.activeElement) showTip({ target: tipSource });
  else hideTip();
}, { passive: true });

// ---------- URL state: route path plus query (filters, open panel) ----------

function parseHash(hash) {
  const raw = hash || location.hash || "#/";
  const i = raw.indexOf("?");
  return { path: i < 0 ? raw : raw.slice(0, i), params: new URLSearchParams(i < 0 ? "" : raw.slice(i + 1)) };
}
function hashOf(path, params) { const q = params.toString(); return q ? `${path}?${q}` : path; }
function withParams(update, base) {
  const { path, params } = parseHash(base);
  for (const [k, v] of Object.entries(update)) {
    if (v === null || v === undefined || v === "") params.delete(k); else params.set(k, v);
  }
  return hashOf(path, params);
}
function go(hash) { if (hash !== (location.hash || "#/")) location.hash = hash; }

// ---------- filters ----------------------------------------------------------

const FILTER_KEYS = ["op", "kind", "conf", "from", "to"];

function filterContext(ov) {
  const rows = [...ov.case_groups, ...ov.recurring_patterns];
  const firsts = rows.map((r) => r.observation_window.first_month).sort();
  const lasts = rows.map((r) => r.observation_window.last_month).sort();
  return {
    ov, rows,
    ops: new Set(rows.map((r) => r.opportunity_id)),
    kinds: [...new Set(rows.map((r) => r.category))],
    confs: [...new Set(rows.map((r) => r.confidence))].sort((a, b) => LEVEL_ORDER.indexOf(a) - LEVEL_ORDER.indexOf(b)),
    months: monthRange(firsts[0], lasts[lasts.length - 1]),
  };
}

// Only values that exist in the data are accepted; anything else is ignored.
function readFilters(params, ctx) {
  const pick = (k, ok) => (ok(params.get(k)) ? params.get(k) : "");
  const f = {
    op: pick("op", (v) => ctx.ops.has(v)),
    kind: pick("kind", (v) => ctx.kinds.includes(v)),
    conf: pick("conf", (v) => ctx.confs.includes(v)),
    from: pick("from", (v) => ctx.months.includes(v)),
    to: pick("to", (v) => ctx.months.includes(v)),
  };
  if (f.from && f.to && f.from > f.to) [f.from, f.to] = [f.to, f.from];
  return f;
}
const filtersActive = (f) => FILTER_KEYS.some((k) => f[k]);
const hasPeriod = (f) => !!(f.from || f.to);
const inPeriod = (m, f) => (!f.from || m >= f.from) && (!f.to || m <= f.to);
function filterQuery(f) {
  const p = new URLSearchParams();
  FILTER_KEYS.forEach((k) => { if (f[k]) p.set(k, f[k]); });
  return p;
}
// Units counted in the selected months: a count of documented units, not an estimate.
function periodCount(row, f) {
  return Object.entries(row.incidents_by_month).reduce((acc, [m, n]) => acc + (inPeriod(m, f) ? n : 0), 0);
}
function rowMatches(row, f) {
  if (f.op && row.opportunity_id !== f.op) return false;
  if (f.kind && row.category !== f.kind) return false;
  if (f.conf && row.confidence !== f.conf) return false;
  if (hasPeriod(f) && periodCount(row, f) === 0) return false;
  return true;
}
// Why a category shows no row: each active filter is tried alone over that category's
// rows (the same rowMatches), so the text names the filter that excludes them instead
// of guessing. It explains the selection only; no value is recomputed.
const NO_FILTER = { op: "", kind: "", conf: "", from: "", to: "" };
function whyNoRows(rows, f, noun, unit) {
  const alone = (part) => rows.filter((r) => rowMatches(r, { ...NO_FILTER, ...part })).length;
  const when = !f.from || !f.to ? periodLabel(f) : f.from === f.to ? `in ${monthLabel(f.from)}` : `in ${periodLabel(f)}`;
  const reasons = [];
  if (f.op && !alone({ op: f.op })) reasons.push(`the selected opportunity is not a ${noun}`);
  if (f.conf && !alone({ conf: f.conf })) reasons.push(`no ${noun} has confidence “${f.conf}”`);
  if (hasPeriod(f) && !alone({ from: f.from, to: f.to })) reasons.push(`no ${noun} has a counted ${unit} ${when}`);
  if (!reasons.length) return `Why: each filter keeps some ${noun}s, but no ${noun} passes all of them together. Remove one filter to see them.`;
  return `Why: ${reasons.join("; ")}. Remove ${reasons.length === 1 ? "that filter" : "those filters"} to see them.`;
}
function periodLabel(f) {
  if (f.from && f.to) return `${monthLabel(f.from)} – ${monthLabel(f.to)}`;
  return f.from ? `from ${monthLabel(f.from)}` : `until ${monthLabel(f.to)}`;
}

function setFilter(key, value) {
  const { params } = parseHash();
  const update = { [key]: value || null, panel: null };
  if (key === "from" && value && params.get("to") && value > params.get("to")) update.to = value;
  if (key === "to" && value && params.get("from") && value < params.get("from")) update.from = value;
  go(withParams(update));
}
const clearFilters = () => go(withParams({ op: null, kind: null, conf: null, from: null, to: null, panel: null }));

function filterBar(ctx, f, shown) {
  const opt = (value, label, current) => h("option", { value, selected: value === current, text: label });
  const field = (id, label, control, tipText) => h("div", { class: "field" },
    h("div", { class: "field-label" }, h("label", { for: id, text: label }), tipText ? info(tipText, label) : null), control);
  const select = (id, key, options) => h("select", { id, on: { change: (e) => setFilter(key, e.target.value) } }, options);
  const groups = ctx.ov.case_groups, patterns = ctx.ov.recurring_patterns;
  const monthOptions = (current, empty) => [opt("", empty, current), ctx.months.map((m) => opt(m, monthLabel(m), current))];

  const chips = [];
  const names = Object.fromEntries(ctx.rows.map((r) => [r.opportunity_id, r.name]));
  const add = (label, keys) => chips.push(h("span", { class: "fchip" }, label,
    h("button", { type: "button", class: "fchip-x", "aria-label": `Remove filter: ${label}`,
      on: { click: () => go(withParams(Object.fromEntries([...keys, "panel"].map((k) => [k, null])))) } }, "×")));
  if (f.op) add(`Opportunity: ${names[f.op]}`, ["op"]);
  if (f.kind) add(`Occurrence type: ${KIND_LABEL[f.kind]}`, ["kind"]);
  if (f.conf) add(`Confidence: ${f.conf}`, ["conf"]);
  if (hasPeriod(f)) add(`Period: ${periodLabel(f)}`, ["from", "to"]);

  const active = filtersActive(f);
  return h("section", { class: "filterbar", "aria-label": "Filters" },
    h("div", { class: "filters" },
      field("f-op", "Opportunity", select("f-op", "op", [opt("", "All opportunities", f.op),
        h("optgroup", { label: "Case groups" }, groups.map((r) => opt(r.opportunity_id, r.name, f.op))),
        h("optgroup", { label: "Recurring patterns" }, patterns.map((r) => opt(r.opportunity_id, r.name, f.op)))])),
      field("f-kind", "Occurrence type", select("f-kind", "kind", [opt("", "All types", f.kind), ctx.kinds.map((k) => opt(k, KIND_LABEL[k], f.kind))]),
        "A documented incident is one reviewer case in a case group. An archive occurrence is one thread that follows a recurring pattern."),
      field("f-conf", "Confidence", select("f-conf", "conf", [opt("", "All levels", f.conf), ctx.confs.map((c) => opt(c, c, f.conf))]),
        "The level the pipeline recorded for each opportunity. Only levels present in the data are offered; see Methodology."),
      h("div", { class: "field field-period" },
        h("div", { class: "field-label" }, h("span", { id: "f-period-label", text: "Period" }),
          info("Keeps opportunities with at least one counted unit in these months and narrows the monthly chart. Dollar values are not recalculated for a period.", "Period")),
        h("div", { class: "period" },
          h("select", { id: "f-from", "aria-label": "Period from", on: { change: (e) => setFilter("from", e.target.value) } }, monthOptions(f.from, "From the start")),
          h("span", { class: "period-sep", "aria-hidden": "true", text: "–" }),
          h("select", { id: "f-to", "aria-label": "Period to", on: { change: (e) => setFilter("to", e.target.value) } }, monthOptions(f.to, "To the end"))))),
    h("div", { class: "filter-status" },
      h("p", { class: "filter-count", "aria-live": "polite" },
        `Showing ${shown.groups} of ${groups.length} case groups and ${shown.patterns} of ${patterns.length} recurring patterns`),
      chips.length ? h("div", { class: "fchips", "aria-label": "Active filters" }, chips) : h("span", { class: "fnone", text: "No filters active" }),
      active ? button("Clear all filters", clearFilters, "btn-ghost btn-sm") : null),
    active ? h("p", { class: "filter-note", text: "Filters narrow the rows, counts and chart below. Dollar values remain the pipeline's figures for the full observed window: they are not recalculated for a filter or a period, and the headline figures above always cover all four case groups." }) : null);
}

// ---------- interactive tables ------------------------------------------------

// col(label, {value, text, cell, num, cls, csv, csvLabel, csvOnly, info, sortable})
//   value: the sort key; text: plain text for search and CSV; cell: what is shown.
const col = (label, opts) => ({ label, ...(opts || {}) });
const textOf = (c, r) => {
  if (c.text) return c.text(r);
  const v = c.value ? c.value(r) : "";
  return v === null || v === undefined ? "" : String(v);
};
function compare(x, y) {
  if (typeof x === "number" && typeof y === "number") return x - y;
  return String(x).localeCompare(String(y), "en", { numeric: true, sensitivity: "base" });
}

function dataTable(spec) {
  const shownCols = spec.columns.filter((c) => !c.csvOnly);
  const all = spec.rows.map((r, i) => ({ r, i }));
  const searchable = spec.search ?? all.length > 8;
  const pageSize = spec.pageSize || 25;
  const initialSort = spec.sort ? shownCols.findIndex((c) => c.label === spec.sort[0]) : -1;
  const st = { q: spec.query || "", key: initialSort, dir: spec.sort ? spec.sort[1] : 1, page: 0 };
  const name = spec.name || "table";
  const indicators = [];

  const headCells = shownCols.map((c, ci) => {
    const th = h("th", { class: c.num ? "num" : null, scope: "col" });
    if (c.value && c.sortable !== false) {
      const ind = h("span", { class: "sort-ind", "aria-hidden": "true" });
      indicators[ci] = ind;
      th.append(h("button", { type: "button", class: "sort-btn", title: `Sort by ${c.label}`, on: { click: () => sortBy(ci) } }, h("span", { text: c.label }), ind));
    } else {
      th.append(c.label);
    }
    if (c.info) th.append(info(c.info, c.label));
    return th;
  });
  const tbody = h("tbody");
  const count = h("span", { class: "tt-count" });
  const pager = h("div", { class: "pager" });
  const sortable = shownCols.map((c, i) => [c, i]).filter(([c]) => c.value && c.sortable !== false);
  const sortSelect = sortable.length ? h("select", { class: "tt-sort", "aria-label": `Sort ${name}`,
    on: { change: (e) => { const [k, d] = e.target.value.split(":").map(Number); st.key = k; st.dir = d; st.page = 0; draw(); } } },
  h("option", { value: "-1:1", text: "Original order" }),
  sortable.map(([c, i]) => [h("option", { value: `${i}:1`, text: `${c.label} ↑` }), h("option", { value: `${i}:-1`, text: `${c.label} ↓` })])) : null;

  function sortBy(ci) {
    if (st.key === ci) st.dir = -st.dir; else { st.key = ci; st.dir = shownCols[ci].num ? -1 : 1; }
    st.page = 0; draw();
  }
  function current() {
    const terms = st.q.toLowerCase().split(/\s+/).filter(Boolean);
    const out = terms.length ? all.filter(({ r }) => {
      const hay = spec.columns.map((c) => textOf(c, r)).join(" ").toLowerCase();
      return terms.every((t) => hay.includes(t));
    }) : all.slice();
    if (st.key >= 0) {
      const c = shownCols[st.key];
      out.sort((a, b) => {
        const x = c.value(a.r), y = c.value(b.r);
        const nx = x === null || x === undefined || x === "", ny = y === null || y === undefined || y === "";
        if (nx || ny) return nx === ny ? a.i - b.i : nx ? 1 : -1;
        return compare(x, y) * st.dir || a.i - b.i;
      });
    }
    return out;
  }
  function draw() {
    const rows = current();
    const pages = Math.max(1, Math.ceil(rows.length / pageSize));
    st.page = Math.min(st.page, pages - 1);
    const slice = rows.length > pageSize ? rows.slice(st.page * pageSize, (st.page + 1) * pageSize) : rows;
    tbody.replaceChildren(...(slice.length
      ? slice.map(({ r }) => h("tr", {}, shownCols.map((c) => h("td", {
        class: [c.num ? "num" : null, c.cls || null].filter(Boolean).join(" ") || null, "data-label": c.label,
      }, c.cell ? c.cell(r) : textOf(c, r)))))
      : [h("tr", { class: "empty-row" }, h("td", { colspan: String(shownCols.length) },
        st.q ? `No rows match “${st.q}”.` : (spec.empty || "Nothing to show.")))]));
    headCells.forEach((th, i) => {
      if (i === st.key) th.setAttribute("aria-sort", st.dir > 0 ? "ascending" : "descending"); else th.removeAttribute("aria-sort");
      if (indicators[i]) indicators[i].textContent = i === st.key ? (st.dir > 0 ? "↑" : "↓") : "";
    });
    if (sortSelect) sortSelect.value = `${st.key}:${st.key >= 0 ? st.dir : 1}`;
    count.textContent = st.q ? `${rows.length} of ${all.length} ${plural(all.length, "row")} match` : `${all.length} ${plural(all.length, "row")}`;
    if (rows.length > pageSize) {
      const lo = st.page * pageSize + 1, hi = Math.min(rows.length, (st.page + 1) * pageSize);
      pager.hidden = false;
      pager.replaceChildren(
        h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: st.page === 0, on: { click: () => { st.page -= 1; draw(); } } }, "← Previous"),
        h("span", { class: "pager-text", text: `Rows ${lo}–${hi} of ${rows.length}` }),
        h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: st.page >= pages - 1, on: { click: () => { st.page += 1; draw(); } } }, "Next →"));
    } else {
      pager.hidden = true;
      pager.replaceChildren();
    }
  }

  const tools = [];
  if (searchable) {
    const id = nextId("tsearch");
    const input = h("input", { id, type: "search", placeholder: `Search ${name}`, autocomplete: "off",
      on: { input: (e) => { st.q = e.target.value; st.page = 0; draw(); } } });
    input.value = st.q;
    tools.push(h("div", { class: "tt-search" }, h("label", { class: "sr-only", for: id, text: `Search ${name}` }), input));
  }
  tools.push(count);
  if (sortSelect) tools.push(sortSelect);
  if (spec.file) {
    tools.push(withTip(button("Export CSV", () => exportCsv(spec, current()), "btn-ghost btn-sm"),
      "Downloads every row that matches the current filters and search, from all pages, as shown here."));
  }
  const foot = spec.foot ? h("tfoot", {}, h("tr", {}, spec.foot.map((v, i) => h("td", {
    class: shownCols[i].num ? "num" : null, "data-label": v === "" ? null : shownCols[i].label }, v)))) : null;
  const tall = spec.tall ?? all.length > 12;
  const tableCls = ["stack", spec.dense ? "dense" : null, spec.technical ? "table-technical" : null].filter(Boolean).join(" ");
  draw();
  return h("div", { class: "dt" },
    h("div", { class: "tt-bar" }, tools),
    h("div", { class: `table-scroll${tall ? " tall" : ""}` }, h("table", { class: tableCls }, h("thead", {}, h("tr", {}, headCells)), tbody, foot)),
    pager);
}

// CSV of the rows given, with the exported columns. Cells that a spreadsheet
// could read as a formula are prefixed with an apostrophe.
function csvCell(v) {
  let text = v === null || v === undefined ? "" : String(v);
  if (/^[=+\-@\t\r]/.test(text) && !/^-?\d+(\.\d+)?$/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}
function exportCsv(spec, rows) {
  const cols = spec.columns.filter((c) => c.csv !== false);
  const lines = [cols.map((c) => c.csvLabel || c.label),
    ...rows.map(({ r }) => cols.map((c) => (typeof c.csv === "function" ? c.csv(r) : textOf(c, r))))];
  download(`observation-agent-${spec.file}.csv`, `\ufeff${lines.map((l) => l.map(csvCell).join(",")).join("\r\n")}\r\n`, "text/csv;charset=utf-8");
}
function download(filename, content, type) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = h("a", { href: url, download: filename, class: "sr-only" });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------- charts -----------------------------------------------------------

// A low-high range with the base value marked, on a 0..top scale (HTML).
function rangeBar(sc, top) {
  const pct = (v) => `${(v / top) * 100}%`;
  return h("div", { class: "rangebar", "aria-hidden": "true" },
    h("div", { class: "rb-track" }),
    place(h("div", { class: "rb-range" }), { left: pct(sc.low), width: `calc(${pct(sc.high)} - ${pct(sc.low)})` }),
    place(h("div", { class: "rb-dot" }), { left: pct(sc.base) }));
}

// Potentially automatable effort per case group over the window: base with low-high range.
// The scale always spans all groups, so filtering does not rescale the bars.
function rangeRows(rows, allRows) {
  const scale = niceScale(Math.max(...allRows.map((r) => r.window.automatable_usd_hypothesis.high)), 4);
  const items = rows.map((r) => {
    const a = r.window.automatable_usd_hypothesis;
    const row = h("a", { class: "range-row", href: href.opportunity(r.opportunity_id),
      "aria-label": `${r.name}: base ${usd(a.base)}, range ${usd(a.low)} to ${usd(a.high)} (hypothesis)` },
    h("div", { class: "range-name", text: r.name }),
    rangeBar(a, scale.top),
    h("div", { class: "range-value" }, usd(a.base), h("small", { text: `${usd0Fmt.format(a.low)} – ${usd0Fmt.format(a.high)}` })));
    return withTip(row, `${r.name}: base ${usd(a.base)}; low ${usd(a.low)}, high ${usd(a.high)}. Hypothesis, observed window.`);
  });
  const axis = h("div", { class: "range-scale", "aria-hidden": "true" }, h("span", {}),
    h("div", { class: "ticks" }, scale.ticks.map((t) => h("span", { text: usd0Fmt.format(t) }))), h("span", {}));
  return h("div", { class: "ranges", role: "list", "aria-label": "Potentially automatable effort per case group (hypothesis)" }, items, axis);
}

// Counts per month, stacked by series (slots 1-4, fixed by entity), each segment a link.
function stackedMonths(months, series, opts) {
  const W = 880, H = 250, left = 44, right = 28, bottom = 38, top = 14;
  const totals = months.map((m) => series.reduce((acc, sr) => acc + (sr.counts[m] || 0), 0));
  const scale = niceScale(Math.max(1, ...totals), 4);
  const ticks = scale.ticks.filter((t) => Number.isInteger(t));
  const step = (W - left - right) / months.length;
  const bw = Math.max(6, Math.min(22, step - 6));
  const y = (v) => H - bottom - (v / scale.top) * (H - bottom - top);
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label });
  ticks.forEach((v) => {
    svg.append(s("line", { class: v === 0 ? "axis" : "grid", x1: left, x2: W - right, y1: y(v), y2: y(v) }));
    svg.append(s("text", { x: left - 10, y: y(v) + 4, "text-anchor": "end" }, v));
  });
  const sparse = months.length <= 8;
  months.forEach((m, i) => {
    const x0 = left + i * step + (step - bw) / 2;
    let acc = 0;
    series.forEach((sr) => {
      const c = sr.counts[m] || 0;
      if (!c) return;
      const y1 = y(acc + c), y0 = y(acc);
      const a = s("a", { href: href.month(sr.opportunity_id, m),
        "aria-label": `${sr.name}, ${monthLabel(m)}: ${c} ${plural(c, opts.unit)}` });
      withTip(a, `${sr.name} · ${monthLabel(m)}: ${c} ${plural(c, opts.unit)}. Open the cited messages.`);
      // 2px surface gap between stacked segments.
      a.append(s("rect", { class: sr.slot, x: x0, y: y1 + 1, width: bw, height: Math.max(1, y0 - y1 - 2), rx: 3 }));
      svg.append(a);
      acc += c;
    });
    // Quarter ticks (every month on a short range); the year is spelled out on January
    // and on the first month, unless a January follows within two months.
    const mm = m.slice(5);
    const first = i === 0 && (sparse || !["11", "12"].includes(mm));
    if (sparse || ["01", "04", "07", "10"].includes(mm) || first) {
      svg.append(s("text", { x: x0 + bw / 2, y: H - bottom + 18, "text-anchor": "middle" }, mm === "01" || i === 0 ? monthLabel(m) : MONTHS[+mm - 1]));
    }
  });
  return h("div", { class: "chart-scroll" }, svg);
}

function legend(series) {
  return h("div", { class: "legend" }, series.map((sr) => h("span", {}, h("i", { class: `swatch ${sr.slot}`, "aria-hidden": "true" }), sr.name)));
}

function monthsTable(months, series, unit, file) {
  const rows = months.filter((m) => series.some((sr) => sr.counts[m]));
  return h("details", { class: "table-view" }, h("summary", { text: "Show as table" }),
    dataTable({ name: "months", file, search: false, tall: false, dense: true, rows,
      columns: [col("Month", { value: (m) => m, text: (m) => monthLabel(m) }),
        ...series.map((sr) => col(sr.name, { num: true, value: (m) => sr.counts[m] || 0,
          cell: (m) => (sr.counts[m] ? link(href.month(sr.opportunity_id, m), String(sr.counts[m])) : "—") }))] }),
    h("p", { class: "note-line", text: `Counts of ${unit}s per month. A count is not a monthly estimate.` }));
}

// ---------- shared explanations (wording follows the pipeline's own definitions) ------

function explain(ov, md) {
  const fr = md.frequency_rule, rate = ov.hourly_rate_usd;
  return {
    automatable: `Upper bound of the handling effort for activities that the reviewer tags point to automation: documented incidents × unvalidated minutes per activity × $${rate}/hour, over the observed window. A hypothesis, not a saving.`,
    total: `All four handling activities for every documented incident, at unvalidated minutes per activity and $${rate}/hour, over the observed window. A hypothesis, not a measured time.`,
    monthly: `Computed only for a case group that meets the frequency rule: at least ${fr.min_incidents} incidents, at least ${fr.min_active_months} active months and no month above ${fr.max_single_month_share * 100}% of its incidents. No case group meets it.`,
    proven: "A saving would count as proven only after validation in operation. None has been carried out.",
    citations: "Counts Message-IDs, not quotes: every cited file is opened in the raw corpus and its Message-ID header compared with the one cited. Published quotes are checked separately, verbatim in the raw text (through the original text where identifiers are masked); a citation can be verified without a quote.",
    rule: `Heuristic and configurable: at least ${fr.min_incidents} units, at least ${fr.min_active_months} active months, no month above ${fr.max_single_month_share * 100}% of the units.`,
    confidence: "Case groups are always low (curated sample, unvalidated minutes). Recurring patterns take the detector's level, capped at medium. See Methodology.",
    occurrences: "Threads in this archive that follow the pattern. A count of threads, not an effort or cost.",
    period: "Units counted in the selected months. A count, not an estimate.",
  };
}

// ---------- views ------------------------------------------------------------

function previewButton(r) {
  return h("button", { type: "button", class: "preview-btn", "aria-label": `Preview ${r.name}`,
    on: { click: () => go(withParams({ panel: r.opportunity_id })) } }, "Preview");
}
function opportunityCell(r) {
  return h("div", { class: "opp-cell" }, link(href.opportunity(r.opportunity_id), r.name, { title: r.name }), previewButton(r));
}

async function viewOverview(m, params) {
  const [ov, md] = await Promise.all([api("/api/overview"), api("/api/method")]);
  const ctx = filterContext(ov);
  const f = readFilters(params, ctx);
  const X = explain(ov, md);
  const eq = ov.validation.evidence_quotes;
  const t = ov.totals, w = t.window, win = t.observation_window;
  const period = win ? `${monthLabel(win.first_month)} – ${monthLabel(win.last_month)}, ${win.months} months` : "observed window";
  const v = ov.validation.opportunities;
  const slots = new Map(ov.case_groups.map((r, i) => [r.opportunity_id, `s${i + 1}`]));
  const groups = ov.case_groups.filter((r) => rowMatches(r, f));
  const patterns = ov.recurring_patterns.filter((r) => rowMatches(r, f));
  const active = filtersActive(f);
  const suffix = active ? "-filtered" : "";

  const kpis = h("div", { class: "kpis kpis-summary" },
    kpi("Potentially automatable effort · observed window", usd(w.automatable_usd_hypothesis.base),
      `Range ${usd(w.automatable_usd_hypothesis.low)} – ${usd(w.automatable_usd_hypothesis.high)} · ${period}`,
      { href: "#/totals", hrefText: "How the window total adds up →", chip: hypothesisChip(), hero: true, info: X.automatable,
        extra: rangeBar(w.automatable_usd_hypothesis, w.automatable_usd_hypothesis.high) }),
    kpi("Estimated handling effort · observed window", usd(w.total_usd.base),
      `${num(w.total_hours.base)} h base · range ${usd(w.total_usd.low)} – ${usd(w.total_usd.high)}`,
      { href: "#/totals", hrefText: "See per case group →", chip: hypothesisChip(), hero: true, info: X.total, extra: rangeBar(w.total_usd, w.total_usd.high) }),
    kpi("Monthly estimate", "Not calculated",
      `${t.groups_meeting_frequency_rule} of ${t.groups} case groups meet the frequency rule`, { muted: true, info: X.monthly, href: "#/method", hrefText: "Why →" }),
    kpi("Proven savings", "None reported", "Nothing validated in operation; no ROI is reported", { muted: true, info: X.proven }),
    kpi("Message-IDs verified against raw files", `${eq.message_ids_verified} / ${eq.citations}`,
      `Message-IDs, not quotes: ${quoteBreakdown(eq)}`, { info: X.citations, href: "#/method?section=m-evidence", hrefText: "What each check proves →" }));

  const periodCol = hasPeriod(f) ? [col("In selected period", { num: true, value: (r) => periodCount(r, f), info: X.period })] : [];
  const groupsTable = dataTable({
    name: "case groups", file: `case-groups${suffix}`, rows: groups, search: false, tall: false,
    empty: "No case group matches the filters.",
    columns: [
      col("Rank", { num: true, cls: "rank", value: (r) => r.rank }),
      col("Opportunity", { cls: "name-cell", value: (r) => r.name, cell: opportunityCell }),
      col("Incidents", { num: true, value: (r) => r.count, cell: (r) => link(href.opportunity(r.opportunity_id), String(r.count)) }),
      ...periodCol,
      col("Active months", { num: true, value: (r) => r.active_months }),
      col("Frequency rule", { value: (r) => (r.frequency_rule === "sufficient" ? "met" : "not met"), info: X.rule,
        cell: (r) => withTip(h("span", { tabindex: "0" }, ruleTag(r.frequency_rule)), r.frequency_rule_reason || "Rule met") }),
      col("Automatable, base", { num: true, value: (r) => r.window.automatable_usd_hypothesis.base, text: (r) => usd(r.window.automatable_usd_hypothesis.base),
        csvLabel: "Automatable effort, base (USD, window, hypothesis)", csv: (r) => r.window.automatable_usd_hypothesis.base,
        cell: (r) => link(href.opportunity(r.opportunity_id), usd(r.window.automatable_usd_hypothesis.base), { class: "strong" }) }),
      col("Range (low – high)", { num: true, value: (r) => r.window.automatable_usd_hypothesis.low, csv: false,
        text: (r) => `${usd(r.window.automatable_usd_hypothesis.low)} – ${usd(r.window.automatable_usd_hypothesis.high)}` }),
      col("Automatable, low (USD)", { csvOnly: true, text: (r) => String(r.window.automatable_usd_hypothesis.low) }),
      col("Automatable, high (USD)", { csvOnly: true, text: (r) => String(r.window.automatable_usd_hypothesis.high) }),
      col("Total effort, base", { num: true, value: (r) => r.window.total_usd.base, text: (r) => usd(r.window.total_usd.base),
        csvLabel: "Total effort, base (USD, window, hypothesis)", csv: (r) => r.window.total_usd.base }),
      col("Cases supported", { num: true, value: (r) => r.support.supported || 0, text: (r) => `${r.support.supported || 0} of ${r.cases}` }),
      col("Confidence", { value: (r) => r.confidence, info: X.confidence }),
      col("Opportunity ID", { csvOnly: true, text: (r) => r.opportunity_id }),
    ],
  });
  const groupsSection = f.kind === "recurring_process"
    ? card("Case groups", null, emptyState("Case groups are hidden by the occurrence-type filter", "Choose “All types” or “Documented incidents” to show them.", button("Clear all filters", clearFilters)))
    : card("Case groups",
      "Quantified over the observed window. Hours and dollars are hypotheses: documented incidents × unvalidated minutes per activity × the blended hourly rate; automatable effort is an upper bound. No group meets the frequency rule, so no monthly value is shown.",
      groups.length ? [rangeRows(groups, ov.case_groups), h("h3", { text: "Detail" }), groupsTable]
        : emptyState("No case group matches the filters", whyNoRows(ov.case_groups, f, "case group", "incident"), button("Clear all filters", clearFilters)),
      { action: link("#/totals", "Window total →", { class: "card-action" }) });

  const chartMonths = ov.incidents_by_month.months.filter((mm) => inPeriod(mm, f));
  const series = ov.incidents_by_month.series.filter((sr) => groups.some((g) => g.opportunity_id === sr.opportunity_id))
    .map((sr) => ({ ...sr, slot: slots.get(sr.opportunity_id) }));
  const hasCounts = series.some((sr) => chartMonths.some((mm) => sr.counts[mm]));
  const monthsCard = f.kind === "recurring_process" ? null : card("Documented incidents per month",
    "Curated sample of reviewer cases, by the month of each case's first event message. A count per month, not a monthly rate: the concentration in a few months is why no monthly estimate is computed.",
    hasCounts ? [legend(series),
      stackedMonths(chartMonths, series, { unit: "incident", label: "Documented incidents per month, stacked by case group" }),
      monthsTable(chartMonths, series, "incident", `incidents-per-month${suffix}`)]
      : emptyState("No documented incidents in this selection", groups.length
        ? `Nothing was counted ${periodLabel(f)} for the selected case groups.` : whyNoRows(ov.case_groups, f, "case group", "incident")));

  const patternsTable = dataTable({
    name: "recurring patterns", file: `recurring-patterns${suffix}`, rows: patterns, tall: false,
    empty: "No recurring pattern matches the filters.",
    columns: [
      col("Rank", { num: true, cls: "rank", value: (r) => r.rank }),
      col("Recurring pattern", { cls: "name-cell", value: (r) => r.name, cell: opportunityCell }),
      col("Occurrences (threads)", { num: true, value: (r) => r.count, info: X.occurrences, cell: (r) => link(href.opportunity(r.opportunity_id), String(r.count)) }),
      ...periodCol,
      col("Active months", { num: true, value: (r) => r.active_months }),
      col("Frequency rule", { value: (r) => (r.frequency_rule === "sufficient" ? "met" : "not met"), info: X.rule,
        cell: (r) => withTip(h("span", { tabindex: "0" }, ruleTag(r.frequency_rule)), r.frequency_rule_reason || "Rule met") }),
      col("Observed occurrences / month", { num: true, value: (r) => r.observed_occurrences_per_month,
        text: (r) => (r.observed_occurrences_per_month === null ? "—" : num(r.observed_occurrences_per_month)),
        info: "Threads per month in this archive, shown only where the frequency rule is met. Not an effort or cost estimate." }),
      col("Confidence", { value: (r) => r.confidence, info: X.confidence }),
      col("Opportunity ID", { csvOnly: true, text: (r) => r.opportunity_id }),
    ],
  });
  const patternsSection = f.kind === "exception_handling"
    ? card("Recurring patterns", null, emptyState("Recurring patterns are hidden by the occurrence-type filter", "Choose “All types” or “Archive occurrences” to show them.", button("Clear all filters", clearFilters)), { variant: "secondary" })
    : card("Recurring patterns",
      "Observed in the archive, not quantified. Subjects and bodies that recur across threads; a pattern is not a confirmed process and carries no effort assumption, so it has no hours or dollars.",
      [patterns.length ? patternsTable : emptyState("No recurring pattern matches the filters", whyNoRows(ov.recurring_patterns, f, "recurring pattern", "occurrence"), button("Clear all filters", clearFilters)),
        h("p", { class: "note-line" }, `${ov.excluded_candidates} other recurrence candidates were excluded by a fixed filter; `,
          link("#/method", "see the list of ids and reasons"), ".")],
      { variant: "secondary", action: chip("Not quantified", "pattern") });

  const c = ov.cases, corpus = ov.corpus;
  const stat = (value, label, hint) => h("div", { class: "stat" }, h("div", { class: "stat-value", text: value }),
    h("div", { class: "stat-label", text: label }), hint ? h("div", { class: "stat-hint", text: hint }) : null);
  const evidence = card("Evidence base", "What the figures rest on. Not affected by the filters.", h("div", { class: "stats" },
    stat(num(corpus.unique_messages), "Unique messages", `${num(corpus.inventory_records)} files · ${Object.keys(corpus.mailboxes).length} mailboxes`),
    stat(`${corpus.first_date.slice(0, 7)} → ${corpus.last_date.slice(0, 7)}`, "Period", `${corpus.first_date.slice(0, 10)} to ${corpus.last_date.slice(0, 10)} · ${corpus.months_with_messages} months with messages`),
    stat(String(c.total), "Reviewer cases", Object.entries(c.by_support_status).map(([k, n]) => `${n} ${humanize(k)}`).join(" · ")),
    stat(Object.values(c.volume_comparisons).join(" / "), "Volume comparisons", Object.entries(c.volume_comparisons).map(([k, n]) => `${n} ${humanize(k)}`).join(" · ")),
    stat(`${c.outcomes_machine_verified} of ${c.outcomes_claiming_completion}`, "Outcomes verified", `${c.outcomes_claiming_completion} claim completion; ${c.outcomes_machine_verified} verified by the pipeline`),
    stat(String(eq.citations), "Opportunity citations", `${eq.message_ids_verified} Message-IDs verified · ${eq.quotes_published} with a published quote · ${eq.withheld_privacy} withheld for privacy · ${eq.no_publishable_quote} without a publishable quote`),
    stat(num(ov.validation.case_citations_validated), "Case citations", `validated · ${num(ov.validation.case_spans_validated)} spans`),
    stat(num(ov.validation.extractions), "Extractions", `records · ${num(ov.validation.extraction_spans_validated)} spans validated`)),
  { variant: "technical" });

  return [pageHead({ crumbs: [h("span", { text: "Operations overview" })], title: "Where operational time goes",
    lede: "Ranked opportunities from a company email archive. Every number links to the messages it comes from. Case groups and recurring patterns are kept apart: only case groups carry hours and dollars, and only over the observed window.",
    actions: [link(hashOf("#/report", filterQuery(f)), "Executive summary (PDF)", { class: "btn btn-ghost" })] }),
  layer("Project at a glance"), pipelineSection(ov),
  layer("Effort and value · observed window"),
  kpis,
  filterBar(ctx, f, { groups: f.kind === "recurring_process" ? 0 : groups.length, patterns: f.kind === "exception_handling" ? 0 : patterns.length }),
  layer("Case groups · quantified"), groupsSection, monthsCard,
  layer("Recurring patterns · not quantified"), patternsSection,
  layer("Traceability"), evidence];
}

async function viewTotals() {
  const ov = await api("/api/overview");
  const w = ov.totals.window;
  return [pageHead({ crumbs: [link("#/", "Overview"), h("span", { text: "Window total" })], title: "Window total",
    lede: "The running total adds the four case groups over the observed window. For each group: incidents × minutes per incident (effort assumptions) ÷ 60 × the blended hourly rate. It is not a monthly figure and not a proven saving.",
    chips: [hypothesisChip()] }),
  h("div", { class: "kpis" },
    kpi("Potentially automatable effort · window", usd(w.automatable_usd_hypothesis.base), `Range ${usd(w.automatable_usd_hypothesis.low)} – ${usd(w.automatable_usd_hypothesis.high)}`,
      { chip: hypothesisChip(), extra: rangeBar(w.automatable_usd_hypothesis, w.automatable_usd_hypothesis.high) }),
    kpi("Estimated handling effort · window", usd(w.total_usd.base), `${num(w.total_hours.base)} h base`, { chip: hypothesisChip() }),
    kpi("Monthly total", "Not calculated", "No case group meets the frequency rule", { muted: true }),
    kpi("Proven savings", "None reported", "Nothing validated in operation", { muted: true })),
  card("Counted opportunities", "Totals are the pipeline's rounded sums of exact values, so they can differ from the sum of the rounded rows by a cent.",
    [dataTable({ name: "counted opportunities", file: "window-total", rows: ov.case_groups, search: false, tall: false,
      columns: [
        col("Case group", { cls: "name-cell", value: (r) => r.name, cell: (r) => link(href.opportunity(r.opportunity_id), r.name) }),
        col("Incidents", { num: true, value: (r) => r.count, cell: (r) => link(href.opportunity(r.opportunity_id), String(r.count)) }),
        col("Total effort, base", { num: true, value: (r) => r.window.total_usd.base, text: (r) => usd(r.window.total_usd.base), csv: (r) => r.window.total_usd.base }),
        col("Automatable, low", { num: true, value: (r) => r.window.automatable_usd_hypothesis.low, text: (r) => usd(r.window.automatable_usd_hypothesis.low), csv: (r) => r.window.automatable_usd_hypothesis.low }),
        col("Automatable, base", { num: true, value: (r) => r.window.automatable_usd_hypothesis.base, text: (r) => usd(r.window.automatable_usd_hypothesis.base), csv: (r) => r.window.automatable_usd_hypothesis.base,
          cell: (r) => h("span", { class: "strong", text: usd(r.window.automatable_usd_hypothesis.base) }) }),
        col("Automatable, high", { num: true, value: (r) => r.window.automatable_usd_hypothesis.high, text: (r) => usd(r.window.automatable_usd_hypothesis.high), csv: (r) => r.window.automatable_usd_hypothesis.high }),
      ],
      foot: ["Total", "", usd(w.total_usd.base), usd(w.automatable_usd_hypothesis.low), usd(w.automatable_usd_hypothesis.base), usd(w.automatable_usd_hypothesis.high)] }),
    h("p", { class: "note-line", text: `Monthly total: not calculated. Proven savings: none. ${ov.recurring_patterns.length} recurring patterns are excluded from the total because no effort assumption applies to them.` })])];
}

function moneyTable(block) {
  const rows = [
    ["Total effort, hours", block.total_hours], ["Total effort, USD", block.total_usd],
    ["Automatable effort, hours (hypothesis)", block.automatable_hours_hypothesis], ["Automatable effort, USD (hypothesis)", block.automatable_usd_hypothesis],
  ].map(([label, sc]) => [h("span", { class: "strong", text: label }), ...["low", "base", "high"].map((k) => {
    const value = label.includes("USD") ? usd(sc[k]) : num(sc[k]);
    return k === "base" ? h("span", { class: "strong", text: value }) : value;
  })]);
  return table([{ label: "Observed window", cls: "wide" }, { label: "Low", num: true }, { label: "Base", num: true }, { label: "High", num: true }], rows);
}

function evidenceTable(o) {
  return dataTable({
    name: "evidence", file: `evidence-${o.opportunity_id}`, rows: o.evidence, technical: true,
    columns: [
      col("Role", { value: (e) => humanize(e.role) }),
      col("Message", { cls: "wide", value: (e) => e.path,
        cell: (e) => h("div", {}, link(href.message(e.path, e.message_id), e.path, { class: "mono" }), h("div", { class: "small", text: (o.messages[e.path] || {}).date || "" })) }),
      col("Date", { csvOnly: true, text: (e) => (o.messages[e.path] || {}).date || "" }),
      col("Message-ID", { csvOnly: true, text: (e) => e.message_id }),
      col("Case", { value: (e) => e.case_id || "", cell: (e) => (e.case_id ? link(href.case(e.case_id), e.case_id, { class: "mono" }) : "—") }),
      col("Published quote", { cls: "wide", value: (e) => (e.quote ? e.quote.text : ""),
        text: (e) => (e.quote ? e.quote.text : `${noQuoteLabel(e.quote_status)} (Message-ID verified): ${e.quote_note.text}`),
        cell: (e) => (e.quote ? h("span", { text: e.quote.text })
          : h("div", { class: "no-quote" }, h("span", { class: "empty", text: `${noQuoteLabel(e.quote_status)} · Message-ID verified` }),
            h("div", { class: "small", text: e.quote_note.text }))) }),
    ],
  });
}

// What each count of an opportunity measures. The units differ (cases, incidents,
// messages, threads), so the counts are not expected to match; every value is the
// pipeline's, read from the opportunity, never recomputed or reconciled here.
const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1);
function countingUnits(o) {
  const f = o.frequency, isGroup = o.category === "exception_handling";
  let rows;
  if (isGroup) {
    const counted = new Set(f.units.map((u) => u.unit_id));
    const notCounted = o.cases.filter((c) => !counted.has(c.case_id)).map((c) => c.case_id);
    rows = [
      ["Reviewer cases", o.cases.length, "Cases a reviewer recorded in this group (the Cases table)."],
      ["Incidents", f.incidents, `${sentence(f.unit_definition)}.${notCounted.length
        ? ` Not counted: ${notCounted.join(", ")} (no resolved event citation).` : ""}`],
      ["Cited messages", f.messages, "Distinct messages these cases cite, in any role (the Evidence table)."],
      ["Threads", f.threads, "Distinct reconstructed threads of those messages; several messages can share one thread."],
    ];
  } else {
    rows = [
      ["Occurrences", f.incidents, `${sentence(f.unit_definition)}.`],
      ["Threads", f.threads, "Threads of the pattern, dated or not."],
      ["Cited messages", f.messages, "Distinct messages of the pattern that are cited (the Evidence table)."],
    ];
  }
  return card("What each count measures", "Different units, so the counts are not expected to match.",
    table([{ label: "Count" }, { label: "Value", num: true }, { label: "Definition", cls: "wide" }],
      rows.map(([label, value, definition]) => [h("span", { class: "strong", text: label }), String(value), definition]), { dense: true }),
    { variant: "technical" });
}

async function viewOpportunity(m) {
  const id = m[1];
  const o = await api(`/api/opportunity/${id}`);
  const [ov, md] = await Promise.all([api("/api/overview"), api("/api/method")]);
  const X = explain(ov, md);
  const f = o.frequency, isGroup = o.category === "exception_handling";
  const slotIndex = ov.case_groups.findIndex((r) => r.opportunity_id === id);
  const slot = slotIndex >= 0 ? `s${slotIndex + 1}` : "s1";
  const out = [pageHead({ crumbs: [link("#/opportunities", "Opportunities"), h("span", { text: `Rank ${o.rank}` })], title: o.name, lede: o.description,
    chips: [kindChip(o.category), chip(`Confidence: ${o.confidence.level}`)] })];

  const tiles = [kpi(isGroup ? "Incidents (curated sample)" : "Occurrences (threads)", String(f.incidents), f.unit_definition, { info: isGroup ? null : X.occurrences }),
    kpi("Active months", String(f.active_months), `Window ${monthLabel(f.observation_window.first_month)} – ${monthLabel(f.observation_window.last_month)}`),
    kpi("Frequency rule", f.monthly_rate_status === "sufficient" ? "Met" : "Not met",
      f.monthly_rate_null_reason || (isGroup ? "" : `Observed ${num(f.monthly_rate)} occurrences per month (a count, not an estimate)`), { muted: true, info: X.rule })];
  if (isGroup && o.effort.window) {
    const a = o.effort.window.automatable_usd_hypothesis;
    tiles.unshift(kpi("Automatable effort · window", usd(a.base), `Range ${usd(a.low)} – ${usd(a.high)}`,
      { chip: hypothesisChip(), info: X.automatable, extra: rangeBar(a, a.high) }));
  }
  out.push(h("div", { class: "kpis" }, tiles));
  out.push(countingUnits(o));

  if (isGroup && o.effort.window) {
    const acts = o.effort.activities.map((a) => [h("span", { class: "strong", text: humanize(a.activity) }), String(a.minutes.low), String(a.minutes.base), String(a.minutes.high),
      String(a.automation_hypothesis_incidents), a.from_tags.join(", ") || "—"]);
    out.push(card("How the window value is built", `Monthly value: ${o.effort.monthly_null_reason || "computed"}. Proven savings: none (${humanize(o.savings.proven.status)}).`,
      [moneyTable(o.effort.window),
        h("h3", { text: "Minutes per incident (assumptions) and incidents with an automation hypothesis" }),
        table([{ label: "Activity" }, { label: "Low", num: true }, { label: "Base", num: true }, { label: "High", num: true },
          { label: "Incidents tagged", num: true }, { label: "Reviewer tags", cls: "wide" }], acts),
        h("p", { class: "note-line", text: `Total effort = ${f.incidents} incidents × all four activities. Automatable effort counts an activity for an incident only when that case's reviewer tags point to it — a hypothesis and an upper bound.` })],
      { action: hypothesisChip() }));
  } else if (!isGroup) {
    out.push(card("Value", null, h("p", { class: "empty", text: "Not quantified: no effort assumption applies to recurring patterns, so no hours or dollars are computed." }), { variant: "secondary" }));
  }

  const checks = f.rule_results.map((r) => [humanize(r.rule), String(r.threshold), String(r.observed), r.passed ? statusTag("pass", "Pass") : statusTag("warn", "Fail")]);
  const months = monthRange(f.observation_window.first_month, f.observation_window.last_month);
  out.push(card("Frequency", `${f.unit_caveat}. A count per month is not a monthly estimate.`,
    [stackedMonths(months, [{ opportunity_id: o.opportunity_id, name: o.name, counts: f.incidents_by_month, slot }],
      { unit: f.unit, label: `${f.unit}s per month for ${o.name}` }),
    monthsTable(months, [{ opportunity_id: o.opportunity_id, name: o.name, counts: f.incidents_by_month }], f.unit, `${f.unit}s-per-month-${o.opportunity_id}`),
    h("h3", { text: "Frequency rule (heuristic, configurable)" }),
    table([{ label: "Rule" }, { label: "Threshold", num: true }, { label: "Observed", num: true }, { label: "Result" }], checks)]));

  out.push(card(isGroup ? "Incidents counted" : "Occurrences counted", "Each row is one counted unit and the messages it rests on.",
    dataTable({ name: isGroup ? "incidents" : "occurrences", file: `${f.unit}s-${o.opportunity_id}`, rows: f.units, dense: true,
      columns: [
        col("Month", { value: (u) => u.month, text: (u) => monthLabel(u.month) }),
        col(isGroup ? "Case" : "Thread", { value: (u) => u.unit_id,
          cell: (u) => (isGroup ? link(href.case(u.unit_id), u.unit_id, { class: "mono" }) : h("span", { class: "mono", text: u.unit_id })) }),
        col("Messages", { cls: "wide", text: (u) => u.messages.map((x) => x.path).join(" "),
          cell: (u) => h("div", {}, u.messages.map((x, i) => [i ? ", " : "", messageLink(x)])) }),
        col("Message-IDs", { csvOnly: true, text: (u) => u.messages.map((x) => x.message_id).join(" ") }),
      ] })));

  if (isGroup) {
    out.push(card("Cases", "Support status says only whether the case's checkable claims were found in its cited messages.",
      dataTable({ name: "cases", file: `cases-${o.opportunity_id}`, rows: o.cases, dense: true,
        columns: [
          col("Case", { value: (c) => c.case_id, cell: (c) => link(href.case(c.case_id), c.case_id, { class: "mono" }) }),
          col("Exception type", { value: (c) => humanize(c.exception_type) }),
          col("Support", { value: (c) => humanize(c.support_status) }),
        ] })));
  }

  const arts = await api("/api/artifacts");
  const myDocs = artifactsByOpportunity(arts).get(id) || [];
  if (myDocs.length) {
    out.push(card("Drafted artifacts", "Generated without a model from this opportunity's evidence package and validated before they are shown. Drafts, not existing procedures.",
      h("div", { class: "doc-links" }, myDocs.map((d) => (d.status === "available" ? link(docHref(d), `${docLabel(d)} →`, { class: "btn btn-ghost" })
        : h("span", { class: "small", text: `${docLabel(d)}: ${humanize(d.status)}` })))), { action: chip("Draft", "hyp") }));
  }
  out.push(layer("Evidence & traceability"));
  out.push(card("Evidence", "Every cited message, its Message-ID checked against the raw file. Published quotes are verbatim, except that meter, contract and deal numbers read [METER_ID], [CONTRACT_ID] or [BUSINESS_ID]; a citation without a quote is still verified by path and Message-ID.", evidenceTable(o), { variant: "technical" }));

  const shared = o.shared_evidence.map((x) => [messageLink(x), h("div", {}, x.also_in.map((oid, i) => [i ? ", " : "", link(href.opportunity(oid), o.names[oid] || oid)]))]);
  const overlap = o.overlap.map((x) => [link(href.opportunity(x.opportunity_id), o.names[x.opportunity_id] || x.opportunity_id), String(x.shared_threads), o.names[x.counted_in] || x.counted_in]);
  out.push(h("div", { class: "grid-2" },
    card("Participants", "By role and domain only. One appearance is one address in one role (sender, or recipient in To or Cc) of one cited message, so appearances are not messages.", table([{ label: "Role" }, { label: "Mailbox owner" }, { label: "Domain" }, { label: "Appearances", num: true }],
      o.participants.map((p) => [p.role, p.mailbox_owner ? "yes" : "no", p.domain, String(p.appearances)]), { dense: true, technical: true }), { variant: "technical" }),
    card("Shared evidence and overlap", "Shared evidence: messages also cited elsewhere. Overlap: threads a recurring pattern shares with a group's incident threads, counted once, in the group.",
      [shared.length ? table([{ label: "Message", cls: "wide" }, { label: "Also cited by", cls: "wide" }], shared, { dense: true, technical: true }) : h("p", { class: "empty", text: "No shared messages." }),
        overlap.length ? table([{ label: "Overlaps with", cls: "wide" }, { label: "Shared threads", num: true }, { label: "Counted in" }], overlap, { dense: true, technical: true }) : h("p", { class: "empty", text: "No overlap." })],
      { variant: "technical" })));
  out.push(h("div", { class: "grid-2" },
    card("Why this rank", null, list(o.rank_reasons), { variant: "technical" }),
    card("Assumptions, limitations, not verified", null,
      [h("h3", { text: "Assumptions" }), list(o.assumptions),
        h("h3", { text: "Limitations" }), list(o.limitations),
        h("h3", { text: "Not verified" }), list(o.unverified)], { variant: "technical" })));
  return out;
}

async function viewMonth(m) {
  const [, id, month] = m;
  const d = await api(`/api/opportunity/${id}/month/${month}`);
  const isGroup = d.category === "exception_handling";
  return [pageHead({ crumbs: [link("#/", "Overview"), link(href.opportunity(id), d.name), h("span", { text: monthLabel(month) })],
    title: `${d.name} · ${monthLabel(month)}`, lede: `${d.count} ${plural(d.count, d.unit)} counted in this month. ${d.note}`,
    chips: [kindChip(d.category)] }),
  card(isGroup ? "Incidents" : "Occurrences", null,
    dataTable({ name: isGroup ? "incidents" : "occurrences", file: `${d.unit}s-${id}-${month}`, rows: d.units,
      columns: [
        col(isGroup ? "Case" : "Thread", { value: (u) => u.unit_id,
          cell: (u) => (isGroup ? link(href.case(u.unit_id), u.unit_id, { class: "mono" }) : h("span", { class: "mono", text: u.unit_id })) }),
        col("Messages", { cls: "wide", text: (u) => u.messages.map((x) => x.path).join(" "), cell: (u) => h("div", {}, u.messages.map((x, i) => [i ? ", " : "", messageLink(x)])) }),
        col("Message-IDs", { csvOnly: true, text: (u) => u.messages.map((x) => x.message_id).join(" ") }),
        col("Date", { value: (u) => u.messages.map((x) => (d.messages[x.path] || {}).date || "").join(", ") }),
      ] }))];
}

async function viewCase(m) {
  const id = m[1];
  const c = await api(`/api/case/${id}`);
  const supportKind = c.support_status === "supported" ? "pass" : c.support_status === "partially_supported" ? "warn" : "neutral";
  return [pageHead({ crumbs: [link("#/", "Overview"), c.opportunity_id ? link(href.opportunity(c.opportunity_id), humanize(c.group)) : h("span", { text: humanize(c.group) }), h("span", { text: "Case" })],
    title: c.case_id, mono: true, chips: [chip(humanize(c.exception_type)), statusTag(supportKind, `Support: ${humanize(c.support_status)}`)] }),
  h("div", { class: "grid-2" },
    card("Reviewer record", "Written by a reviewer; not verified by the pipeline.",
      h("dl", { class: "facts" },
        h("dt", { text: "Documented issue" }), h("dd", { text: c.documented_issue ?? "Withheld by the privacy check" }),
        h("dt", { text: "Requested action" }), h("dd", { text: c.requested_action ?? "Withheld by the privacy check" }),
        h("dt", { text: "Outcome" }), h("dd", { text: `${humanize(c.outcome.outcome)} (verified by the pipeline: ${c.outcome.machine_verified ? "yes" : "no"})` }))),
    card("Support", c.support_scope, c.support_reasons.length ? list(c.support_reasons.map(humanize)) : h("p", { class: "empty", text: "All checkable claims were found." }))),
  card("Claim checks", "Each claim from the reviewer record, looked up in the cited messages.",
    dataTable({ name: "claim checks", file: `claim-checks-${c.case_id}`, rows: c.claim_checks, dense: true, search: false,
      columns: [
        col("Claim", { value: (k) => humanize(k.claim_type) }),
        col("Claimed", { value: (k) => k.claimed, cell: (k) => h("span", { class: "strong", text: k.claimed }) }),
        col("Result", { value: (k) => humanize(k.result) }),
        col("Confidence", { value: (k) => k.confidence || "", text: (k) => k.confidence || "—" }),
        col("Found in", { cls: "wide", text: (k) => k.evidence.map((e) => `${e.path} (${e.field})`).join(" "),
          cell: (k) => (k.evidence.length ? h("div", {}, k.evidence.map((e, i) => [i ? ", " : "", link(href.message(e.path, e.message_id), `${e.path} (${e.field}${e.in_quoted_text ? ", quoted" : ""})`, { class: "mono" })])) : "—") }),
      ] })),
  c.volumes.length ? card("Volumes", "Reviewer volume against volumes extracted from the messages.",
    table([{ label: "Reviewer value" }, { label: "Comparison" }, { label: "Extracted" }], c.volumes.map((v) => [h("span", { class: "strong", text: v.manual_value }), humanize(v.comparison),
      v.extracted.length ? h("div", {}, v.extracted.map((x, i) => [i ? ", " : "", link(href.message(x.path, x.message_id), `${num(x.total_volume_mmbtu)} MMBtu`)])) : "—"]), { dense: true })) : null,
  layer("Evidence & traceability"),
  card("Cited messages", null, dataTable({ name: "cited messages", file: `cited-messages-${c.case_id}`, rows: c.citations, dense: true, technical: true,
    columns: [
      col("Role", { value: (x) => humanize(x.role) }),
      col("Message", { cls: "wide", value: (x) => x.path, cell: (x) => messageLink(x) }),
      col("Message-ID", { csvOnly: true, text: (x) => x.message_id }),
      col("Date", { value: (x) => (c.messages[x.path] || {}).date || "" }),
      col("Published quote", { cls: "wide", value: (x) => (x.quote || ""),
        text: (x) => (x.quote || (x.quote_note ? `${noQuoteLabel(x.quote_status)}: ${x.quote_note.text}` : "")),
        cell: (x) => (x.quote ? h("span", { text: x.quote })
          : x.quote_note ? h("div", { class: "no-quote" }, h("span", { class: "empty", text: `${noQuoteLabel(x.quote_status)} · Message-ID verified` }),
            h("div", { class: "small", text: x.quote_note.text })) : "—") }),
    ] }), { variant: "technical" }),
  h("p", { class: "note-line" }, "A claim found by the checks above is a match in the message, not a published quote. Quotes come from the extraction spans linked to the case. ",
    link("#/method?section=m-evidence", "What each check proves"), ".")];
}

async function viewMessage(m) {
  const path = decodeURIComponent(m[1]), mid = decodeURIComponent(m[2]);
  const msg = await api(`/api/message?path=${encodeURIComponent(path)}&message_id=${encodeURIComponent(mid)}`);
  const quoteBlock = (q) => {
    const ctx = q.context;
    const body = h("blockquote", { class: "quote" },
      ctx.status === "shown" ? h("span", { class: "ctx", text: `…${ctx.before}` }) : null,
      h("mark", { text: q.text }),
      ctx.status === "shown" ? h("span", { class: "ctx", text: `${ctx.after}…` }) : null);
    const note = ctx.status === "withheld_privacy" ? "Context withheld by the privacy check; the quote itself passed it."
      : ctx.status === "none" ? "The quote is the whole field; there is no surrounding context." : "Short context, up to 160 characters on each side.";
    return h("div", {}, body,
      h("div", { class: "quote-meta" }, h("span", { text: `Field: ${q.field}${q.in_quoted_text ? " (quoted text)" : ""}` }),
        q.text_status === "masked_commercial" ? h("span", { text: "Commercial identifiers masked; the original text at these offsets was checked." }) : null,
        h("span", {}, "Raw file: ", q.raw_check ? statusTag("pass", humanize(q.raw_check)) : statusTag("fail", "not found")),
        h("span", {}, "Inventory: ", q.inventory_check === "match" ? statusTag("pass", "match") : statusTag("fail", "mismatch")),
        h("span", { text: note })));
  };
  const refs = msg.references;
  const quoted = refs.filter((r) => r.quote_index !== null).length;
  const fileCheck = () => (msg.raw_file_check === "found" ? statusTag("pass", "File found in the corpus") : statusTag("fail", "File not found in the corpus"));
  const idCheck = () => (msg.raw_message_id_check === "match" ? statusTag("pass", "Message-ID matches the raw file") : statusTag("fail", "Message-ID does not match"));
  const quoteCheck = () => (quoted === refs.length ? statusTag("pass", `Published quote for ${quoted} of ${refs.length} ${plural(refs.length, "citation")}`)
    : statusTag("neutral", `Published quote for ${quoted} of ${refs.length} ${plural(refs.length, "citation")}`));

  const citation = (r, i) => h("article", { class: "citation", "aria-labelledby": `cit-${i}` },
    h("div", { class: "citation-head" },
      h("div", { class: "chips" }, kindChip(r.category), chip(humanize(r.role))),
      h("h3", { class: "citation-title", id: `cit-${i}` }, link(href.opportunity(r.opportunity_id), r.name),
        r.case_id ? h("span", { class: "citation-sub" }, " · case ", link(href.case(r.case_id), r.case_id, { class: "mono" }))
          : h("span", { class: "citation-sub" }, " · pattern occurrence ", h("span", { class: "mono", text: r.candidate_id })))),
    h("p", { class: "small", text: ROLE_MEANING[r.role] || "" }),
    r.quote_index !== null
      ? h("div", {}, h("p", { class: "citation-label", text: "Published quote for this citation" }), quoteBlock(msg.quotes[r.quote_index]))
      : h("div", { class: "no-quote-box" },
        h("p", { class: "citation-label" }, statusTag("neutral", noQuoteLabel(r.quote_status)), " ", statusTag("pass", "Message-ID verified")),
        h("p", { class: "small", text: r.quote_note ? r.quote_note.text : "" })));

  return [pageHead({ crumbs: [link("#/", "Overview"), h("span", { text: "Message" })], title: msg.path, mono: true, lede: msg.note,
    chips: [fileCheck(), idCheck(), quoteCheck()] }),
  card(`Citations of this message (${refs.length})`,
    "Each opportunity or case that cites this message, its role there, and the quote that belongs to that citation. A citation without a quote is still verified: the file exists and its Message-ID matches.",
    refs.length ? h("div", { class: "citations" }, refs.map(citation))
      : emptyState("No opportunity citation", "Only a reviewer case cites this message; its Message-ID is verified against the raw file.")),
  card("Header", "Minimal header only.", h("dl", { class: "facts" },
    h("dt", { text: "Path" }), h("dd", { class: "mono", text: msg.path }),
    h("dt", { text: "Message-ID" }), h("dd", { class: "mono", text: msg.message_id }),
    h("dt", { text: "Mailbox" }), h("dd", { text: msg.mailbox }),
    h("dt", { text: "Date" }), h("dd", { text: msg.date || "—" }),
    h("dt", { text: "File" }), h("dd", {}, fileCheck()),
    h("dt", { text: "Message-ID check" }), h("dd", {}, idCheck()),
    h("dt", { text: "Cited by cases" }), h("dd", {}, msg.case_citations.length
      ? msg.case_citations.map((c, i) => [i ? ", " : "", link(href.case(c.case_id), c.case_id, { class: "mono" }), ` (${humanize(c.role)})`]) : "—")),
  { variant: "technical" })];
}

async function viewMethod(m, params) {
  const [d, ov] = await Promise.all([api("/api/method"), api("/api/overview")]);
  const fr = d.frequency_rule, audit = d.privacy_audit, v = ov.validation.opportunities, t = ov.totals, w = t.window, c = ov.cases;
  const eq = ov.validation.evidence_quotes;
  const candidate = params.get("candidate") || "";
  const section = params.get("section") || "";
  const sections = [["m-calc", "Calculation"], ["m-status", "Verified or hypothesis"], ["m-evidence", "Evidence checks"], ["m-auto", "Automatable effort"], ["m-monthly", "Monthly estimate"],
    ["m-confidence", "Confidence"], ["m-assumptions", "Assumptions"], ["m-limits", "Limitations"], ["m-privacy", "Privacy"], ["m-excluded", "Excluded candidates"]];
  const jump = (id) => { const el = document.getElementById(id); if (el) { el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); } };
  const toc = h("nav", { class: "toc", "aria-label": "On this page" }, sections.map(([id, label]) => h("button", { type: "button", class: "toc-btn", on: { click: () => jump(id) } }, label)));

  const step = (n, title, body) => h("li", { class: "step" }, h("span", { class: "step-n", "aria-hidden": "true", text: String(n) }),
    h("div", {}, h("p", { class: "step-title", text: title }), h("p", { class: "step-body" }, body)));
  const calc = card("How the window figures are calculated", "Applied to each case group over its observed window, then added up. Nothing here is a monthly value.",
    [h("ol", { class: "steps" },
      step(1, "Count documented incidents", `${d.incident_definition}. ${d.incident_caveat}.`),
      step(2, "Apply minutes per incident", "Four handling activities, each with low, base and high minutes taken from the effort assumptions below. All are unvalidated."),
      step(3, "Convert to hours and dollars", `Hours = incidents × minutes per incident ÷ 60. Dollars = hours × $${d.hourly_rate_usd} per hour (blended rate).`),
      step(4, "Mark the potentially automatable part", "An activity counts for an incident only when that case's reviewer tags point to it."),
      step(5, "Add up the window", `The window total adds the four case groups. ${d.rounding}.`)),
    h("p", { class: "note-line" }, `Result for the observed window: ${usd(w.automatable_usd_hypothesis.base)} potentially automatable (range ${usd(w.automatable_usd_hypothesis.low)} – ${usd(w.automatable_usd_hypothesis.high)}) out of ${usd(w.total_usd.base)} estimated handling effort — both hypotheses. `,
      link("#/totals", "See the window total by case group"), ".")], { id: "m-calc" });

  const column = (tag, items) => h("div", { class: "status-col" }, h("div", { class: "status-col-head" }, tag), list(items));
  const status = card("What is verified, what is a hypothesis, what is not proven", "The pipeline verifies where its figures come from; it does not verify the effort, the cost or any saving.",
    h("div", { class: "grid-3" },
      column(statusTag("pass", "Verified by the pipeline"), [
        `${eq.message_ids_verified} of ${eq.citations} cited Message-IDs match the raw corpus files (${eq.unique_messages} distinct messages, every file found).`,
        `${v.raw_quote_literal} published quotes found verbatim in the raw files; ${v.quotes_failed_raw_check} failed. ${eq.withheld_privacy} quotes are withheld for privacy and ${eq.no_publishable_quote} citations have no publishable quote; their Message-IDs are verified all the same.`,
        `${num(ov.validation.case_citations_validated)} case citations and ${num(ov.validation.case_spans_validated)} spans validated.`,
        `${num(ov.validation.extraction_spans_validated)} extraction spans validated.`]),
      column(statusTag("warn", "Hypothesis"), [
        "Minutes per handling activity (low, base, high): unvalidated estimates.",
        `The blended rate of $${d.hourly_rate_usd} per hour.`,
        "The mapping from reviewer tags to automatable activities.",
        "Each reviewer case counted as one incident: a curated sample, not a full count."]),
      column(statusTag("neutral", "Not proven or not reported"), [
        "Savings: none reported. Nothing has been validated in operation, and no ROI is reported.",
        `Monthly values: not calculated; ${t.groups_meeting_frequency_rule} of ${t.groups} case groups meet the frequency rule.`,
        `Case outcomes: ${c.outcomes_machine_verified} of ${c.outcomes_claiming_completion} completion claims verified by the pipeline.`,
        ...d.gaps.filter((g) => g.includes("not measured"))])),
    { id: "m-status" });

  const reasons = d.quote_reasons;
  const evidenceChecks = card("Three checks on every citation", "A citation can pass the first two without a quote. A missing quote is not a failed check and does not make the citation invalid.",
    [table([{ label: "Check" }, { label: "What it proves", cls: "wide" }, { label: "Result", num: true }], [
      [h("span", { class: "strong", text: "1. File" }), "The cited path is a file in the corpus.", `${eq.citations} of ${eq.citations}`],
      [h("span", { class: "strong", text: "2. Message-ID" }), "The Message-ID header of that raw file, and of the inventory, is the one cited. The overview's headline count: Message-IDs, not quotes.", `${eq.message_ids_verified} of ${eq.citations}`],
      [h("span", { class: "strong", text: "3. Quote" }), "A published quote sits at its offsets in the inventory and appears verbatim in the raw file. Where meter, contract or deal numbers are masked, the check runs on the original text at the same offsets, which is never shown. Checked for every quote that is published.", `${v.raw_quote_literal} of ${eq.quotes_published}`],
    ], { dense: true }),
    h("p", { class: "note-line evidence-sum", text: `Opportunity citations: ${quoteBreakdown(eq)}.` }),
    table([{ label: "Why a citation has no quote", cls: "wide" }, { label: "Citations", num: true }], [
      [reasons.withheld_privacy, String(eq.withheld_privacy)],
      ...Object.entries(eq.no_publishable_quote_reasons).map(([code, n]) => [reasons[code], String(n)])], { dense: true }),
    h("p", { class: "small", text: "The pipeline records only \u201cwithheld by privacy\u201d or \u201cnone available\u201d. The dashboard reads which of the reasons above applies from the published extraction spans and the pipeline's own quote rules; it does not change which citations have a quote." }),
    h("p", { class: "small", text: "A claim check is not a quote. A case page can show a claim, such as a meter number, found in a message that has no published quote: claim checks search the reviewer's values in the message, while quotes come only from the extraction spans linked to the case and must contain a word." })],
    { id: "m-evidence" });

  const auto = card("What “potentially automatable effort” means", null,
    [h("p", { class: "prose", text: "The part of the estimated handling effort whose activities the reviewer tags point to automation. It is an upper bound: no automation or realization rate is applied, and it is not a saving." }),
      h("p", { class: "small", text: d.automation_hypothesis })], { id: "m-auto" });

  const allRows = [...ov.case_groups, ...ov.recurring_patterns];
  const monthly = card("Why there is no monthly estimate", "A monthly value is computed only when all three conditions hold for an opportunity.",
    [list([`At least ${fr.min_incidents} incidents — ${d.frequency_rule_rationale.min_incidents}`,
      `At least ${fr.min_active_months} active months — ${d.frequency_rule_rationale.min_active_months}`,
      `No month above ${fr.max_single_month_share * 100}% of incidents — ${d.frequency_rule_rationale.max_single_month_share}`]),
    h("h3", { text: "Result per opportunity" }),
    dataTable({ name: "rule results", file: "frequency-rule", rows: allRows, dense: true,
      columns: [
        col("Opportunity", { cls: "name-cell", value: (r) => r.name, cell: (r) => link(href.opportunity(r.opportunity_id), r.name) }),
        col("Kind", { value: (r) => (r.category === "exception_handling" ? "Case group" : "Recurring pattern") }),
        col("Units", { num: true, value: (r) => r.count }),
        col("Active months", { num: true, value: (r) => r.active_months }),
        col("Rule", { value: (r) => (r.frequency_rule === "sufficient" ? "met" : "not met"), cell: (r) => ruleTag(r.frequency_rule) }),
        col("Reason", { cls: "wide", value: (r) => r.frequency_rule_reason || "", text: (r) => r.frequency_rule_reason || "Rule met" }),
      ] }),
    h("p", { class: "note-line", text: "Recurring patterns that meet the rule get an observed count of threads per month, never hours or dollars: no effort assumption applies to them." })],
    { id: "m-monthly" });

  const confidence = card("Confidence levels", "Each opportunity carries a level and the reasons the pipeline recorded for it.",
    dataTable({ name: "confidence levels", rows: d.confidence_levels, search: false, tall: false,
      columns: [
        col("Level", { value: (r) => LEVEL_ORDER.indexOf(r.level), text: (r) => r.level, cell: (r) => h("span", { class: "strong", text: r.level }) }),
        col("Meaning", { cls: "wide", text: (r) => r.meaning }),
        col("Opportunities", { num: true, value: (r) => r.opportunities }),
        col("Reasons recorded", { cls: "wide", text: (r) => r.reasons.join("; "), cell: (r) => (r.reasons.length ? list(r.reasons) : "—") }),
      ] }), { id: "m-confidence" });

  const assumptions = h("div", { class: "grid-2", id: "m-assumptions", tabindex: "-1" },
    card("Effort assumptions", "Minutes per incident and activity. All are unvalidated hypotheses.",
      [dataTable({ name: "effort assumptions", file: "effort-assumptions", rows: d.effort_assumptions, search: false, tall: false, dense: true,
        columns: [
          col("Activity", { value: (r) => humanize(r.activity), cell: (r) => h("span", { class: "strong", text: humanize(r.activity) }) }),
          col("Low", { num: true, value: (r) => r.low }), col("Base", { num: true, value: (r) => r.base }), col("High", { num: true, value: (r) => r.high }),
          col("What it covers", { cls: "wide", text: (r) => r.justification }),
        ] }),
      h("p", { class: "note-line", text: `Rate: $${d.hourly_rate_usd} per hour, blended. ${d.rounding}.` })]),
    card("Definitions", null,
      [h("h3", { text: "Incident" }), h("p", { class: "small" }, `${d.incident_definition}; ${d.incident_caveat}.`),
        h("h3", { text: "Automation hypothesis" }), h("p", { class: "small" }, d.automation_hypothesis)]));

  const excluded = h("details", { class: "card technical table-view", id: "m-excluded", tabindex: "-1", open: candidate ? true : null },
    h("summary", { text: `Excluded recurrence candidates (${d.excluded_candidates.length}), by id and reason` }),
    dataTable({ name: "excluded candidates", file: "excluded-candidates", rows: d.excluded_candidates, dense: true, technical: true, query: candidate,
      columns: [col("Candidate", { value: (x) => x.candidate_id, cell: (x) => h("span", { class: "mono", text: x.candidate_id }) }),
        col("Reason", { cls: "wide", value: (x) => x.reason })] }));

  return {
    nodes: [pageHead({ crumbs: [h("span", { text: "Methodology" })], title: "Method & limits", lede: d.scope_statement, chips: [hypothesisChip()] }),
      toc, calc, status, evidenceChecks, h("div", { class: "grid-2" }, auto, confidence), monthly, assumptions,
      h("div", { class: "grid-2", id: "m-limits", tabindex: "-1" },
        card("Limitations", null, list(d.limitations)),
        card("Gaps against the assignment", null, list(d.gaps))),
      card("Privacy", "Partial protection, not anonymization.",
        [h("p", { class: "small" }, d.privacy_statement),
          audit.available ? h("p", { class: "small" }, `Published-file audit (${audit.report}): ${audit.strings_checked} strings checked, ${audit.flagged} flagged — ${audit.result}. `,
            audit.current ? statusTag("pass", "audit matches the current file") : statusTag("fail", "audit is out of date")) : h("p", { class: "empty", text: "No privacy audit report found." }),
          h("p", { class: "small", text: "The message view shows only cited messages: a minimal header, the validated quote and up to 160 characters of context on each side, withheld whole if it trips a privacy rule or holds a known first name or surname. Search and exports carry names and identifiers only, from the same checked responses." })],
        { variant: "technical", id: "m-privacy" }),
      excluded],
    after: () => { if (candidate) jump("m-excluded"); else if (sections.some(([id]) => id === section)) jump(section); },
  };
}

// Printable executive summary: the browser's print dialog saves it as PDF. No dependency.
async function viewReport(m, params) {
  const [ov, md] = await Promise.all([api("/api/overview"), api("/api/method")]);
  const ctx = filterContext(ov);
  const f = readFilters(params, ctx);
  const groups = f.kind === "recurring_process" ? [] : ov.case_groups.filter((r) => rowMatches(r, f));
  const patterns = f.kind === "exception_handling" ? [] : ov.recurring_patterns.filter((r) => rowMatches(r, f));
  const w = ov.totals.window, v = ov.validation.opportunities, dv = ov.data_version;
  const names = Object.fromEntries(ctx.rows.map((r) => [r.opportunity_id, r.name]));
  const applied = [f.op ? `Opportunity: ${names[f.op]}` : null, f.kind ? `Occurrence type: ${KIND_LABEL[f.kind]}` : null,
    f.conf ? `Confidence: ${f.conf}` : null, hasPeriod(f) ? `Period: ${periodLabel(f)}` : null].filter(Boolean);
  const per = hasPeriod(f) ? [{ label: "In selected period", num: true }] : [];
  return [
    h("div", { class: "report-actions no-print" },
      button("Print or save as PDF", () => window.print(), "btn-primary"),
      link(hashOf("#/", filterQuery(f)), "← Back to the overview", { class: "btn btn-ghost" }),
      h("span", { class: "small", text: "Opens the browser's print dialog; choose “Save as PDF”. Generated locally; nothing is uploaded." })),
    h("article", { class: "report" },
      pageHead({ crumbs: [h("span", { text: "Observation Agent · Executive summary" })], title: "Where operational time goes", lede: ov.scope_statement }),
      h("dl", { class: "facts report-meta" },
        h("dt", { text: "Filters" }), h("dd", { text: applied.length ? applied.join(" · ") : "None: all opportunities" }),
        h("dt", { text: "Data version" }), h("dd", { class: "mono", text: `code ${dv.code_version} · opportunities.json ${dv.opportunities_sha256.slice(0, 12)} · inventory ${String(dv.inventory_sha256).slice(0, 12)}` })),
      h("div", { class: "kpis" },
        kpi("Potentially automatable effort · window", usd(w.automatable_usd_hypothesis.base), `Range ${usd(w.automatable_usd_hypothesis.low)} – ${usd(w.automatable_usd_hypothesis.high)} · all four case groups`, { chip: hypothesisChip() }),
        kpi("Estimated handling effort · window", usd(w.total_usd.base), `${num(w.total_hours.base)} h base · all four case groups`, { chip: hypothesisChip() }),
        kpi("Monthly estimate", "Not calculated", `${ov.totals.groups_meeting_frequency_rule} of ${ov.totals.groups} case groups meet the frequency rule`, { muted: true }),
        kpi("Proven savings", "None reported", "Nothing validated in operation; no ROI is reported", { muted: true })),
      h("p", { class: "note-line", text: `Evidence: ${ov.validation.evidence_quotes.message_ids_verified} of ${ov.validation.evidence_quotes.citations} cited Message-IDs match the raw files. ${quoteBreakdown(ov.validation.evidence_quotes)}. Headline figures are not recalculated for filters.` }),
      card("Case groups · quantified over the window (hypotheses)", null, groups.length
        ? table([{ label: "Rank", num: true }, { label: "Case group", cls: "wide" }, { label: "Incidents", num: true }, ...per, { label: "Active months", num: true },
          { label: "Frequency rule" }, { label: "Automatable, base", num: true }, { label: "Range (low – high)", num: true }, { label: "Total effort, base", num: true }, { label: "Confidence" }],
        groups.map((r) => [String(r.rank), r.name, String(r.count), ...(hasPeriod(f) ? [String(periodCount(r, f))] : []), String(r.active_months), r.frequency_rule === "sufficient" ? "met" : "not met",
          usd(r.window.automatable_usd_hypothesis.base), `${usd(r.window.automatable_usd_hypothesis.low)} – ${usd(r.window.automatable_usd_hypothesis.high)}`, usd(r.window.total_usd.base), r.confidence]), { dense: true })
        : emptyState("No case group in this selection", f.kind === "recurring_process"
          ? "Why: hidden by the occurrence-type filter." : whyNoRows(ov.case_groups, f, "case group", "incident"))),
      card("Recurring patterns · not quantified", "No hours or dollars: no effort assumption applies to a pattern.", patterns.length
        ? table([{ label: "Rank", num: true }, { label: "Recurring pattern", cls: "wide" }, { label: "Occurrences (threads)", num: true }, ...per, { label: "Active months", num: true },
          { label: "Frequency rule" }, { label: "Observed occurrences / month", num: true }, { label: "Confidence" }],
        patterns.map((r) => [String(r.rank), r.name, String(r.count), ...(hasPeriod(f) ? [String(periodCount(r, f))] : []), String(r.active_months), r.frequency_rule === "sufficient" ? "met" : "not met",
          r.observed_occurrences_per_month === null ? "—" : num(r.observed_occurrences_per_month), r.confidence]), { dense: true })
        : emptyState("No recurring pattern in this selection", f.kind === "exception_handling"
          ? "Why: hidden by the occurrence-type filter." : whyNoRows(ov.recurring_patterns, f, "recurring pattern", "occurrence"))),
      card("Limitations", null, list(md.limitations)))];
}

// ---------- context panel (an opportunity, without leaving the page) ----------

const panel = { el: null, body: null, backdrop: null, id: null, opener: null };

function ensurePanel() {
  if (panel.el) return;
  panel.backdrop = h("div", { class: "drawer-backdrop", hidden: true, on: { click: closePanel } });
  panel.body = h("div", { class: "drawer-body" });
  panel.el = h("aside", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-labelledby": "drawer-title", hidden: true, tabindex: "-1",
    on: { keydown: panelKeys } }, panel.body);
  document.body.append(panel.backdrop, panel.el);
}
function closePanel() { go(withParams({ panel: null })); }
function panelKeys(e) {
  if (e.key === "Escape") { e.preventDefault(); closePanel(); return; }
  if (e.key !== "Tab") return;
  const items = [...panel.el.querySelectorAll("a[href], button:not([disabled]), summary, [tabindex='0']")].filter((x) => x.offsetParent !== null);
  if (!items.length) return;
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

async function syncPanel(params) {
  const id = params.get("panel");
  if (!id || !OP_ID.test(id)) {
    if (panel.el && !panel.el.hidden) {
      panel.el.hidden = true; panel.backdrop.hidden = true;
      document.body.classList.toggle("drawer-open", false);
      if (panel.opener && document.body.contains(panel.opener)) panel.opener.focus({ preventScroll: true });
    }
    panel.id = null;
    return;
  }
  ensurePanel();
  if (panel.id === id && !panel.el.hidden) return;
  if (panel.el.hidden) panel.opener = document.activeElement;
  panel.id = id;
  panel.el.hidden = false; panel.backdrop.hidden = false;
  document.body.classList.toggle("drawer-open", true);
  panel.body.replaceChildren(h("div", { class: "sk sk-title" }), h("div", { class: "sk sk-line w60" }), h("div", { class: "sk sk-block" }));
  panel.el.focus({ preventScroll: true });
  try {
    const o = await api(`/api/opportunity/${id}`);
    if (panel.id !== id) return;
    panel.body.replaceChildren(...panelContent(o).flat(Infinity).filter(Boolean));
    const close = panel.el.querySelector(".drawer-close");
    if (close) close.focus({ preventScroll: true });
  } catch (e) {
    if (panel.id !== id) return;
    panel.body.replaceChildren(h("div", { class: "drawer-head" }, h("h2", { id: "drawer-title", text: "Not available" }),
      h("button", { type: "button", class: "icon-btn drawer-close", "aria-label": "Close details", on: { click: closePanel } }, "×")),
    h("p", { class: "state-text", text: "This opportunity could not be loaded." }));
  }
}

function panelContent(o) {
  const f = o.frequency, isGroup = o.category === "exception_handling";
  const counted = Object.keys(f.incidents_by_month).sort();
  const section = (title, ...body) => h("section", { class: "drawer-section" }, h("h3", { text: title }), body);
  const evidence = [];
  const seen = new Set();
  for (const e of [...o.evidence].sort((a, b) => (a.role === "event" ? 0 : 1) - (b.role === "event" ? 0 : 1))) {
    if (seen.has(e.path)) continue;
    seen.add(e.path);
    evidence.push(e);
  }
  const shownEvidence = evidence.slice(0, 8);
  const money = isGroup && o.effort.window
    ? section("Estimate over the observed window",
      h("div", { class: "mini-kpis" },
        h("div", { class: "mini-kpi" }, h("span", { class: "mini-label", text: "Automatable, base" }), h("span", { class: "mini-value", text: usd(o.effort.window.automatable_usd_hypothesis.base) }),
          h("span", { class: "mini-sub", text: `${usd(o.effort.window.automatable_usd_hypothesis.low)} – ${usd(o.effort.window.automatable_usd_hypothesis.high)}` })),
        h("div", { class: "mini-kpi" }, h("span", { class: "mini-label", text: "Total effort, base" }), h("span", { class: "mini-value", text: usd(o.effort.window.total_usd.base) }),
          h("span", { class: "mini-sub", text: `${num(o.effort.window.total_hours.base)} h` }))),
      h("p", { class: "small" }, hypothesisChip(), ` Monthly value: not calculated (${o.effort.monthly_null_reason || "frequency rule not met"}). Proven savings: none.`))
    : section("Estimate", h("p", { class: "small", text: "Not quantified: no effort assumption applies to recurring patterns, so no hours or dollars are computed." }));
  return [
    h("div", { class: "drawer-head" },
      h("div", { class: "drawer-head-text" }, h("div", { class: "chips" }, kindChip(o.category), chip(`Rank ${o.rank}`)), h("h2", { id: "drawer-title", text: o.name })),
      h("button", { type: "button", class: "icon-btn drawer-close", "aria-label": "Close details", on: { click: closePanel } }, "×")),
    h("p", { class: "drawer-desc", text: o.description }),
    h("dl", { class: "facts compact" },
      h("dt", { text: "Classification" }), h("dd", { text: `${isGroup ? "Case group" : "Recurring pattern"} · ${humanize(o.rank_tier)}` }),
      h("dt", { text: isGroup ? "Incidents" : "Occurrences" }), h("dd", { text: `${f.incidents} ${plural(f.incidents, f.unit)}${isGroup ? ` from ${o.cases.length} reviewer ${plural(o.cases.length, "case")}` : ""} over ${f.active_months} active ${plural(f.active_months, "month")}` }),
      h("dt", { text: "Observed window" }), h("dd", { text: `${monthLabel(f.observation_window.first_month)} – ${monthLabel(f.observation_window.last_month)} (${f.observation_window.months} months)` }),
      h("dt", { text: "Counted in" }), h("dd", { text: counted.length ? `${monthLabel(counted[0])} – ${monthLabel(counted[counted.length - 1])}` : "—" }),
      h("dt", { text: "Frequency rule" }), h("dd", {}, ruleTag(f.monthly_rate_status), f.monthly_rate_null_reason ? h("div", { class: "small", text: f.monthly_rate_null_reason }) : null),
      h("dt", { text: "Confidence" }), h("dd", {}, h("span", { class: "strong", text: o.confidence.level }), h("div", { class: "small", text: o.confidence.reasons.join("; ") }))),
    money,
    section("Limitations of the estimate", list(o.limitations),
      h("details", { class: "table-view" }, h("summary", { text: `Assumptions (${o.assumptions.length})` }), list(o.assumptions))),
    isGroup ? section(`Related cases (${o.cases.length})`, h("ul", { class: "ref-list" }, o.cases.map((c) => h("li", {},
      link(href.case(c.case_id), c.case_id, { class: "mono" }), h("span", { class: "small", text: `${humanize(c.exception_type)} · ${humanize(c.support_status)}` }))))) : null,
    section(`Supporting messages (${evidence.length})`,
      h("ul", { class: "ref-list" }, shownEvidence.map((e) => h("li", {},
        link(href.message(e.path, e.message_id), e.path, { class: "mono" }),
        h("span", { class: "small", text: `${humanize(e.role)} · ${(o.messages[e.path] || {}).date ? o.messages[e.path].date.slice(0, 10) : "no date"}${e.quote ? ` · “${e.quote.text}”` : ` · ${noQuoteLabel(e.quote_status).toLowerCase()} (Message-ID verified)`}` })))),
      evidence.length > shownEvidence.length ? h("p", { class: "small", text: `${evidence.length - shownEvidence.length} more in the full evidence table.` }) : null),
    section("Original evidence",
      h("p", { class: "small", text: "Each message opens with its minimal header, the validated quote and the raw-file checks. Back returns here with this panel open." }),
      h("div", { class: "chips" }, counted.map((mm) => link(href.month(o.opportunity_id, mm), `${monthLabel(mm)} · ${f.incidents_by_month[mm]}`, { class: "chip chip-link" })))),
    h("div", { class: "drawer-foot" }, link(href.opportunity(o.opportunity_id), "Open the full analysis →", { class: "btn btn-primary" })),
  ];
}

// ---------- global search ------------------------------------------------------

const gs = { input: document.getElementById("gsearch-input"), list: document.getElementById("gsearch-results"), index: null, results: [], active: -1 };

async function searchIndex() {
  if (gs.index) return gs.index;
  const d = await api("/api/search");
  const entry = (group, title, sub, target, mono, keys) => ({ group, title, sub, href: target, mono,
    hay: keys.filter(Boolean).map((k) => `${k} ${humanize(k)}`).join(" ").toLowerCase() });
  gs.index = [
    ...d.opportunities.map((o) => entry(o.category === "exception_handling" ? "Case groups" : "Recurring patterns", o.name,
      `Rank ${o.rank} · confidence ${o.confidence}`, href.opportunity(o.opportunity_id), false, [o.name, o.opportunity_id])),
    ...d.cases.map((c) => entry("Cases", c.case_id, [c.group_name, humanize(c.exception_type), humanize(c.support_status)].filter(Boolean).join(" · "),
      href.case(c.case_id), true, [c.case_id, c.group_name, c.exception_type])),
    ...d.messages.map((x) => entry("Messages", x.path, `${x.mailbox} · ${x.date ? x.date.slice(0, 10) : "no date"}`,
      href.message(x.path, x.message_id), true, [x.path, x.message_id])),
    ...d.excluded_candidates.map((x) => entry("Excluded candidates", x.candidate_id, x.reason, `#/method?candidate=${x.candidate_id}`, true, [x.candidate_id, x.reason])),
  ];
  return gs.index;
}

const SEARCH_GROUPS = ["Case groups", "Recurring patterns", "Cases", "Messages", "Excluded candidates"];
async function runSearch() {
  const q = gs.input.value.trim().toLowerCase();
  if (!q) { closeSearch(); return; }
  let index;
  try { index = await searchIndex(); } catch (e) {
    showResults([h("div", { class: "gs-empty", text: "Search is unavailable: the local server did not answer." })]); return;
  }
  if (gs.input.value.trim().toLowerCase() !== q) return;
  const terms = q.split(/\s+/);
  const score = (e) => (e.title.toLowerCase() === q ? 0 : e.title.toLowerCase().startsWith(q) ? 1 : e.title.toLowerCase().includes(q) ? 2 : 3);
  const hits = index.filter((e) => terms.every((t) => e.hay.includes(t)));
  gs.results = [];
  const nodes = [];
  for (const group of SEARCH_GROUPS) {
    const inGroup = hits.filter((e) => e.group === group).sort((a, b) => score(a) - score(b));
    if (!inGroup.length) continue;
    nodes.push(h("div", { class: "gs-group", role: "presentation", text: `${group} · ${inGroup.length}` }));
    inGroup.slice(0, 5).forEach((e) => {
      const i = gs.results.length;
      gs.results.push(e);
      nodes.push(h("div", { class: "gs-opt", role: "option", id: `gs-opt-${i}`, "aria-selected": "false",
        on: { mousedown: (ev) => ev.preventDefault(), click: () => pickResult(i) } },
      h("span", { class: `gs-title${e.mono ? " mono" : ""}`, text: e.title }), h("span", { class: "gs-sub", text: e.sub })));
    });
    if (inGroup.length > 5) nodes.push(h("div", { class: "gs-more", role: "presentation", text: `${inGroup.length - 5} more — refine the search` }));
  }
  if (!nodes.length) nodes.push(h("div", { class: "gs-empty", text: `Nothing found for “${gs.input.value.trim()}”. Search covers names and identifiers, not message text.` }));
  gs.active = gs.results.length ? 0 : -1;
  showResults(nodes);
  highlight();
}
function showResults(nodes) {
  gs.list.replaceChildren(...nodes);
  gs.list.hidden = false;
  gs.input.setAttribute("aria-expanded", "true");
}
function closeSearch() {
  gs.list.hidden = true;
  gs.input.setAttribute("aria-expanded", "false");
  gs.input.removeAttribute("aria-activedescendant");
  gs.active = -1;
}
function highlight() {
  gs.results.forEach((_, i) => {
    const el = document.getElementById(`gs-opt-${i}`);
    if (el) { el.setAttribute("aria-selected", i === gs.active ? "true" : "false"); if (i === gs.active) el.scrollIntoView({ block: "nearest" }); }
  });
  if (gs.active >= 0) gs.input.setAttribute("aria-activedescendant", `gs-opt-${gs.active}`); else gs.input.removeAttribute("aria-activedescendant");
}
function pickResult(i) {
  const e = gs.results[i];
  if (!e) return;
  gs.input.value = "";
  closeSearch();
  gs.input.blur();
  go(e.href);
}
gs.input.addEventListener("input", runSearch);
gs.input.addEventListener("focus", () => { if (gs.input.value.trim()) runSearch(); });
gs.input.addEventListener("blur", () => setTimeout(closeSearch, 120));
gs.input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" && gs.results.length) { e.preventDefault(); gs.active = (gs.active + 1) % gs.results.length; highlight(); }
  else if (e.key === "ArrowUp" && gs.results.length) { e.preventDefault(); gs.active = (gs.active - 1 + gs.results.length) % gs.results.length; highlight(); }
  else if (e.key === "Enter") { e.preventDefault(); if (gs.active >= 0) pickResult(gs.active); }
  else if (e.key === "Escape") { if (gs.input.value) { gs.input.value = ""; closeSearch(); } else gs.input.blur(); }
});
document.addEventListener("keydown", (e) => {
  const tag = (e.target && e.target.tagName) || "";
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(tag) && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); gs.input.focus(); }
  if (e.key === "Escape") hideTip();
});
document.getElementById("skip").addEventListener("click", () => app.focus());

// ---------- finding types, limitations and the charts of the new views ----------
// Every figure on these views is labelled by what it is: observed, inferred, an
// estimate, a hypothesis, the result of a fixed rule, or computed by the dashboard
// (only the response-interval statistics). Limitations are shown on the screen they
// apply to, never folded away.

const TYPE_LABEL = { observed: "Observed", inferred: "Inferred", estimate: "Estimate", hypothesis: "Hypothesis",
  unavailable: "Unavailable", rule: "Fixed rule", computed: "Computed by the dashboard" };
const TYPE_CLASS = { observed: "observed", inferred: "inferred", estimate: "estimate", hypothesis: "hyp",
  unavailable: "unavailable", rule: "rule", computed: "rule" };
const typeChip = (type) => chip(TYPE_LABEL[type] || type, TYPE_CLASS[type] || null);
const intFmt = new Intl.NumberFormat("en-US");
const oneFmt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
const count = (v) => (v === null || v === undefined ? "—" : intFmt.format(v));
const hrs = (v) => (v === null || v === undefined ? "—" : `${numFmt.format(v)} h`);
// Hours with a reading aid in days for long intervals (a unit conversion for display only).
const hrsLong = (v) => (v === null || v === undefined ? "—" : v >= 48 ? `${numFmt.format(v)} h (about ${oneFmt.format(v / 24)} days)` : `${numFmt.format(v)} h`);

function limitsBox(items, title) {
  return h("section", { class: "limits", "aria-label": title || "Limitations" },
    h("h2", {}, chip("Limits", "unavailable"), h("span", { text: title || "What these figures do not show" })),
    h("ul", {}, items.map((t) => h("li", { text: t }))));
}
function callout(text, opts) {
  const o = opts || {};
  return h("div", { class: `callout${o.warn ? " callout-warn" : ""}`, role: "note" }, o.chip || null,
    h("div", {}, o.strong ? h("strong", { text: `${o.strong} ` }) : null, text));
}
function typeLegend(types) {
  return h("div", { class: "type-legend" }, Object.entries(types).map(([k, text]) => h("div", {}, typeChip(k), h("span", { text }))));
}
function checkGrid(items) {
  return h("div", { class: "check-grid" }, items.map(([label, value]) => h("div", {}, h("div", { class: "cv", text: value }), h("div", { class: "cl", text: label }))));
}

// Horizontal bars on a logarithmic scale (powers of ten), for counts of different
// units that span several orders of magnitude. One series, one color.
function logBars(rows, label) {
  const max = Math.max(10, ...rows.map((r) => r.value || 0));
  const top = Math.pow(10, Math.ceil(Math.log10(max)));
  const pos = (v) => (v <= 1 ? 0 : (Math.log10(v) / Math.log10(top)) * 100);
  const ticks = [];
  for (let t = 1; t <= top; t *= 10) ticks.push(t);
  const items = rows.map((r) => {
    const el = h(r.href ? "a" : "div", { class: "hbar-row", href: r.href || null, tabindex: r.href ? null : "0",
      "aria-label": `${r.label}: ${count(r.value)} ${r.unit} (${TYPE_LABEL[r.type]})` },
    h("div", { class: "hbar-label" }, h("span", { class: "hbar-name", text: r.label }), h("span", { class: "hbar-sub", text: r.unit })),
    h("div", { class: "hbar-track" }, place(h("div", { class: "hbar-fill" }), { width: `${Math.max(pos(r.value), 0.8)}%` })),
    h("div", { class: "hbar-value", text: count(r.value) }));
    return withTip(el, `${r.label}: ${count(r.value)} ${r.unit}. ${TYPE_LABEL[r.type]}. ${r.tip || ""}`.trim());
  });
  const axis = h("div", { class: "hbar-axis", "aria-hidden": "true" }, h("span", {}),
    h("div", { class: "hbar-ticks" }, ticks.map((t) => place(h("span", { text: count(t) }), { left: `${pos(t)}%` }))), h("span", {}));
  return h("div", { class: "hbars", "aria-label": label }, items, axis);
}

// Counts per bucket as columns, each labelled with its count; the buckets that hold the
// median and the P90 carry a marker. Column heights share one linear scale from zero.
function bucketOf(dist, value) {
  if (value === null || value === undefined) return -1;
  let lower = 0;
  for (let i = 0; i < dist.length; i += 1) {
    const upper = dist[i].upper_hours;
    if (value >= lower && (upper === null || value < upper)) return i;
    lower = upper;
  }
  return -1;
}
function histogram(dist, marks, label) {
  const top = niceScale(Math.max(1, ...dist.map((d) => d.count)), 4).top;
  const cols = dist.map((d, i) => {
    const here = marks.filter((x) => bucketOf(dist, x.value) === i);
    const el = h("div", { class: "hist-col", tabindex: "0", "aria-label": `${d.bucket}: ${count(d.count)} intervals${here.length ? `; holds the ${here.map((x) => x.name).join(" and ")}` : ""}` },
      h("div", { class: "hist-plot" },
        here.length ? h("div", { class: "hist-marks" }, here.map((x) => h("span", { class: "hist-mark", text: `${x.short} ${hrs(x.value)}` }))) : null,
        h("span", { class: "hist-count", text: count(d.count) }),
        place(h("div", { class: "hist-bar" }), { height: `${(d.count / top) * 100}%` })),
      h("div", { class: "hist-label", text: d.bucket }));
    return withTip(el, `${d.bucket}: ${count(d.count)} intervals${here.length ? `. Holds the ${here.map((x) => `${x.name} (${hrs(x.value)})`).join(" and ")}.` : "."}`);
  });
  return h("div", { class: "hist", role: "img", "aria-label": label }, h("div", { class: "hist-cols" }, cols));
}

// Low-base-high per opportunity on one shared scale; hypotheses use the hatched style.
function rangeChart(rows, opts) {
  const scale = niceScale(Math.max(...rows.map((x) => x.r.high)), 4);
  const items = rows.map((x) => withTip(h("a", { class: "range-row", href: x.href,
    "aria-label": `${x.name}: base ${opts.fmt(x.r.base)}, range ${opts.fmt(x.r.low)} to ${opts.fmt(x.r.high)} (${opts.kind})` },
  h("div", { class: "range-name", text: x.name }),
  rangeBar(x.r, scale.top),
  h("div", { class: "range-value" }, opts.fmt(x.r.base), h("small", { text: `${opts.fmt0(x.r.low)} – ${opts.fmt0(x.r.high)}` }))),
  `${x.name}: base ${opts.fmt(x.r.base)}; low ${opts.fmt(x.r.low)}, high ${opts.fmt(x.r.high)}. ${opts.kind}, observed window.`));
  const axis = h("div", { class: "range-scale", "aria-hidden": "true" }, h("span", {}),
    h("div", { class: "ticks" }, scale.ticks.map((t) => h("span", { text: opts.fmt0(t) }))), h("span", {}));
  return h("div", { class: `ranges${opts.hyp ? " hyp" : ""}`, "aria-label": opts.label }, items, axis);
}

// ---------- overview: headline indicators and the data funnel ----------

function pipelineSection(ov) {
  const p = ov.pipeline, sel = p.selected;
  const kpis = h("div", { class: "kpis kpis-pipeline" },
    kpi("Messages analysed", count(p.messages.unique), `${count(p.messages.files)} files read · ${count(p.messages.duplicates)} duplicates`, { chip: typeChip("observed") }),
    kpi("Threads", count(p.threads.total), `${count(p.threads.multi_message)} with more than one message · reconstructed by the pipeline`, { chip: typeChip("inferred") }),
    kpi("Process candidates", count(p.process_candidates.total), "Recurrences in the archive, not confirmed processes", { chip: typeChip("inferred") }),
    kpi("Opportunities", count(p.opportunities.total), `${p.opportunities.case_groups} case groups · ${p.opportunities.recurring_patterns} recurring patterns`,
      { chip: typeChip("inferred"), href: "#/opportunities", hrefText: "All opportunities →" }),
    kpi("Selected for artifacts", sel.available ? count(sel.count) : "Not available",
      sel.available ? `Chosen by a fixed rule from ${count(p.opportunities.total)} opportunities` : sel.reason,
      { chip: typeChip("rule"), muted: !sel.available, href: sel.available ? "#/artifacts" : null, hrefText: "Artifacts →" }));
  const stages = [
    { label: "Messages", unit: "unique messages", value: p.messages.unique, type: "observed", tip: "Every file of the archive, read and de-duplicated." },
    { label: "Threads", unit: "reconstructed threads", value: p.threads.total, type: "inferred", tip: "Grouped by subject, prefixes, quoted chains and participants." },
    { label: "Process candidates", unit: "recurrences", value: p.process_candidates.total, type: "inferred", tip: "Repeated subject templates, subject term families and repeated bodies." },
    { label: "Opportunities", unit: "case groups and patterns", value: p.opportunities.total, type: "inferred", href: "#/opportunities", tip: "Ranked by the pipeline." },
  ];
  if (sel.available) stages.push({ label: "Selected", unit: "for drafted artifacts", value: sel.count, type: "rule", href: "#/artifacts", tip: "Opportunities that pass the artifact selection rules." });
  const funnel = card("From messages to selected opportunities",
    "Each stage counts a different unit, so the bars compare sizes, not conversion rates. Logarithmic scale: each step on the axis is ten times the previous one.",
    [logBars(stages, "Counts per stage, logarithmic scale"),
      h("details", { class: "table-view" }, h("summary", { text: "Show as table" }),
        table([{ label: "Stage" }, { label: "Count", num: true }, { label: "Unit" }, { label: "Kind of figure" }],
          stages.map((st) => [st.label, count(st.value), st.unit, TYPE_LABEL[st.type]]), { dense: true }))]);
  return [kpis, funnel, limitsBox(ov.limitations, "Limits of these indicators")];
}

// ---------- opportunities ----------

function artifactsByOpportunity(arts) {
  const by = new Map();
  for (const d of (arts && arts.documents) || []) {
    if (!by.has(d.opportunity_id)) by.set(d.opportunity_id, []);
    by.get(d.opportunity_id).push(d);
  }
  return by;
}
const docHref = (d) => `#/artifact/${d.opportunity_id}/${d.file}`;
const docLabel = (d) => humanize(d.kind).replace(/^./, (c) => c.toUpperCase()).replace(/^Sop$/, "SOP");

async function viewOpportunities() {
  const [ov, arts] = await Promise.all([api("/api/overview"), api("/api/artifacts")]);
  const sel = ov.pipeline.selected;
  const selected = new Set(sel.opportunity_ids);
  const failed = new Map(sel.not_selected.map((x) => [x.opportunity_id, x.failed_rules]));
  const docs = artifactsByOpportunity(arts);
  const rows = [...ov.case_groups, ...ov.recurring_patterns].sort((a, b) => a.rank - b.rank);
  const artifactCell = (r) => {
    if (!sel.available) return h("span", { class: "small", text: "Not available" });
    if (!selected.has(r.opportunity_id)) return h("span", { class: "small", text: `Not selected: ${(failed.get(r.opportunity_id) || []).map(humanize).join(", ")}` });
    const list = docs.get(r.opportunity_id) || [];
    return h("div", { class: "doc-links" }, statusTag("pass", "Selected"),
      list.map((d) => (d.status === "available" ? link(docHref(d), docLabel(d)) : h("span", { class: "small", text: `${docLabel(d)}: ${humanize(d.status)}` }))));
  };
  const table1 = dataTable({ name: "opportunities", file: "opportunities", rows, tall: false,
    columns: [
      col("Rank", { num: true, cls: "rank", value: (r) => r.rank }),
      col("Opportunity", { cls: "name-cell", value: (r) => r.name, cell: opportunityCell }),
      col("Type", { value: (r) => (r.category === "exception_handling" ? "Case group" : "Recurring pattern"), cell: (r) => kindChip(r.category) }),
      col("Count", { num: true, value: (r) => r.count, text: (r) => `${r.count} ${plural(r.count, r.unit)}` }),
      col("Active months", { num: true, value: (r) => r.active_months }),
      col("Confidence", { value: (r) => r.confidence }),
      col("Hours and dollars", { value: (r) => (r.window ? "Estimated, observed window" : "Not quantified"),
        cell: (r) => (r.window ? typeChip("estimate") : chip("Not quantified", "pattern")) }),
      col("Artifacts", { value: (r) => (selected.has(r.opportunity_id) ? "selected" : "not selected"), cell: artifactCell }),
      col("Opportunity ID", { csvOnly: true, text: (r) => r.opportunity_id }),
    ] });
  const rules = sel.available ? Object.entries(sel.rules).map(([k, v]) => [humanize(k), Array.isArray(v) ? v.map(humanize).join(", ") : humanize(String(v))]) : [];
  return [pageHead({ crumbs: [h("span", { text: "Opportunities" })], title: "Opportunities",
    lede: "Every opportunity the pipeline ranked. Case groups come from reviewer cases and carry estimated hours and dollars over the observed window; recurring patterns are observed in the archive and are not quantified. Open one to see its evidence." }),
  card("All opportunities", `${rows.length} opportunities, ranked by the pipeline. ${sel.available ? `${sel.count} passed the artifact selection rules.` : ""}`, table1),
  sel.available ? card("Artifact selection rules", "A fixed, documented rule over the published opportunities. Being selected does not validate a saving.",
    table([{ label: "Rule" }, { label: "Threshold" }], rules, { dense: true }), { variant: "secondary", action: typeChip("rule") }) : null,
  limitsBox(ov.limitations, "Limits of the opportunity list")];
}

// ---------- impact ----------

const UNAVAILABLE_TITLE = { monthly: ["Monthly value", "Not calculated"], proven_savings: ["Proven savings", "None reported"],
  roi: ["Return on investment", "Not available"] };

async function viewImpact() {
  const im = await api("/api/impact");
  const win = im.observation_window;
  const period = win ? `${monthLabel(win.first_month)} – ${monthLabel(win.last_month)}, ${win.months} months` : "the observed window";
  const t = im.totals;
  const rows = (key) => im.rows.map((r) => ({ name: r.name, href: href.opportunity(r.opportunity_id), r: r[key] }));
  const strip = (blk, fmt) => h("div", { class: "figure-strip" },
    [["low", "Low"], ["base", "Base"], ["high", "High"]].map(([k, l]) => h("div", { class: k === "base" ? "fs-base" : null }, h("span", { class: "fv", text: fmt(blk[k]) }), h("span", { class: "fl", text: l }))));
  const usdWhole = (v) => usd0Fmt.format(v);
  const out = [pageHead({ crumbs: [h("span", { text: "Impact" })], title: "Estimated impact",
    lede: `Hours and dollars exactly as the pipeline published them, over ${period}, each labelled by what it is. Nothing on this page is a measured or proven saving.`,
    chips: [typeChip("estimate"), typeChip("hypothesis")] }),
  callout(`Incidents are observed in a curated sample of reviewer cases; minutes per activity are unvalidated assumptions at $${im.hourly_rate_usd} per hour. The window total is never divided into months.`,
    { strong: "Estimates, not measurements.", chip: typeChip("estimate") }),
  card("Estimated handling hours · observed window",
    "Documented incidents × minutes per activity (low, base and high assumptions), for every handling activity.",
    [strip(t.hours, hrs), rangeChart(rows("hours"), { fmt: hrs, fmt0: hrs, kind: "Estimate", label: "Estimated hours per opportunity" })],
    { action: typeChip("estimate"), variant: "impact-section" }),
  card("Estimated handling cost · observed window",
    `The estimated hours × $${im.hourly_rate_usd} per hour. Dollars come from exact hours, so they can differ by a few cents from the rounded hours × the rate.`,
    [strip(t.usd, usd), rangeChart(rows("usd"), { fmt: usd, fmt0: usdWhole, kind: "Estimate", label: "Estimated cost per opportunity" })],
    { action: typeChip("estimate"), variant: "impact-section" }),
  card("Automation hypothesis · observed window",
    "The part of the estimated cost for activities that the reviewer tags point to automation. An upper bound: no automation or realization rate is applied, and nothing has been automated.",
    [strip(t.automatable_usd, usd),
      h("p", { class: "note-line", text: `In hours: ${hrs(t.automatable_hours.base)} base, ${hrs(t.automatable_hours.low)} to ${hrs(t.automatable_hours.high)}.` }),
      rangeChart(rows("automatable_usd"), { fmt: usd, fmt0: usdWhole, kind: "Hypothesis", hyp: true, label: "Automation hypothesis per opportunity" })],
    { action: typeChip("hypothesis"), variant: "impact-section" }),
  layer("Not available"),
  h("div", { class: "kpis" }, im.unavailable.map((u) => {
    const [title, value] = UNAVAILABLE_TITLE[u.figure] || [humanize(u.figure), "Not available"];
    return h("div", { class: "kpi unavailable" }, h("div", { class: "kpi-label" }, h("span", { text: title }), typeChip("unavailable")),
      h("div", { class: "kpi-value muted", text: value }),
      h("div", { class: "kpi-sub", text: u.reason.replace(/^[^:]+:\s*/, "").replace(/^./, (c) => c.toUpperCase()) }));
  })),
  card("Detail per opportunity", "Only case groups are counted. Values are the pipeline's, rounded once at output.",
    dataTable({ name: "impact", file: "impact-window", rows: im.rows, search: false, tall: false,
      columns: [
        col("Opportunity", { cls: "name-cell", value: (r) => r.name, cell: (r) => link(href.opportunity(r.opportunity_id), r.name) }),
        col("Incidents (observed)", { num: true, value: (r) => r.incidents.value }),
        col("Minutes per incident, base (estimate)", { num: true, value: (r) => r.minutes_per_incident.base }),
        col("Hours, base (estimate)", { num: true, value: (r) => r.hours.base, text: (r) => hrs(r.hours.base), csv: (r) => r.hours.base }),
        col("Cost, base (estimate)", { num: true, value: (r) => r.usd.base, text: (r) => usd(r.usd.base), csv: (r) => r.usd.base }),
        col("Automatable, base (hypothesis)", { num: true, value: (r) => r.automatable_usd.base, text: (r) => usd(r.automatable_usd.base), csv: (r) => r.automatable_usd.base }),
        col("Monthly value", { value: () => "not calculated", text: () => "Not calculated" }),
        col("Selected for artifacts", { value: (r) => (r.selected_for_artifacts ? "yes" : "no") }),
      ] }),
    [h("p", { class: "note-line", text: `${im.excluded_from_totals.length} recurring patterns are left out of the totals: ${[...new Set(im.excluded_from_totals.map((e) => e.reason))].join("; ")}.` })]),
  card("Kinds of figure", null, typeLegend(im.finding_types), { variant: "secondary" }),
  limitsBox(im.limitations, "Limits of the impact figures")];
  return out;
}

// ---------- response intervals ----------

async function viewIntervals() {
  const b = await api("/api/bottlenecks");
  const o = b.overall;
  const stat = (v, n, min) => (v === null ? `Not computed (n = ${count(n)}, needs ${min})` : hrs(v));
  const cellStat = (v, n, min) => (v === null ? h("span", { class: "small", text: `Not computed (n < ${min})` }) : h("span", { class: "strong", text: hrs(v) }));
  const marks = [{ name: "median", short: "Median", value: o.median_hours }, { name: "90th percentile", short: "P90", value: o.p90_hours }].filter((x) => x.value !== null);
  const confRows = Object.entries(b.by_reconstruction_confidence).sort((x, y) => LEVEL_ORDER.indexOf(x[0]) - LEVEL_ORDER.indexOf(y[0]));
  return [pageHead({ crumbs: [h("span", { text: "Response intervals" })], title: "Intervals between responses",
    lede: "How long the archive's threads wait between one message and the reply from someone else. A description of the email record, computed by the dashboard from the pipeline's reconstructed threads.",
    chips: [typeChip("computed")] }),
  callout(b.measure, { strong: "Time between messages, not processing time.", warn: true, chip: chip("Read first", "hyp") }),
  h("div", { class: "kpis" },
    kpi("Intervals measured", count(o.n), `In ${count(b.threads.with_intervals)} of ${count(b.threads.total)} reconstructed threads`),
    kpi("Median interval", stat(o.median_hours, o.n, b.min_n.median), `n = ${count(o.n)} · half the intervals are shorter`),
    kpi("90th percentile (P90)", stat(o.p90_hours, o.n, b.min_n.p90), `n = ${count(o.n)} · ${o.p90_hours === null ? "" : `${hrsLong(o.p90_hours)} · `}9 in 10 intervals are at or below it`),
    kpi("Opportunities with enough intervals", `${b.opportunities_with_median} of ${b.opportunities.length}`,
      `A median needs n ≥ ${b.min_n.median}; a P90 needs n ≥ ${b.min_n.p90}`, { muted: b.opportunities_with_median === 0 })),
  card("Distribution of the intervals", `Counts of intervals per bucket, n = ${count(o.n)}. Bucket edges at 1 hour, 4 hours, 1 day, 3 days and 7 days: buckets widen as the intervals get longer, close to a logarithmic spacing, so quick replies and multi-day gaps fit one chart.`,
    [histogram(b.distribution, marks, `Intervals per bucket, n = ${o.n}`),
      h("details", { class: "table-view" }, h("summary", { text: "Show as table" }),
        table([{ label: "Bucket" }, { label: "Intervals", num: true }], b.distribution.map((d) => [d.bucket, count(d.count)]), { dense: true }))],
    { action: typeChip("computed") }),
  h("div", {},
    card("By thread reconstruction confidence", "How sure the pipeline is that the messages belong to one thread.",
      table([{ label: "Confidence" }, { label: "Threads with intervals", num: true }, { label: "n", num: true }, { label: "Median", num: true }, { label: "P90", num: true }],
        confRows.map(([level, s]) => [humanize(level), count(s.threads_with_intervals), count(s.n), cellStat(s.median_hours, s.n, b.min_n.median), cellStat(s.p90_hours, s.n, b.min_n.p90)]), { dense: true })),
    card("How the statistics are computed", null, h("dl", { class: "defs" },
      Object.entries(b.method).map(([k, v]) => [h("dt", { text: k === "p90" ? "P90" : humanize(k).replace(/^./, (c) => c.toUpperCase()) }), h("dd", { text: v })])))),
  card("By opportunity", `No statistic is computed for an opportunity below the minimum sample. ${b.opportunities_with_median === 0 ? "No opportunity reaches it, so each row shows only its n." : ""}`,
    dataTable({ name: "intervals by opportunity", file: "intervals-by-opportunity", rows: b.opportunities, tall: false,
      columns: [
        col("Rank", { num: true, cls: "rank", value: (r) => r.rank }),
        col("Opportunity", { cls: "name-cell", value: (r) => r.name, cell: (r) => link(href.opportunity(r.opportunity_id), r.name) }),
        col("Type", { value: (r) => (r.category === "exception_handling" ? "Case group" : "Recurring pattern"), cell: (r) => kindChip(r.category) }),
        col("Threads linked", { num: true, value: (r) => r.threads_linked }),
        col("Threads with intervals", { num: true, value: (r) => r.threads_with_intervals }),
        col("n", { num: true, value: (r) => r.n }),
        col("Median", { num: true, value: (r) => (r.median_hours === null ? -1 : r.median_hours), text: (r) => (r.median_hours === null ? "not computed" : String(r.median_hours)), cell: (r) => cellStat(r.median_hours, r.n, b.min_n.median) }),
        col("P90", { num: true, value: (r) => (r.p90_hours === null ? -1 : r.p90_hours), text: (r) => (r.p90_hours === null ? "not computed" : String(r.p90_hours)), cell: (r) => cellStat(r.p90_hours, r.n, b.min_n.p90) }),
      ] })),
  limitsBox(b.limitations, "Limits of the interval figures")];
}

// ---------- artifacts ----------

const CHECK_LABEL = { packages_checked: "Evidence packages", artifacts_checked: "Documents", quotes_checked: "Quotes checked",
  quotes_found_in_raw_file: "Quotes found in the raw file", figures_checked: "Figures checked", segments_checked: "Text segments traced",
  published_files_privacy_checked: "Files privacy-checked", raw_message_id_matches: "Message-IDs matched" };

async function viewArtifacts() {
  const [a, ov] = await Promise.all([api("/api/artifacts"), api("/api/overview")]);
  const head = pageHead({ crumbs: [h("span", { text: "Artifacts" })], title: "Drafted artifacts",
    lede: "Operational drafts generated without a model from the evidence package of each selected opportunity: procedures, checklists and templates. Each one is validated against the analysis and the raw corpus before it is shown." });
  if (!a.available) {
    return [head, card(null, null, emptyState("No artifacts generated", "Run observation-artifacts (or observation-run), then restart the dashboard."))];
  }
  const valid = a.validation.status === "valid";
  const names = new Map([...ov.case_groups, ...ov.recurring_patterns].map((r) => [r.opportunity_id, r]));
  const docs = artifactsByOpportunity(a);
  const checks = Object.entries(a.validation.checks).filter(([k]) => CHECK_LABEL[k]).map(([k, v]) => [CHECK_LABEL[k], count(v)]);
  const out = [head,
    callout("Proposals, not existing procedures: they name no owner, set no deadline and validate no saving.", { strong: "Drafts.", chip: chip("Draft", "hyp") }),
    card("Validation", `${a.validation.source}, run when the dashboard started. Content is served only while it reports valid.`,
      [h("p", {}, valid ? statusTag("pass", "Valid: every check passed") : statusTag("fail", `Rejected: ${a.validation.errors.length} errors`)),
        checks.length ? checkGrid(checks) : null,
        a.validation.errors.length ? [h("h3", { text: "Errors" }), list(a.validation.errors)] : null]),
    card("Integrity of the files", "Every served document matches its SHA-256 in the manifest. Unlisted files are counted, never shown.",
      checkGrid([["Listed in the manifest", count(a.files_listed)], ["On disk", count(a.files_on_disk)], ["Missing", count(a.missing_files.length)],
        ["Hash mismatches", count(a.hash_mismatches.length)], ["Unlisted files", count(a.unlisted_files)]]), { variant: "secondary" }),
    layer("Documents by opportunity")];
  for (const [oid, list1] of docs) {
    const r = names.get(oid);
    out.push(card(r ? r.name : oid, r ? `Rank ${r.rank} · ${r.count} ${plural(r.count, r.unit)} · evidence package ${a.packages.find((p) => p.opportunity_id === oid)?.integrity === "match" ? "intact" : "not intact"}` : null,
      table([{ label: "Document" }, { label: "Lines", num: true }, { label: "Integrity" }, { label: "Status" }, { label: "" }],
        list1.map((d) => [docLabel(d), d.lines === null ? "—" : count(d.lines),
          d.integrity === "match" ? statusTag("pass", "SHA-256 matches") : statusTag("fail", humanize(d.integrity)),
          d.status === "available" ? statusTag("pass", "Validated") : statusTag("warn", humanize(d.status)),
          d.status === "available" ? link(docHref(d), "Open →", { class: "card-action" }) : h("span", { class: "small", text: d.status_text })]), { dense: true }),
      { action: link(href.opportunity(oid), "Opportunity →", { class: "card-action" }) }));
  }
  out.push(limitsBox(a.limitations, "Limits of the artifacts"));
  return out;
}

// Markdown subset of the artifact renderer: headings, quotes, lists and tasks, tables,
// code fences and inline code. Built with text nodes only; a Message-ID cited by the
// package links to the cited message when the dashboard can show it.
function docRenderer(lines, mids) {
  const ids = new Set(lines.flat().filter((s) => s.message_id).map((s) => s.message_id));
  const text = (segs) => segs.map((s) => (s.message_id !== undefined ? s.message_id : s.text)).join("");
  const midNode = (id) => (mids.has(id) ? link(href.message(mids.get(id), id), id, { class: "mid" }) : h("code", { text: id }));
  const inline = (str) => {
    const out = []; let code = false;
    const parts = str.split(/(<[^<>\s]+@[^<>\s]+>)/);
    for (const part of parts) {
      if (ids.has(part)) { out.push(midNode(part)); continue; }
      part.split("`").forEach((piece, i) => {
        if (i > 0) code = !code;
        if (piece) out.push(code ? h("code", { text: piece }) : document.createTextNode(piece));
      });
    }
    return out;
  };
  const raws = lines.map(text);
  const out = [];
  let i = 0;
  while (i < raws.length) {
    const raw = raws[i];
    if (raw.startsWith("```")) {
      const buf = []; i += 1;
      while (i < raws.length && !raws[i].startsWith("```")) { buf.push(raws[i]); i += 1; }
      i += 1; out.push(h("pre", { text: buf.join("\n") })); continue;
    }
    const heading = raw.match(/^(#{1,3}) (.*)$/);
    if (heading) { out.push(h(`h${heading[1].length}`, {}, inline(heading[2]))); i += 1; continue; }
    if (raw.startsWith(">")) {
      const buf = [];
      while (i < raws.length && raws[i].startsWith(">")) { buf.push(raws[i].replace(/^>\s?/, "")); i += 1; }
      out.push(h("blockquote", {}, inline(buf.join(" ")))); continue;
    }
    if (raw.startsWith("|")) {
      const buf = [];
      while (i < raws.length && raws[i].startsWith("|")) { buf.push(raws[i]); i += 1; }
      const cells = (r) => r.replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
      const body = buf.slice(2).map(cells);
      const head = cells(buf[0]);
      out.push(h("div", { class: "table-scroll" }, h("table", { class: "dense" },
        h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col" }, inline(c))))),
        h("tbody", {}, body.map((r) => h("tr", {}, r.map((c) => h("td", {}, c ? inline(c) : "")))))))); continue;
    }
    if (/^\s*- /.test(raw)) {
      const root = h("ul", {});
      const stack = [{ indent: raw.search(/\S/), ul: root, li: null }];
      while (i < raws.length && (/^\s*- /.test(raws[i]) || (/^\s+\S/.test(raws[i]) && stack[stack.length - 1].li))) {
        const line = raws[i]; i += 1;
        const indent = line.search(/\S/);
        if (!/^\s*- /.test(line)) { stack[stack.length - 1].li.append(" ", ...inline(line.trim())); continue; }
        while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
        let top = stack[stack.length - 1];
        if (indent > top.indent && top.li) { const ul = h("ul", {}); top.li.append(ul); top = { indent, ul, li: null }; stack.push(top); }
        let body = line.trim().slice(2);
        const task = body.startsWith("[ ] ");
        if (task) body = body.slice(4);
        const li = h("li", { class: task ? "task" : null }, task ? h("span", {}, inline(body)) : inline(body));
        top.ul.append(li); top.li = li;
      }
      out.push(root); continue;
    }
    if (!raw.trim()) { i += 1; continue; }
    const buf = [];
    while (i < raws.length && raws[i].trim() && !/^(#{1,3} |>|\||```|\s*- )/.test(raws[i])) { buf.push(raws[i]); i += 1; }
    out.push(h("p", {}, inline(buf.join(" "))));
  }
  return out;
}

async function viewArtifact(m) {
  const [d, idx] = await Promise.all([api(`/api/artifact/${m[1]}/${m[2]}`), api("/api/search")]);
  const mids = new Map(idx.messages.map((x) => [x.message_id, x.path]));
  return [pageHead({ crumbs: [link("#/artifacts", "Artifacts"), link(href.opportunity(d.opportunity_id), d.opportunity_name || d.opportunity_id)],
    title: `${docLabel(d)} · ${d.opportunity_name || d.opportunity_id}`,
    chips: [d.validation === "valid" ? statusTag("pass", "Validated") : statusTag("fail", "Not validated"), chip("Draft", "hyp")] }),
  h("div", { class: "doc-meta" }, h("span", {}, "File ", h("span", { class: "mono", text: `${d.opportunity_id}/${d.file}` })),
    withTip(h("span", { tabindex: "0" }, "SHA-256 ", h("span", { class: "mono", text: d.sha256.slice(0, 16) })), `SHA-256 checked against the manifest at start: ${d.sha256}`),
    h("span", { text: "Message-IDs link to the cited message" })),
  card(null, null, h("article", { class: "doc" }, docRenderer(d.lines, mids)))];
}

// ---------- router -------------------------------------------------------------

const routes = [
  [/^#?\/?$/, viewOverview, "overview"],
  [/^#\/totals$/, viewTotals, "impact"],
  [/^#\/opportunities$/, viewOpportunities, "opportunities"],
  [/^#\/impact$/, viewImpact, "impact"],
  [/^#\/intervals$/, viewIntervals, "intervals"],
  [/^#\/artifacts$/, viewArtifacts, "artifacts"],
  [/^#\/artifact\/(op-[0-9a-f]{12})\/([a-z_]+\.md)$/, viewArtifact, "artifacts"],
  [/^#\/report$/, viewReport, "overview"],
  [/^#\/method$/, viewMethod, "method"],
  [/^#\/opportunity\/(op-[0-9a-f]{12})$/, viewOpportunity, "opportunities"],
  [/^#\/opportunity\/(op-[0-9a-f]{12})\/month\/(\d{4}-\d{2})$/, viewMonth, "opportunities"],
  [/^#\/case\/([a-z0-9_]+)$/, viewCase, "overview"],
  [/^#\/message\/([^/]+)\/([^/]+)$/, viewMessage, "overview"],
];

let renderSeq = 0;
let shown = { path: null, base: null };
const scrollMemory = new Map();

async function render(force) {
  const { path, params } = parseHash();
  const baseParams = new URLSearchParams(params);
  baseParams.delete("panel");
  const base = baseParams.toString();
  syncPanel(params);
  if (!force && shown.path === path && shown.base === base) return;   // only the panel changed
  const samePath = shown.path === path;
  shown = { path, base };
  const seq = ++renderSeq;
  hideTip();
  closeSearch();
  const hit = routes.find(([re]) => re.test(path));
  document.querySelectorAll(".topbar nav a").forEach((a) => a.classList.toggle("active", !!hit && a.dataset.nav === hit[2]));
  const focusedId = samePath && document.activeElement && document.activeElement.id ? document.activeElement.id : null;
  const skeletonTimer = setTimeout(() => {
    if (seq === renderSeq) { app.setAttribute("aria-busy", "true"); app.replaceChildren(...skeleton()); }
  }, 150);
  let out;
  try {
    out = hit ? await hit[1](path.match(hit[0]), params)
      : [pageHead({ title: "Page not found", lede: "This address is not part of the dashboard." }), link("#/", "Back to the overview", { class: "btn btn-ghost" })];
  } catch (e) {
    out = errorState(e);
  }
  clearTimeout(skeletonTimer);
  if (seq !== renderSeq) return;
  app.removeAttribute("aria-busy");
  const nodes = Array.isArray(out) ? out : out.nodes;
  app.replaceChildren(...nodes.flat(Infinity).filter(Boolean));
  if (samePath) {
    const el = focusedId && document.getElementById(focusedId);
    if (el) el.focus({ preventScroll: true });
  } else {
    window.scrollTo(0, scrollMemory.get(location.hash || "#/") || 0);
    if (!(panel.el && !panel.el.hidden)) app.focus({ preventScroll: true });
  }
  if (!Array.isArray(out) && out.after) out.after();
}

function wireThemeToggle() {
  const toggle = document.getElementById("theme-toggle");
  if (!toggle || !window.setTheme) return;
  const sync = () => {
    const light = document.documentElement.getAttribute("data-theme") === "light";
    const label = light ? "Switch to the dark theme" : "Switch to the light theme";
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
  };
  toggle.addEventListener("click", () => {
    window.setTheme(document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light");
    sync();
  });
  sync();
}

async function init() {
  wireThemeToggle();
  try {
    const ov = await api("/api/overview");
    document.getElementById("scope-text").textContent = ov.scope_statement;
    const dv = ov.data_version;
    document.getElementById("footer").replaceChildren(
      h("span", { text: "Figures from data/analysis/opportunities.json · read-only, served on localhost." }),
      h("span", { class: "footer-version" }, "Data version: ",
        withTip(h("span", { class: "mono", tabindex: "0", text: `code ${dv.code_version}` }), "Version of the analysis code that wrote the figures (from the pipeline manifest)."),
        " · ",
        withTip(h("span", { class: "mono", tabindex: "0", text: `opportunities ${dv.opportunities_sha256.slice(0, 12)}` }), `SHA-256 of opportunities.json: ${dv.opportunities_sha256}`),
        " · ",
        withTip(h("span", { class: "mono", tabindex: "0", text: `inventory ${String(dv.inventory_sha256).slice(0, 12)}` }), `SHA-256 of the corpus inventory: ${dv.inventory_sha256}`)));
  } catch (e) {
    document.getElementById("scope-text").textContent = "The overview could not be loaded.";
  }
  render();
}

window.addEventListener("hashchange", (e) => {
  try { scrollMemory.set(new URL(e.oldURL).hash || "#/", window.scrollY); } catch (err) { /* ignore */ }
  render();
});
init();
