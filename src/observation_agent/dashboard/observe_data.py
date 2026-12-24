"""Read-only adapter for the published /observe workflow outputs."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from observation_agent.dashboard.data import DashboardError, NotFound

_ID = re.compile(r"^ob-[0-9a-f]{12}$")


class ObserveData:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.base = self.root / "output" / "observe"
        required = [self.base / n for n in ("opportunities.json", "coverage.json", "manifest.json", "report.md")]
        missing = [str(p) for p in required if not p.is_file()]
        if missing:
            raise DashboardError("missing /observe outputs: " + ", ".join(missing))
        self.doc = json.loads(required[0].read_text(encoding="utf-8"))
        self.coverage = json.loads(required[1].read_text(encoding="utf-8"))
        self.manifest = json.loads(required[2].read_text(encoding="utf-8"))
        self.by_id = {o["opportunity_id"]: o for o in self.doc.get("opportunities", [])}

    @staticmethod
    def _estimate(o):
        return o.get("estimate", {})

    def overview(self):
        t = self.doc.get("totals", {})
        files = self.coverage.get("files", 0)
        messages = self.coverage.get("messages", [])
        statuses = {}
        for item in messages if isinstance(messages, list) else []:
            status = item.get("status", "unknown") if isinstance(item, dict) else "unknown"
            statuses[status] = statuses.get(status, 0) + 1
        return {
            "scope": self.doc.get("scope", ""),
            "totals": t,
            "coverage": {"files_total": files, "messages_total": len(messages) if isinstance(messages, list) else 0, "statuses": statuses},
            "opportunity_count": len(self.by_id),
            "draft_count": sum(bool(o.get("draft")) for o in self.by_id.values()),
            "rate_usd_per_hour": self.doc.get("rate_usd_per_hour"),
            "effort_basis": self.doc.get("effort_basis"),
            "published_at": self.manifest.get("published_at"),
            "content_sha256": self.manifest.get("content_sha256"),
        }

    def opportunities(self, confidence=None, frequency=None, query=None):
        rows = []
        q = (query or "").casefold().strip()
        for o in sorted(self.by_id.values(), key=lambda x: x.get("rank", 99999)):
            if confidence and o.get("confidence") != confidence:
                continue
            if frequency and o.get("frequency", {}).get("basis") != frequency:
                continue
            if q and q not in (o.get("name", "") + " " + o.get("description", "")).casefold():
                continue
            e = self._estimate(o)
            rows.append({k: o.get(k) for k in ("opportunity_id", "rank", "name", "description", "kind", "confidence", "occurrences", "distinct_days", "first_date", "last_date", "frequency", "draft")} | {"estimate": e})
        return {"items": rows, "count": len(rows)}

    def opportunity(self, oid):
        if not _ID.fullmatch(oid) or oid not in self.by_id:
            raise NotFound(oid)
        o = self.by_id[oid]
        evidence = []
        for e in o.get("evidence", []):
            quote = e.get("quote") or {}
            if e.get("quote_status") != "validated" or not quote.get("text"):
                continue
            evidence.append({k: e.get(k) for k in ("evidence_id", "date", "role", "path", "message_id", "quote_status")} | {"quote": quote.get("text")})
        stalls = []
        for s in o.get("stalls", []):
            items = []
            for e in s.get("evidence", []):
                q = e.get("quote") or {}
                if e.get("quote_status") == "validated" and q.get("text"):
                    items.append({"path": e.get("path"), "message_id": e.get("message_id"), "quote": q["text"]})
            stalls.append({"reason": s.get("reason"), "evidence": items})
        result = {
            "opportunity_id": oid, "rank": o.get("rank"), "name": o.get("name"),
            "description": o.get("description"), "kind": o.get("kind"), "confidence": o.get("confidence"),
            "occurrences": o.get("occurrences"), "distinct_days": o.get("distinct_days"),
            "first_date": o.get("first_date"), "last_date": o.get("last_date"),
            "occurrences_by_month": o.get("occurrences_by_month", {}), "frequency": o.get("frequency", {}),
            "estimate": o.get("estimate", {}), "stalls": stalls, "participants": o.get("participants", []),
            "evidence": evidence, "open_questions": o.get("open_questions", []),
            "draft": o.get("draft"),
        }
        return result

    def draft(self, oid):
        o = self.by_id.get(oid) if _ID.fullmatch(oid) else None
        if not o or not o.get("draft"):
            raise NotFound(oid)
        rel = Path(o["draft"])
        if rel.is_absolute() or ".." in rel.parts or rel.as_posix() not in self.manifest.get("outputs", {}):
            raise NotFound(oid)
        path = self.base / rel
        if not path.is_file():
            raise NotFound(oid)
        content = path.read_text(encoding="utf-8")
        expected = self.manifest["outputs"][rel.as_posix()]
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise DashboardError("draft hash does not match the published manifest")
        return {"opportunity_id": oid, "name": o.get("name"), "file": rel.name, "content": content, "sha256": actual, "validation": "valid"}
