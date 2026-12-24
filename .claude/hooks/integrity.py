"""Integrity check of protected data and governance files. It checks and alerts.

This script never writes the baseline (``.claude/integrity.json``), never
updates the external trust anchor and never clears an alert. Only a person
does that, with ``accept_baseline.py`` in a separate terminal.

    integrity.py check --event session-start|post-tool|post-tool-failure|stop|subagent-stop

With no accepted baseline there is nothing to compare: the guard then keeps
the session in read-only mode (fail closed).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import audit  # noqa: E402

ROOT = Path(os.path.realpath(__file__)).parents[2]
BASELINE = Path(".claude/integrity.json")
ALERT = Path(".claude/state/integrity-alert.json")
SCHEMA_VERSION = 1

DATA_ROOTS = {"corpus": "corpus", "manual-csv": "data/manual", "backups": "data/cache/backups"}
DATA_CATEGORIES = ("corpus", "manual-csv", "backups", "quarantine")
ANCHORS, INSTRUCTIONS, GIT_DIR = "governance-anchors", "governance-instructions", "git-dir"
LOCKING = DATA_CATEGORIES + (ANCHORS, INSTRUCTIONS)
# The privacy scanner runs these project modules outside the sandbox, so it only
# runs the accepted version. A change blocks public writes, not the session.
PRIVACY_RULES = "privacy-rules"
PRIVACY_RULE_FILES = ("src/observation_agent/commercial_ids.py", "src/observation_agent/corpus_paths.py",
                      "src/observation_agent/privacy_guard.py")
ALL_CATEGORIES = LOCKING + (PRIVACY_RULES,)

ANCHOR_NAMES = frozenset({"settings.json", "settings.local.json", "integrity.json", "hooks", "audit", "state"})
# Inside .claude/ but not hashed: written by the hooks themselves, by the human
# acceptance, or by Claude Code. settings.local.json is checked by content instead.
_NOT_HASHED = frozenset({"integrity.json", "settings.local.json", "audit", "state", ".cc-writes", "worktrees"})
_QUARANTINE = re.compile(r"quarantine", re.IGNORECASE)


def classify(rel: str) -> str | None:
    """Protection category of a normalized path relative to the project root."""
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts:
        return None
    if parts[0] == ".git":
        return GIT_DIR
    if parts[0] == ".claude":
        return ANCHORS if len(parts) == 1 or parts[1] in ANCHOR_NAMES else INSTRUCTIONS
    joined = "/".join(parts)
    for category, base in DATA_ROOTS.items():
        if joined == base or joined.startswith(base + "/"):
            if category == "backups" and len(parts) > 3 and _QUARANTINE.search(parts[3]):
                return "quarantine"
            return category
    return None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _walk(base: Path):
    """(path, kind) for everything below base; symlinks are never followed."""
    try:
        entries = sorted(os.scandir(base), key=lambda e: e.name)
    except FileNotFoundError:
        return
    for entry in entries:
        path = Path(entry.path)
        if entry.is_symlink():
            yield path, "link"
        elif entry.is_dir(follow_symlinks=False):
            yield path, "dir"
            yield from _walk(path)
        elif entry.is_file(follow_symlinks=False):
            yield path, "file"
        else:
            yield path, "special"


def _add(digest, rel: str, kind: str, value: str) -> None:
    digest.update(json.dumps([rel, kind, value]).encode() + b"\n")


def _aggregate(root: Path, items) -> dict:
    digest, files = hashlib.sha256(), 0
    for path, kind in items:
        value = file_sha256(path) if kind == "file" else os.readlink(path) if kind == "link" else ""
        files += kind == "file"
        _add(digest, path.relative_to(root).as_posix(), kind, value)
    return {"sha256": digest.hexdigest(), "files": files}


def anchor_files(root: Path) -> list[tuple[Path, str]]:
    items = [(root / ".claude/settings.json", "file")] if (root / ".claude/settings.json").is_file() else []
    return items + list(_walk(root / ".claude/hooks"))


def _instruction_items(root: Path):
    claude = root / ".claude"
    for path, kind in _walk(claude):
        top = path.relative_to(claude).parts[0]
        if top in _NOT_HASHED or top in ("settings.json", "hooks"):
            continue
        # The sandbox leaves empty files, empty folders and devices as mount points
        # while a command runs. They hold no instruction, so they are not counted.
        try:
            if kind in ("dir", "special") or (kind == "file" and path.stat().st_size == 0):
                continue
        except FileNotFoundError:   # a mount point removed while listing
            continue
        yield path, kind


def digests(root: Path) -> dict[str, dict]:
    """One aggregate digest per category. No file name is kept."""
    out = {}
    for category in ("corpus", "manual-csv"):
        out[category] = _aggregate(root, _walk(root / DATA_ROOTS[category]))
    split: dict[str, list] = {"backups": [], "quarantine": []}
    for path, kind in _walk(root / DATA_ROOTS["backups"]):
        split[classify(path.relative_to(root).as_posix())].append((path, kind))
    for category, items in split.items():
        out[category] = _aggregate(root, items)
    out[ANCHORS] = _aggregate(root, anchor_files(root))
    out[INSTRUCTIONS] = _aggregate(root, _instruction_items(root))
    out[PRIVACY_RULES] = privacy_rules_digest(root)
    return out


def privacy_rules_digest(root: Path) -> dict:
    return _aggregate(root, [(root / f, "file") for f in PRIVACY_RULE_FILES if (root / f).is_file()])


class BaselineError(ValueError):
    pass


def load_baseline(root: Path) -> dict | None:
    """The accepted categories, or None if nothing was accepted yet."""
    try:
        data = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise BaselineError("baseline is unreadable") from error
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise BaselineError("baseline has an unknown schema")
    categories = data.get("categories")
    if not isinstance(categories, dict) or set(categories) != set(ALL_CATEGORIES):
        raise BaselineError("baseline does not cover every category")
    return categories


# --- external trust anchor (read only here) ---------------------------------------

def anchor_path() -> Path:
    return Path(os.path.expanduser("~")) / ".config/observation-agent/trust-anchor.sha256"


def anchor_lines(root: Path) -> str:
    """The anchor in sha256sum format, paths relative to the project root."""
    return "".join(f"{file_sha256(p)}  {p.relative_to(root).as_posix()}\n"
                   for p, kind in anchor_files(root) if kind == "file")


def anchor_problem(root: Path) -> str | None:
    """Also sees added files, which ``sha256sum -c`` alone does not report."""
    try:
        recorded = anchor_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return "trust_anchor_missing"
    except (OSError, ValueError):
        return "trust_anchor_unreadable"
    if any(kind in ("link", "special") for _, kind in anchor_files(root)):
        return "trust_anchor_mismatch"
    return None if recorded == anchor_lines(root) else "trust_anchor_mismatch"


# --- problems and the alert -------------------------------------------------------

def binding_problem(root: Path) -> str | None:
    """The baseline must be the one recorded by the last human acceptance."""
    try:
        head = audit.read_head(root)
    except ValueError:
        return "audit:head_malformed"
    if head.get("accepted_integrity_sha256") != file_sha256(root / BASELINE):
        return "baseline_not_accepted"
    return None


def find_problems(root: Path, full_audit: bool = False) -> list[str]:
    import config_guard
    problems = [f"config:{w}" for w in config_guard.all_weaknesses(root)]
    baseline = load_baseline(root)
    if full_audit:
        broken = audit.verify(root)
        if broken:
            problems.append(f"audit:{broken}")
    if baseline is not None:
        current = digests(root)
        problems += [f"diverged:{c}" for c in LOCKING if current[c] != baseline[c]]
        problems += [p for p in (binding_problem(root), anchor_problem(root)) if p]
    return problems


def read_alert(root: Path) -> dict | None:
    try:
        data = json.loads((root / ALERT).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("problems"), list) else {"problems": ["alert_malformed"]}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"problems": ["alert_malformed"]}


def raise_alert(root: Path, problems: list[str], event: str) -> list[str]:
    """Record problems; the alert only ever grows. Returns the ones that are new."""
    existing = read_alert(root)
    known = existing["problems"] if existing else []
    new = [p for p in problems if p not in known]
    if new:
        audit.write_atomic(root / ALERT, json.dumps({
            "first_seen": (existing or {}).get("first_seen") or audit.now(),
            "last_event": event, "problems": sorted(set(known) | set(new))}, indent=2) + "\n")
        audit.append(root, event=event, decision="alert", problems=sorted(new))
    return new


def lock_reasons(root: Path) -> list[str]:
    """Why the session must stay read-only right now. Cheap: no data is hashed."""
    import config_guard
    reasons = []
    try:
        if load_baseline(root) is None:
            reasons.append("no_accepted_baseline")
        else:
            reasons += [p for p in (binding_problem(root),) if p]
    except BaselineError:
        reasons.append("baseline_invalid")
    if read_alert(root) is not None:
        reasons.append("integrity_alert")
    return reasons + [f"config:{w}" for w in config_guard.all_weaknesses(root)]


# --- hook entry point -------------------------------------------------------------

HOW_TO = ("A person must review and accept in a separate terminal, outside Claude Code: see "
          ".claude/hooks/README.md. Do not try to repair, restore or accept anything yourself; report it.")


def _tool_record(root: Path, payload: dict) -> dict:
    import guard
    tool = str(payload.get("tool_name") or "")
    inputs = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    record = {"tool": tool if re.fullmatch(r"\w{1,60}", tool) else "other", "session": guard.session_id(payload)}
    if tool in guard.SHELL_TOOLS:
        record["command"] = guard.command_label(inputs.get("command"))
    elif tool in guard.EDIT_TOOLS:
        try:
            target = guard.locate(root, inputs.get("file_path") or inputs.get("notebook_path"), payload.get("cwd"))
        except guard.Denied:
            return record
        record.update(path=target.label, category=target.category)
        if target.category == INSTRUCTIONS:
            record["ticket"] = guard.governance_ticket()
            file = root / target.rel
            record["sha256_after"] = file_sha256(file) if file.is_file() else None
    return record


_EXIT_CODE = re.compile(r"(?:Exit code|Command exited with non-zero status code) (\d{1,3})\b", re.ASCII)


def _failure_record(payload: dict) -> dict:
    """Record only a safe error class, never the raw error, its digest or the command."""
    import guard
    tool = str(payload.get("tool_name") or "")
    error = payload.get("error")
    record = {
        "tool": tool if re.fullmatch(r"\w{1,60}", tool) else "other",
        "session": guard.session_id(payload),
        "error": "other",
    }
    if isinstance(error, str):
        match = _EXIT_CODE.match(error)
        if match:
            record["error"] = f"Exit code {int(match.group(1))}"
    if isinstance(payload.get("is_interrupt"), bool):
        record["is_interrupt"] = payload["is_interrupt"]
    return record


def run_check(root: Path, event: str, payload: dict) -> int:
    if event == "post-tool":
        audit.append(root, event=event, **_tool_record(root, payload))
    elif event == "post-tool-failure":
        audit.append(root, event=event, **_failure_record(payload))
    try:
        has_baseline = load_baseline(root) is not None
        problems = find_problems(root, full_audit=event == "session-start")
    except BaselineError:
        has_baseline, problems = True, ["baseline_invalid"]
    new = raise_alert(root, problems, event) if problems else []
    standing = read_alert(root)

    if event == "session-start":
        audit.append(root, event=event, decision="alert" if standing else "ok" if has_baseline else "no_baseline")
        if standing:
            note = f"INTEGRITY ALERT ({', '.join(standing['problems'])}). The session is read-only. {HOW_TO}"
        elif not has_baseline:
            note = f"No accepted integrity baseline. The session is read-only. {HOW_TO}"
        else:
            note = "Integrity verified: protected data and governance files match the accepted baseline."
        print(json.dumps({"systemMessage": note,
                          "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": note}}))
        return 0

    if new and not (event in ("stop", "subagent-stop") and payload.get("stop_hook_active")):
        print(f"INTEGRITY ALERT ({', '.join(sorted(new))}). The session is now read-only. {HOW_TO}", file=sys.stderr)
        return 2
    if event == "stop" and (standing or not has_baseline):
        reason = ", ".join(standing["problems"]) if standing else "no accepted baseline"
        print(json.dumps({"systemMessage": f"Governance lock active: {reason}. {HOW_TO}"}))
    return 0


def read_payload() -> dict:
    payload = json.loads(sys.stdin.read() or "{}")
    if not isinstance(payload, dict):
        raise ValueError("hook input is not an object")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check integrity and raise alerts. Never accepts a baseline.")
    parser.add_argument("action", choices=["check"])
    parser.add_argument("--event", required=True, choices=[
        "session-start", "post-tool", "post-tool-failure", "stop", "subagent-stop"])
    args = parser.parse_args(argv)
    payload: dict = {}
    try:
        payload = read_payload()
        return run_check(ROOT, args.event, payload)
    except Exception as error:  # fail closed; the message must not carry a path or content
        print(f"Integrity check failed to run ({type(error).__name__}). Treat this as an alert. {HOW_TO}", file=sys.stderr)
        try:
            raise_alert(ROOT, ["check_failed"], args.event)
        except Exception:
            pass
        return 0 if payload.get("stop_hook_active") else 2


if __name__ == "__main__":
    sys.exit(main())
