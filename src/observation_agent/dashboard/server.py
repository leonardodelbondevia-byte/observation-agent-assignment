"""HTTP server of the dashboard: standard library only, read-only, localhost.

Routes (GET and HEAD only):

    /                                   the page
    /static/app.js, /static/theme.js, /static/style.css   its scripts and style
    /api/overview                       executive summary, ranking, monthly counts
    /api/method                         assumptions, rules, privacy, limitations
    /api/impact                         hours and dollars by finding type; unavailable figures with reasons
    /api/bottlenecks                    intervals between responses: n, median, P90 (sample minimums apply)
    /api/artifacts                      generated documents, integrity and validation status
    /api/artifact/<id>/<file>.md        one validated document, served from the bytes checked at start
    /api/opportunity/<id>               one opportunity
    /api/opportunity/<id>/month/<YYYY-MM>   the units counted in that month
    /api/case/<case_id>                 one reviewer case
    /api/message?path=..&message_id=..  one cited message (header, quote, short context)
    /api/search                         names and identifiers for the global search

No URL path ever reaches the file system: static files come from a fixed list,
and a message is served only if it is cited, as recorded at start.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from observation_agent.dashboard.data import Dashboard, DashboardError, NotFound, privacy_gate
from observation_agent.dashboard.observe_data import ObserveData
from observation_agent.run import missing_root_markers

STATIC_DIR = Path(__file__).parent / "static"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    "/observe": ("observe.html", "text/html; charset=utf-8"),
    "/static/observe.js": ("observe.js", "text/javascript; charset=utf-8"),
    "/static/observe.css": ("observe.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
_OPPORTUNITY = re.compile(r"^/api/opportunity/((?:op|ob)-[0-9a-f]{12})$")
_MONTH = re.compile(r"^/api/opportunity/((?:op|ob)-[0-9a-f]{12})/month/(\d{4}-\d{2})$")
_CASE = re.compile(r"^/api/case/([a-z0-9_]+)$")
# Only a 12-hex opportunity id and a plain lowercase .md name: no slash, dot-dot or other path can match,
# and even a match is only looked up among the documents loaded at start.
_ARTIFACT = re.compile(r"^/api/artifact/((?:op|ob)-[0-9a-f]{12})/([a-z_]+\.md)$")


def route(dashboard: Dashboard, target: str, observe: ObserveData | None = None):
    """The JSON payload for an API path. Raises NotFound."""
    parts = urlsplit(target)
    path = parts.path
    if path.startswith("/api/observe/"):
        if observe is None:
            raise NotFound(path)
        if path == "/api/observe/overview":
            return observe.overview()
        if path == "/api/observe/opportunities":
            query = parse_qs(parts.query)
            return observe.opportunities(
                (query.get("confidence") or [None])[0],
                (query.get("frequency") or [None])[0],
                (query.get("q") or [None])[0],
            )
        m = re.fullmatch(r"/api/observe/opportunity/(ob-[0-9a-f]{12})", path)
        if m:
            return observe.opportunity(m.group(1))
        m = re.fullmatch(r"/api/observe/draft/(ob-[0-9a-f]{12})", path)
        if m:
            return observe.draft(m.group(1))
        raise NotFound(path)
    if path == "/api/overview":
        return dashboard.overview()
    if path == "/api/method":
        return dashboard.method()
    if path == "/api/impact":
        return dashboard.impact()
    if path == "/api/bottlenecks":
        return dashboard.bottlenecks
    if path == "/api/artifacts":
        return dashboard.artifacts.summary()
    if m := _ARTIFACT.match(path):
        return dashboard.artifact(m.group(1), m.group(2))
    if path == "/api/search":
        return dashboard.search_index()
    if m := _OPPORTUNITY.match(path):
        return dashboard.opportunity(m.group(1))
    if m := _MONTH.match(path):
        return dashboard.month(m.group(1), m.group(2))
    if m := _CASE.match(path):
        return dashboard.case(m.group(1))
    if path == "/api/message":
        query = parse_qs(parts.query)
        if len(query.get("path", [])) != 1 or len(query.get("message_id", [])) != 1:
            raise NotFound("path and message_id are required")
        return dashboard.message(query["path"][0], query["message_id"][0])
    raise NotFound(path)


def make_handler(dashboard: Dashboard, observe: ObserveData | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "observation-dashboard"
        sys_version = ""

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: HTTPStatus, payload) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            target = self.path
            plain = unquote(urlsplit(target).path)
            if plain in STATIC:
                name, content_type = STATIC[plain]
                self._send(HTTPStatus.OK, (STATIC_DIR / name).read_bytes(), content_type)
                return
            if not plain.startswith("/api/"):
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            try:
                payload = route(dashboard, target, observe)
                if not plain.startswith("/api/observe/"):
                    privacy_gate(payload, dashboard.names)
            except NotFound:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            except DashboardError:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "response withheld by the privacy check"})
                return
            self._json(HTTPStatus.OK, payload)

        do_HEAD = do_GET  # noqa: N815

        def _not_allowed(self):
            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed  # noqa: N815

        def log_message(self, format, *args):  # noqa: A002
            # Log the method and route only, never query strings (they hold message identifiers).
            sys.stderr.write(f"{self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")

    return Handler


def build_server(dashboard: Dashboard, port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(dashboard))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the dashboard on http://127.0.0.1:PORT (read-only).")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    parser.add_argument("--corpus", type=Path, default=None, help="raw corpus directory (default: ROOT/corpus)")
    parser.add_argument("--inventory", type=Path, default=None,
                        help="inventory (default: ROOT/data/cache/inventory.jsonl)")
    args = parser.parse_args(argv)
    # Same check as observation-run, before anything else: an invalid root gets a usage error.
    missing = missing_root_markers(args.root)
    if missing:
        parser.error(
            f"{args.root} is not the project root: missing {', '.join(missing)}. "
            "Run observation-dashboard from the repository root, or pass --root PATH_TO_THE_REPOSITORY."
        )
    try:
        dashboard = Dashboard(args.root, args.corpus, args.inventory)
        try:
            observe = ObserveData(args.root)
        except DashboardError as error:
            observe = None
            print(f"/observe view unavailable: {error}", file=sys.stderr)
        checked = dashboard.self_check()
    except DashboardError as error:
        print(f"dashboard not started: {error}", file=sys.stderr)
        return 1
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(dashboard, observe))
    print(f"{checked} responses passed the privacy check. Serving on http://127.0.0.1:{server.server_port}/ "
          "(Ctrl+C to stop)", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
