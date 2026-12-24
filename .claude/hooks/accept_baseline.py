"""Accept the current state as the new integrity baseline. For a person only.

Run it in a separate terminal, outside Claude Code, after the independent check
described in README.md:

    sha256sum -c ~/.config/observation-agent/trust-anchor.sha256
    python3 -I .claude/hooks/accept_baseline.py --ticket <id> --reason "..."

It refuses to run inside a Claude Code session or without a terminal, and asks
for the ticket to be typed again. No hook, agent or test calls it on the real
project. ``--update-anchor`` is needed when settings or hooks changed, and for
the first acceptance.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import audit  # noqa: E402
import config_guard  # noqa: E402
import integrity  # noqa: E402

_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class Refused(Exception):
    pass


def require_human() -> None:
    inside = sorted(name for name in os.environ if name == "CLAUDECODE" or name.startswith("CLAUDE_CODE_"))
    if inside:
        raise Refused(f"this looks like a Claude Code session ({inside[0]} is set); use a separate terminal")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Refused("an interactive terminal is required")


def show(root: Path, current: dict, previous: dict | None) -> list[str]:
    changed = []
    print(f"{'category':<26}{'files':>7}  {'accepted':<14}{'current':<14}")
    for category in integrity.ALL_CATEGORIES:
        old = (previous or {}).get(category)
        differs = old != current[category]
        if differs:
            changed.append(category)
        print(f"{category:<26}{current[category]['files']:>7}  {old['sha256'][:12] if old else '(none)':<14}"
              f"{current[category]['sha256'][:12]:<14}{'CHANGED' if differs else 'same'}")
    return changed


def accept(root: Path, ticket: str, reason: str, update_anchor: bool, reset_audit: bool) -> None:
    require_human()
    if not _TICKET.match(ticket):
        raise Refused("the ticket may only hold letters, digits, '.', '_' and '-'")
    if not reason.strip() or len(reason) > 300 or not reason.isprintable():
        raise Refused("a reason of 1 to 300 printable characters is required")

    problem = integrity.anchor_problem(root)
    if problem and not update_anchor:
        raise Refused(f"{problem}: settings or hooks do not match the external trust anchor. "
                      "Review the change first, then use --update-anchor")
    broken = audit.verify(root)
    if broken and not reset_audit:
        raise Refused(f"the audit log fails verification ({broken}). Investigate it first; --reset-audit keeps the "
                      "broken log under another name and starts a new chain")
    weak = config_guard.all_weaknesses(root)
    if weak:
        raise Refused(f"the settings weaken the protections: {', '.join(weak)}")

    try:
        previous = integrity.load_baseline(root)
    except integrity.BaselineError as error:
        print(f"The current baseline cannot be used: {error}")
        previous = None
    current = integrity.digests(root)
    alert = integrity.read_alert(root)
    print(f"Project: {root}")
    if alert:
        print(f"Open alert: {', '.join(map(str, alert['problems']))}")
    changed = show(root, current, previous)
    print(f"External trust anchor: {problem or 'matches'}{'; it will be rewritten' if update_anchor else ''}")
    print(f"Audit log: {broken or 'chain verified'}")
    print("Protected data must never change: a CHANGED corpus, manual-csv, backups or quarantine row needs an explanation."
          if previous else "First acceptance: every row is new.")
    try:
        typed = input(f"Type the ticket id to accept ({ticket}): ")
    except EOFError:
        typed = ""
    if typed.strip() != ticket:
        raise Refused("the ticket was not confirmed; nothing was written")
    if integrity.digests(root) != current:
        raise Refused("files changed during the review; nothing was written")

    if broken:
        audit.rotate_broken(root)
    # The alert goes last: an interruption leaves the session locked.
    audit.write_atomic(root / integrity.BASELINE, json.dumps(
        {"schema_version": integrity.SCHEMA_VERSION, "accepted_at": audit.now(), "ticket": ticket,
         "categories": current}, indent=2) + "\n")
    if update_anchor:
        path = integrity.anchor_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        audit.write_atomic(path, integrity.anchor_lines(root), mode=0o600)
    audit.append(root, event="baseline_accepted", ticket=ticket, reason=reason.strip(), categories_changed=changed,
                 anchor_updated=update_anchor, audit_reset=True if broken else None,
                 integrity_sha256=integrity.file_sha256(root / integrity.BASELINE))
    (root / integrity.ALERT).unlink(missing_ok=True)
    print("Accepted. Start a new Claude Code session so every hook reads the new baseline.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Accept a new integrity baseline (human only).")
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--update-anchor", action="store_true", help="settings or hooks changed and were reviewed")
    parser.add_argument("--reset-audit", action="store_true", help="the audit log is broken and was investigated")
    args = parser.parse_args(argv)
    try:
        accept(integrity.ROOT, args.ticket, args.reason, args.update_anchor, args.reset_audit)
        return 0
    except Refused as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
