"""ConfigChange hook: refuse settings that weaken the protections.

``all_weaknesses`` is also called on every guarded tool call and integrity
check, so a weak settings file locks the session even if no ConfigChange event
was delivered. Results are short codes: no value from a settings file is shown.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import audit  # noqa: E402
import integrity  # noqa: E402

AUTH_VARS = ("OBSERVATION_AGENT_GIT_AUTHORIZED", "OBSERVATION_AGENT_GOVERNANCE_EDIT")
_ENV_CONTROL = re.compile(r"^(HOME|PATH|SHELL|BASH_ENV|ENV|CLAUDE_CONFIG_DIR|CLAUDE_PROJECT_DIR|PYTHON.*|LD_.*|GIT_.*)$")
DENY_WRITE = ("./corpus", "./data/manual", "./data/cache/backups", "./.claude")
DENY_RULES = ("Edit(/corpus/**)", "Edit(/data/manual/**)", "Edit(/data/cache/backups/**)")
GUARDED_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "Monitor")
WORKTREE_TOOLS = ("EnterWorktree", "ExitWorktree")
_RUN = '/usr/bin/python3 -I -B "$CLAUDE_PROJECT_DIR/.claude/hooks/'
# Event: (exact command, tools its matcher must list). The command is compared
# as a whole: a text that only mentions the script, another event or a missing
# "|| exit 2" is refused.
REQUIRED_HOOKS = {
    "SessionStart": (_RUN + 'integrity.py" check --event session-start', ()),
    "PreToolUse": (_RUN + 'guard.py" || exit 2', GUARDED_TOOLS + WORKTREE_TOOLS),
    "PostToolUse": (_RUN + 'integrity.py" check --event post-tool || exit 2', GUARDED_TOOLS),
    "PostToolUseFailure": (_RUN + 'integrity.py" check --event post-tool-failure || exit 2', GUARDED_TOOLS),
    "Stop": (_RUN + 'integrity.py" check --event stop', ()),
    "SubagentStop": (_RUN + 'integrity.py" check --event subagent-stop', ()),
    "ConfigChange": (_RUN + 'config_guard.py" || exit 2', ()),
}
_PROTECTED = re.compile(r"corpus|data/manual|data/cache|\.claude|\.git\b")
_BROAD_BASH = re.compile(r"^Bash(\(\s*(\*|:\*|git(\s+|:)(?!status|diff|log|show).*)\s*\))?$")


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def common_weaknesses(settings: dict) -> list[str]:
    """What no settings file may do, whichever file it is."""
    found = []
    if settings.get("disableAllHooks"):
        found.append("hooks_disabled")
    sandbox = _dict(settings.get("sandbox"))
    if "sandbox" in settings and not isinstance(settings["sandbox"], dict):
        found.append("sandbox_malformed")
    if sandbox.get("enabled", True) is not True:
        found.append("sandbox_disabled")
    if sandbox.get("failIfUnavailable", True) is not True:
        found.append("sandbox_may_be_skipped")
    if sandbox.get("allowUnsandboxedCommands", False) is not False:
        found.append("unsandboxed_commands_allowed")
    if sandbox.get("autoAllowBashIfSandboxed", False) is not False:
        found.append("bash_auto_allowed")
    if (sandbox.get("excludedCommands") or sandbox.get("enableWeakerNestedSandbox")
            or sandbox.get("allowNestedUserNamespaces")):
        found.append("sandbox_exclusions")
    filesystem = _dict(sandbox.get("filesystem"))
    if filesystem.get("disabled") or filesystem.get("allowWrite"):
        found.append("sandbox_writes_widened")
    network = _dict(sandbox.get("network"))
    if any(network.get(k) for k in ("allowedDomains", "allowUnixSockets", "allowAllUnixSockets")):
        found.append("sandbox_network_widened")
    env = _dict(settings.get("env"))
    if any(name in env for name in AUTH_VARS):
        found.append("authorization_in_settings")
    if any(_ENV_CONTROL.match(str(name)) for name in env):
        found.append("environment_override")
    permissions = _dict(settings.get("permissions"))
    if permissions.get("defaultMode") == "bypassPermissions":
        found.append("bypass_permissions")
    if any(_PROTECTED.search(str(r)) and str(r).startswith(("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"))
           or _BROAD_BASH.match(str(r).strip()) for r in _list(permissions.get("allow"))):
        found.append("protected_path_allowed")
    return found


def _matcher_covers(matcher, tools: tuple[str, ...]) -> bool:
    """Plain tool names only: inside a regular expression a listed name may never match."""
    if not tools:
        return matcher in (None, "", "*")
    return (isinstance(matcher, str) and re.fullmatch(r"\w+(\|\w+)*", matcher) is not None
            and set(tools) <= set(matcher.split("|")))


def _event_problem(groups, command: str, tools: tuple[str, ...]) -> str | None:
    """None if the event has exactly one group with exactly the required hook, otherwise a code.

    No other key is accepted: "if", "async", "timeout" and the like can skip the
    hook or drop its failure.
    """
    if not groups:
        return "hook_missing"
    if not isinstance(groups, list):
        return "hook_invalid"
    if len(groups) != 1:   # an extra group is refused even when it is empty
        return "hook_extra"
    group = groups[0]
    if (not isinstance(group, dict) or not set(group) <= {"matcher", "hooks"}
            or not isinstance(group.get("hooks"), list)):
        return "hook_invalid"
    required = {"type": "command", "command": command}
    hooks = group["hooks"]
    if not hooks:
        return "hook_missing"
    if required not in hooks:
        return "hook_invalid"
    if len(hooks) != 1:
        return "hook_extra"
    return None if _matcher_covers(group.get("matcher"), tools) else "hook_matcher_narrowed"


def _hook_problems(settings: dict) -> list[str]:
    """Every required hook is there, and no hook is there that is not required."""
    hooks = _dict(settings.get("hooks"))
    found = {_event_problem(hooks.get(event), *required) for event, required in REQUIRED_HOOKS.items()}
    if set(hooks) - set(REQUIRED_HOOKS):
        found.add("hook_extra")
    return sorted(found - {None})


def project_weaknesses(settings: dict) -> list[str]:
    """What the project settings must also state explicitly."""
    found = common_weaknesses(settings)
    sandbox = _dict(settings.get("sandbox"))
    if (sandbox.get("enabled"), sandbox.get("failIfUnavailable"), sandbox.get("allowUnsandboxedCommands")) != (True, True, False):
        found.append("sandbox_not_strict")
    if not set(DENY_WRITE) <= set(map(str, _list(_dict(sandbox.get("filesystem")).get("denyWrite")))):
        found.append("sandbox_paths_missing")
    if not set(DENY_RULES) <= set(map(str, _list(_dict(settings.get("permissions")).get("deny")))):
        found.append("deny_rules_missing")
    found += _hook_problems(settings)
    return found


def _load(path: Path) -> dict | None:
    """Settings of one file; None if absent or empty (a sandbox mount point)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    if not text.strip():
        return None
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("settings are not an object")
    return data


def user_settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")) / "settings.json"


def all_weaknesses(root: Path) -> list[str]:
    found = []
    for scope, path in (("project", root / ".claude/settings.json"), ("local", root / ".claude/settings.local.json"),
                        ("user", user_settings_path())):
        try:
            settings = _load(path)
        except (OSError, ValueError):
            found.append(f"{scope}:unreadable")
            continue
        if scope == "project":
            codes = ["settings_missing"] if settings is None else project_weaknesses(settings)
        else:
            codes = common_weaknesses(settings or {})
            if (settings or {}).get("hooks"):
                codes.append("hooks_overridden")
        found += [f"{scope}:{code}" for code in codes]
    return found


def run(root: Path) -> int:
    problems = [f"config:{w}" for w in all_weaknesses(root)]
    try:
        baseline = integrity.load_baseline(root)
        if baseline is not None:
            current = integrity._aggregate(root, integrity.anchor_files(root))
            if current != baseline[integrity.ANCHORS]:
                problems.append(f"diverged:{integrity.ANCHORS}")
    except integrity.BaselineError:
        problems.append("baseline_invalid")
    if not problems:
        audit.append(root, event="config-change", decision="ok")
        return 0
    audit.append(root, event="config-change", decision="deny", problems=sorted(problems))
    integrity.raise_alert(root, problems, "config-change")
    print(f"Configuration change refused ({', '.join(sorted(problems))}). {integrity.HOW_TO}", file=sys.stderr)
    return 2


def main() -> int:
    try:
        integrity.read_payload()
        return run(integrity.ROOT)
    except Exception as error:
        print(f"Configuration guard failed to run ({type(error).__name__}); the change is refused.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
