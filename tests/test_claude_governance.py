"""Structure of the real .claude/ directory. Reads files only; no model, no hook run."""
from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CLAUDE = REPO / ".claude"
HOOKS = {"accept_baseline.py", "audit.py", "config_guard.py", "guard.py", "integrity.py", "pii_scan.py", "README.md"}
AGENTS = {"artifact-drafter", "batch-observer", "privacy-reviewer", "process-synthesizer"}
AUTHORED = sorted([CLAUDE / "CLAUDE.md", CLAUDE / "settings.json", CLAUDE / "skills/observe/SKILL.md",
                   *(CLAUDE / "hooks" / name for name in HOOKS), *(CLAUDE / "agents" / f"{name}.md" for name in AGENTS),
                   *(REPO / "tests").glob("test_claude_*.py")])


@pytest.fixture(scope="module")
def settings() -> dict:
    return json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))


def commands(settings, event):
    return [(group.get("matcher"), hook) for group in settings["hooks"][event] for hook in group["hooks"]]


def test_expected_files_and_nothing_else_in_hooks():
    assert {p.name for p in (CLAUDE / "hooks").iterdir()} == HOOKS
    assert {p.stem for p in (CLAUDE / "agents").glob("*.md")} == AGENTS
    for name in ("state", "audit"):
        assert (CLAUDE / name / ".gitkeep").is_file()


def test_sandbox_is_strict(settings):
    sandbox = settings["sandbox"]
    assert (sandbox["enabled"], sandbox["failIfUnavailable"], sandbox["allowUnsandboxedCommands"]) == (True, True, False)
    assert set(sandbox["filesystem"]["denyWrite"]) == {"./corpus", "./data/manual", "./data/cache/backups", "./.claude"}
    assert set(sandbox) == {"enabled", "failIfUnavailable", "allowUnsandboxedCommands", "filesystem"}
    assert set(sandbox["filesystem"]) == {"denyWrite"}


def test_deny_rules_cover_the_data_and_not_what_a_variable_can_release(settings):
    deny = settings["permissions"]["deny"]
    assert set(deny) == {"Edit(/corpus/**)", "Edit(/data/manual/**)", "Edit(/data/cache/backups/**)"}
    assert not any(re.search(r"git|\.claude|Bash", rule) for rule in deny)
    assert "allow" not in settings["permissions"] and "env" not in settings and "disableAllHooks" not in settings


def test_every_event_runs_an_existing_script(settings):
    assert set(settings["hooks"]) == {"SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop", "ConfigChange"}
    expected = {"PreToolUse": "guard.py", "ConfigChange": "config_guard.py"}
    for event in settings["hooks"]:
        for _, hook in commands(settings, event):
            words = shlex.split(hook["command"])
            assert hook["type"] == "command" and words[:3] == ["/usr/bin/python3", "-I", "-B"]
            script = words[3].removeprefix("$CLAUDE_PROJECT_DIR/")
            assert script == f".claude/hooks/{expected.get(event, 'integrity.py')}" and (REPO / script).is_file()
            assert "accept_baseline" not in hook["command"]


def test_events_that_can_block_turn_a_crash_into_a_block(settings):
    for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "ConfigChange"):
        assert all(hook["command"].endswith("|| exit 2") for _, hook in commands(settings, event))


def test_write_tools_are_matched_before_and_after(settings):
    tools = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "Monitor"}
    for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        (matcher, _), = commands(settings, event)
        assert tools <= set(matcher.split("|"))


def frontmatter(path: Path) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n(.+)", path.read_text(encoding="utf-8"), re.DOTALL)
    assert match and match.group(2).strip()
    return dict(line.split(": ", 1) for line in match.group(1).splitlines())


@pytest.mark.parametrize("name", sorted(AGENTS))
def test_agents_only_read(name):
    data = frontmatter(CLAUDE / f"agents/{name}.md")
    assert data["name"] == name and len(data["description"]) > 40
    assert set(data["tools"].split(", ")) <= {"Read", "Grep", "Glob"}


def test_observe_skill():
    data = frontmatter(CLAUDE / "skills/observe/SKILL.md")
    assert data["name"] == "observe" and data["disable-model-invocation"] == "true"
    assert (CLAUDE / "skills/observe/SKILL.md").read_text().count("not active yet") >= 3


@pytest.mark.parametrize("path", AUTHORED, ids=lambda p: p.name)
def test_authored_files_are_ascii(path):
    path.read_text(encoding="utf-8").encode("ascii")


def test_no_authorization_is_enabled_in_the_project():
    for path in (CLAUDE / "settings.json", CLAUDE / "settings.local.json"):
        if path.is_file():
            assert "OBSERVATION_AGENT_" not in path.read_text(encoding="utf-8")


def test_documentation_covers_every_hook_and_the_manual_acceptance():
    text = (CLAUDE / "hooks/README.md").read_text(encoding="utf-8")
    assert all(name in text for name in HOOKS - {"README.md"})
    for phrase in ("sha256sum -c ~/.config/observation-agent/trust-anchor.sha256", "separate terminal", "--update-anchor", "Known limits"):
        assert phrase in text


def test_git_ignores_local_audit_records_but_keeps_the_folders(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    shutil.copyfile(REPO / ".gitignore", tmp_path / ".gitignore")
    for rel, ignored in ((".claude/audit/governance.jsonl", True), (".claude/state/audit-head.json", True),
                         (".claude/state/integrity-alert.json", True), (".claude/state/audit.lock", True),
                         (".claude/audit/.gitkeep", False), (".claude/state/.gitkeep", False),
                         (".claude/settings.json", False), (".claude/hooks/guard.py", False)):
        result = subprocess.run(["git", "check-ignore", "-q", rel], cwd=tmp_path)
        assert result.returncode == (0 if ignored else 1), rel
