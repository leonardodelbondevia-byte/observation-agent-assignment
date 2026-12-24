"""Integrity, alerts, human acceptance and audit log of the governance hooks.

Every test works on a fictional project in a temporary directory, with a copy
of the real hooks and a temporary HOME. Nothing reads or writes the real
baseline, the real trust anchor or the real corpus. No model is called.
"""
from __future__ import annotations

import hashlib
import json
import os
import pty
import re
import select
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PYTHON = "/usr/bin/python3"
RULES = ("__init__.py", "commercial_ids.py", "corpus_paths.py", "privacy_guard.py")
GIT_VAR = "OBSERVATION_AGENT_GIT_AUTHORIZED"
GOV_VAR = "OBSERVATION_AGENT_GOVERNANCE_EDIT"
DATA = {
    "corpus": "corpus/doe-j/inbox/1.",
    "manual-csv": "data/manual/effort.csv",
    "backups": "data/cache/backups/pre-change-1/copy.csv",
    "quarantine": "data/cache/backups/quarantine-old-1/note.md",
}


class Project:
    """A fictional project that uses the real hooks."""

    def __init__(self, base: Path):
        self.root = (base / "project").resolve()
        self.home = (base / "home").resolve()
        self.home.mkdir(parents=True)
        hooks = self.root / ".claude/hooks"
        hooks.mkdir(parents=True)
        for file in (REPO / ".claude/hooks").iterdir():
            if file.is_file():
                shutil.copyfile(file, hooks / file.name)
        shutil.copyfile(REPO / ".claude/settings.json", self.root / ".claude/settings.json")
        self.write(".claude/CLAUDE.md", "# Rules\n")
        self.write(".claude/agents/reader.md", "---\nname: reader\n---\n")
        self.write(".claude/skills/observe/SKILL.md", "---\nname: observe\n---\n")
        for rel in DATA.values():
            self.write(rel, "original\n")
        self.write("corpus/roe-m/sent/2.", "second\n")
        self.write("src/observation_agent/other.py", "x = 1\n")
        self.write("docs/guide.md", "hello\n")
        self.write(".gitignore", "data/analysis/messages.jsonl\n")
        for name in RULES:
            shutil.copyfile(REPO / "src/observation_agent" / name, self.root / "src/observation_agent" / name)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def env(self, **extra: str) -> dict[str, str]:
        return {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "TMPDIR": "/tmp", **extra}

    def hook(self, script: str, *args: str, payload: dict | None = None, env: dict | None = None):
        return subprocess.run(
            [PYTHON, "-I", "-B", str(self.root / ".claude/hooks" / script), *args], cwd=self.root, text=True,
            input=json.dumps({"session_id": "abcdef12-0000", "cwd": str(self.root), **(payload or {})}),
            capture_output=True, env=self.env(**(env or {})), timeout=60)

    def guard(self, tool: str, inputs: dict, env: dict | None = None, cwd: str | None = None):
        payload = {"tool_name": tool, "tool_input": inputs, "hook_event_name": "PreToolUse"}
        if cwd:
            payload["cwd"] = cwd
        return self.hook("guard.py", payload=payload, env=env)

    def bash(self, command: str, env: dict | None = None, cwd: str | None = None):
        return self.guard("Bash", {"command": command}, env, cwd)

    def check(self, event: str, payload: dict | None = None):
        return self.hook("integrity.py", "check", "--event", event, payload=payload)

    def terminal(self, *args: str, typed: str = "T-1", env: dict | None = None) -> tuple[int, str]:
        """Run accept_baseline.py in a pseudo-terminal, as a person would."""
        master, slave = pty.openpty()
        process = subprocess.Popen([PYTHON, "-I", ".claude/hooks/accept_baseline.py", *args], cwd=self.root,
                                   stdin=slave, stdout=slave, stderr=slave, env=self.env(**(env or {})), close_fds=True)
        os.close(slave)
        output, sent, deadline = b"", False, time.monotonic() + 60
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        block = os.read(master, 65536)
                    except OSError:
                        break
                    if not block:
                        break
                    output += block
                    if not sent and b"Type the ticket id" in output:
                        os.write(master, typed.encode() + b"\n")
                        sent = True
                elif process.poll() is not None:
                    break
            return process.wait(timeout=30), output.decode()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)

    def accept(self, *extra: str, ticket: str = "T-1", **kwargs) -> tuple[int, str]:
        return self.terminal("--ticket", ticket, "--reason", "reviewed", *extra, typed=kwargs.pop("typed", ticket), **kwargs)

    def accepted(self) -> "Project":
        status, output = self.accept("--update-anchor")
        assert status == 0, output
        return self

    @property
    def anchor(self) -> Path:
        return self.home / ".config/observation-agent/trust-anchor.sha256"

    @property
    def baseline(self) -> Path:
        return self.root / ".claude/integrity.json"

    @property
    def alert(self) -> Path:
        return self.root / ".claude/state/integrity-alert.json"

    @property
    def log(self) -> Path:
        return self.root / ".claude/audit/governance.jsonl"

    def problems(self) -> list[str]:
        return json.loads(self.alert.read_text())["problems"]

    def entries(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def fresh(tmp_path) -> Project:
    return Project(tmp_path)


@pytest.fixture
def project(fresh) -> Project:
    return fresh.accepted()


# --- no baseline: fail closed -------------------------------------------------------

def test_without_a_baseline_only_reading_is_possible(fresh):
    assert fresh.bash("ls src && cat docs/guide.md | head -3").returncode == 0
    assert fresh.bash("git status --short").returncode == 0
    for command in ("touch src/new.py", "python3 -m pytest", "echo x > src/new.py", "cat a | tee src/b", "X=1 cat docs/guide.md",
                    "./cat docs/guide.md", "find src -name x -exec touch y ;", "git diff --output=src/x", "cat $(touch src/x)"):
        result = fresh.bash(command)
        assert result.returncode == 2 and "session_locked" in result.stderr, command
    result = fresh.guard("Write", {"file_path": str(fresh.root / "src/new.py"), "content": "x"})
    assert result.returncode == 2 and "no_accepted_baseline" in result.stderr


def test_missing_baseline_is_reported_and_never_created(fresh):
    result = fresh.check("session-start")
    assert result.returncode == 0
    assert "No accepted integrity baseline" in json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    for event in ("post-tool", "post-tool-failure", "stop", "subagent-stop"):
        assert fresh.check(event, {"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 0
    fresh.hook("config_guard.py")
    assert not fresh.baseline.exists() and not fresh.anchor.exists()


def test_a_malformed_baseline_locks(project):
    for text in ("", "{}", "[]", '{"schema_version": 1, "categories": {"corpus": {}}}'):
        project.baseline.write_text(text)
        result = project.guard("Write", {"file_path": str(project.root / "src/a.py"), "content": "x"})
        assert result.returncode == 2 and "baseline_invalid" in result.stderr


# --- violations in every category ---------------------------------------------------

def test_unchanged_project_is_clean(project):
    result = project.check("session-start")
    assert "Integrity verified" in result.stdout
    assert project.check("post-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode == 0
    assert project.check("stop").returncode == 0
    assert not project.alert.exists()


def _modify(project, rel):
    (project.root / rel).write_text("changed!\n")


def _delete(project, rel):
    (project.root / rel).unlink()


def _create(project, rel):
    (project.root / rel).with_name("added.txt").write_text("new\n")


def _rename(project, rel):
    (project.root / rel).rename((project.root / rel).with_name("renamed.txt"))


def _symlink(project, rel):
    path = project.root / rel
    copy = project.root / "copy.txt"
    path.rename(copy)
    path.symlink_to(copy)


TARGETS = {**DATA, "governance-anchors": ".claude/hooks/audit.py", "governance-instructions": ".claude/agents/reader.md"}


@pytest.mark.parametrize("change", [_modify, _delete, _create, _rename, _symlink])
@pytest.mark.parametrize("category", sorted(DATA) + ["governance-instructions"])
def test_every_violation_is_detected_and_locks_the_session(project, category, change):
    change(project, TARGETS[category])
    result = project.check("post-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert result.returncode == 2 and f"diverged:{category}" in result.stderr
    assert project.problems() == [f"diverged:{category}"]
    for blocked in (project.guard("Write", {"file_path": str(project.root / "src/a.py"), "content": "x"}),
                    project.guard("Edit", {"file_path": str(project.root / "src/observation_agent/other.py"),
                                           "old_string": "1", "new_string": "2"}),
                    project.bash("touch src/a.py")):
        assert blocked.returncode == 2 and "integrity_alert" in blocked.stderr
    assert project.bash("cat docs/guide.md").returncode == 0


@pytest.mark.parametrize("rel", [".claude/hooks/README.md", ".claude/settings.json"])
def test_changed_anchor_is_detected(project, rel):
    path = project.root / rel
    path.write_text(path.read_text() + "\n")
    result = project.check("post-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert result.returncode == 2
    assert project.problems() == ["diverged:governance-anchors", "trust_anchor_mismatch"]


def test_added_or_removed_hook_file_is_detected(project):
    cache = project.write(".claude/hooks/__pycache__/audit.cpython-314.pyc", "planted")
    assert project.check("stop").returncode == 2
    assert "trust_anchor_mismatch" in project.problems()
    shutil.rmtree(cache.parent)
    (project.root / ".claude/hooks/README.md").unlink()
    project.alert.unlink()
    assert project.check("stop").returncode == 2


def test_hooks_leave_no_bytecode_behind(project):
    project.bash("ls")
    project.check("post-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    project.hook("config_guard.py")
    assert not list((project.root / ".claude").rglob("__pycache__"))


@pytest.mark.parametrize("event", ["session-start", "post-tool", "post-tool-failure", "stop", "subagent-stop"])
def test_every_event_detects(project, event):
    _modify(project, DATA["corpus"])
    result = project.check(event, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert result.returncode == (0 if event == "session-start" else 2)
    assert "INTEGRITY ALERT" in result.stdout + result.stderr
    assert project.alert.exists()


def test_alert_survives_a_restored_file_and_is_not_repeated(project):
    original = (project.root / DATA["corpus"]).read_text()
    _modify(project, DATA["corpus"])
    assert project.check("stop").returncode == 2
    (project.root / DATA["corpus"]).write_text(original)
    second = project.check("stop")
    assert second.returncode == 0 and "lock active" in second.stdout
    assert project.alert.exists()
    assert project.bash("touch src/a.py").returncode == 2


def test_stop_does_not_loop(project):
    _modify(project, DATA["corpus"])
    assert project.check("stop", {"stop_hook_active": True}).returncode == 0
    assert project.alert.exists()


def test_sandbox_mount_points_are_not_a_violation(project):
    project.write(".claude/launch.json", "")
    (project.root / ".claude/commands").mkdir()
    assert project.check("stop").returncode == 0
    project.write(".claude/commands/run.md", "do something")
    assert project.check("stop").returncode == 2


def test_alert_and_output_never_name_a_protected_file(project):
    _create(project, DATA["corpus"])
    result = project.check("post-tool", {"tool_name": "Write", "tool_input": {
        "file_path": str(project.root / DATA["corpus"]), "content": "SECRET"}})
    everything = result.stdout + result.stderr + project.alert.read_text() + project.log.read_text() + project.baseline.read_text()
    for word in ("doe-j", "inbox", "added.txt", "SECRET"):
        assert word not in everything


def test_changed_privacy_rules_do_not_lock_but_are_not_executed(project):
    marker = project.root / "executed"
    rules = project.root / "src/observation_agent/privacy_guard.py"
    rules.write_text(rules.read_text() + f"\nopen({str(marker)!r}, 'w').close()\n")
    assert project.check("post-tool", {"tool_name": "Edit", "tool_input": {"file_path": str(rules)}}).returncode == 0
    assert project.guard("Write", {"file_path": str(project.root / "src/a.py"), "content": "x"}).returncode == 0
    result = project.guard("Write", {"file_path": str(project.root / "docs/a.md"), "content": "x"})
    assert result.returncode == 2 and "privacy_rules_changed" in result.stderr
    assert not marker.exists()


# --- human acceptance ---------------------------------------------------------------

def _state(project):
    return {p.name: p.read_bytes() if p.exists() else None for p in (project.baseline, project.anchor, project.alert)}


@pytest.mark.parametrize("name", ["CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID"])
def test_acceptance_refuses_inside_a_session(fresh, name):
    before = _state(fresh)
    status, output = fresh.accept("--update-anchor", env={name: "1"})
    assert status == 1 and "separate terminal" in output
    assert _state(fresh) == before


def test_acceptance_refuses_without_a_terminal(fresh):
    result = subprocess.run([PYTHON, "-I", ".claude/hooks/accept_baseline.py", "--ticket", "T-1", "--reason", "r",
                             "--update-anchor"], cwd=fresh.root, input="T-1\n", text=True, capture_output=True,
                            env=fresh.env(), timeout=60)
    assert result.returncode == 1 and "interactive terminal" in result.stderr
    assert not fresh.baseline.exists() and not fresh.anchor.exists()


@pytest.mark.parametrize("typed", ["", "T-2", "yes", "t-1"])
def test_acceptance_needs_the_exact_ticket(fresh, typed):
    before = _state(fresh)
    status, output = fresh.accept("--update-anchor", typed=typed)
    assert status == 1 and "not confirmed" in output
    assert _state(fresh) == before


@pytest.mark.parametrize("ticket,reason", [("../x", "r"), ("a b", "r"), ("T-1", " "), ("T-1", "x" * 301)])
def test_acceptance_validates_ticket_and_reason(fresh, ticket, reason):
    status, _ = fresh.terminal("--ticket", ticket, "--reason", reason, "--update-anchor", typed=ticket)
    assert status == 1 and not fresh.baseline.exists()


def test_first_acceptance_needs_the_anchor_flag(fresh):
    status, output = fresh.accept()
    assert status == 1 and "trust_anchor_missing" in output
    assert not fresh.baseline.exists()


def test_acceptance_writes_baseline_anchor_and_audit(project):
    baseline = json.loads(project.baseline.read_text())
    assert baseline["ticket"] == "T-1"
    assert baseline["categories"]["corpus"]["files"] == 2
    assert project.anchor.stat().st_mode & 0o777 == 0o600
    entry = project.entries()[-1]
    assert (entry["event"], entry["ticket"], entry["reason"], entry["anchor_updated"]) == ("baseline_accepted", "T-1", "reviewed", True)
    assert entry["integrity_sha256"] == hashlib.sha256(project.baseline.read_bytes()).hexdigest()
    listed = {line.split("  ", 1)[1] for line in project.anchor.read_text().splitlines()}
    assert ".claude/settings.json" in listed and ".claude/hooks/guard.py" in listed
    assert not any("corpus" in name for name in listed)


def _sha256sum(project):
    return subprocess.run(["sha256sum", "-c", str(project.anchor)], cwd=project.root, capture_output=True, text=True,
                          env=project.env())


def test_tampered_hook_is_caught_by_sha256sum_alone_and_not_accepted(project):
    assert _sha256sum(project).returncode == 0
    # A hook that would approve anything, itself included.
    (project.root / ".claude/hooks/integrity.py").write_text("import sys\nsys.exit(0)\n")
    result = _sha256sum(project)
    assert result.returncode == 1 and ".claude/hooks/integrity.py: FAILED" in result.stdout


def test_changed_guard_is_refused_without_the_anchor_flag(project):
    guard = project.root / ".claude/hooks/guard.py"
    guard.write_text(guard.read_text() + "\n# changed\n")
    before = _state(project)
    status, output = project.accept(ticket="T-2")
    assert status == 1 and "trust_anchor_mismatch" in output
    assert _state(project) == before
    status, output = project.accept("--update-anchor", ticket="T-2")
    assert status == 0, output
    assert _sha256sum(project).returncode == 0


def test_instruction_change_is_accepted_without_touching_the_anchor(project):
    anchor = project.anchor.read_bytes()
    _modify(project, TARGETS["governance-instructions"])
    project.check("stop")
    assert project.alert.exists()
    status, output = project.accept(ticket="T-2")
    assert status == 0, output
    assert project.anchor.read_bytes() == anchor
    assert not project.alert.exists()
    assert project.entries()[-1]["categories_changed"] == ["governance-instructions"]
    assert project.guard("Write", {"file_path": str(project.root / "src/a.py"), "content": "x"}).returncode == 0


def test_acceptance_refuses_weak_settings(fresh):
    fresh.write(".claude/settings.local.json", '{"disableAllHooks": true}')
    status, output = fresh.accept("--update-anchor")
    assert status == 1 and "hooks_disabled" in output


def test_a_baseline_written_by_anyone_else_is_not_trusted(project):
    data = json.loads(project.baseline.read_text())
    data["ticket"] = "FORGED"
    project.baseline.write_text(json.dumps(data))
    result = project.guard("Write", {"file_path": str(project.root / "src/a.py"), "content": "x"})
    assert result.returncode == 2 and "baseline_not_accepted" in result.stderr
    assert project.check("stop").returncode == 2


def test_missing_external_anchor_is_an_alert(project):
    project.anchor.unlink()
    assert project.check("stop").returncode == 2
    assert project.problems() == ["trust_anchor_missing"]


def test_only_the_human_script_mentions_a_baseline_write():
    writers = [f.name for f in (REPO / ".claude/hooks").glob("*.py")
               if re.search(r"write_atomic\([^)]*(BASELINE|anchor_path|path, integrity\.anchor_lines)", f.read_text())]
    assert writers == ["accept_baseline.py"]


# --- audit log ----------------------------------------------------------------------

def _tamper_edit(lines):
    lines[1] = lines[1].replace('"event"', '"event" ')
    entry = json.loads(lines[1])
    entry["ts"] = "2000-01-01T00:00:00Z"
    lines[1] = json.dumps(entry)
    return lines


@pytest.mark.parametrize("tamper,reason", [
    (_tamper_edit, "chain_broken"), (lambda x: x[:1] + x[2:], "chain_broken"), (lambda x: x[:-1], "log_truncated"),
    (lambda x: [x[1], x[0]] + x[2:], "chain_broken"), (lambda x: ["not json"] + x[1:], "entry_malformed"),
])
def test_tampered_audit_log_is_detected(project, tamper, reason):
    for _ in range(3):
        project.guard("Write", {"file_path": str(project.root / DATA["corpus"]), "content": "x"})
    project.log.write_text("\n".join(tamper(project.log.read_text().splitlines())) + "\n")
    result = project.check("session-start")
    assert "INTEGRITY ALERT" in result.stdout
    assert f"audit:{reason}" in project.problems()
    status, output = project.accept(ticket="T-2")
    assert status == 1 and "audit log fails" in output
    status, output = project.accept("--reset-audit", ticket="T-2")
    assert status == 0, output
    assert list(project.log.parent.glob("governance.broken-*.jsonl"))
    assert project.entries()[-1]["audit_reset"] is True
    assert "Integrity verified" in project.check("session-start").stdout


def test_deleted_audit_log_is_detected(project):
    project.log.unlink()
    project.check("session-start")
    assert "audit:log_missing" in project.problems()


def test_parallel_hooks_keep_the_chain(project):
    command = [PYTHON, "-I", "-B", str(project.root / ".claude/hooks/guard.py")]
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm corpus/x"}, "cwd": str(project.root)}).encode()
    running = [subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, env=project.env()) for _ in range(12)]
    for process in running:
        process.stdin.write(payload)
        process.stdin.close()
    assert [p.wait(timeout=60) for p in running] == [2] * 12
    assert "Integrity verified" in project.check("session-start").stdout


def test_audit_log_holds_no_content_and_no_command(project):
    project.bash("rm corpus/doe-j/inbox/1. && echo TOPSECRET-1")
    project.bash("PASSWORD=TOPSECRET-2 /opt/TOPSECRET-3/tool x > corpus/a")
    project.guard("Write", {"file_path": str(project.root / "docs/a.md"), "content": "write to jane@example.com"})
    for tool, inputs in (("Bash", {"command": "echo TOPSECRET-4"}), ("Write", {
            "file_path": str(project.root / "src/a.py"), "content": "TOPSECRET-5"})):
        project.check("post-tool", {"tool_name": tool, "tool_input": inputs, "tool_response": {"stdout": "TOPSECRET-6"}})
    text = project.log.read_text()
    assert "TOPSECRET" not in text and "doe-j" not in text and "example.com" not in text
    assert {"pre-tool", "post-tool", "baseline_accepted"} <= {e["event"] for e in project.entries()}
    assert project.entries()[-1]["path"] == "src/a.py"


def test_authorized_instruction_edit_is_audited_and_locks(project):
    path = project.root / ".claude/CLAUDE.md"
    inputs = {"file_path": str(path), "old_string": "Rules", "new_string": "Other"}
    env = {GOV_VAR: "GOV-7"}
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    assert project.guard("Edit", inputs, env=env).returncode == 0
    path.write_text(path.read_text().replace("Rules", "Other"))
    result = project.hook("integrity.py", "check", "--event", "post-tool", payload={"tool_name": "Edit", "tool_input": inputs}, env=env)
    assert result.returncode == 2 and "governance-instructions" in result.stderr
    entries = project.entries()
    allowed = next(e for e in entries if e.get("decision") == "allow")
    done = next(e for e in entries if e["event"] == "post-tool")
    assert (allowed["ticket"], allowed["path"], allowed["sha256_before"]) == ("GOV-7", ".claude/CLAUDE.md", before)
    assert (done["ticket"], done["sha256_after"]) == ("GOV-7", hashlib.sha256(path.read_bytes()).hexdigest())
    assert project.guard("Edit", inputs, env=env).returncode == 2


# --- failures of the hooks themselves -----------------------------------------------

@pytest.mark.parametrize("script,args", [("guard.py", ()), ("integrity.py", ("check", "--event", "post-tool")),
                                      ("integrity.py", ("check", "--event", "post-tool-failure")),
                                      ("config_guard.py", ())])
@pytest.mark.parametrize("text", ["", "not json", "[]"])
def test_unreadable_input_never_allows(project, script, args, text):
    result = subprocess.run([PYTHON, "-I", "-B", str(project.root / ".claude/hooks" / script), *args], input=text, text=True,
                            capture_output=True, env=project.env(), timeout=60)
    if text == "":   # no event data: nothing to allow, and nothing may crash
        assert result.returncode in (0, 2)
    else:
        assert result.returncode == 2


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "PostToolUseFailure", "ConfigChange"])
def test_a_missing_hook_script_blocks(project, event):
    """The configured command itself: any failure of the interpreter becomes a denial."""
    settings = json.loads((project.root / ".claude/settings.json").read_text())
    shutil.rmtree(project.root / ".claude/hooks")
    command = settings["hooks"][event][0]["hooks"][0]["command"]
    result = subprocess.run(["/bin/sh", "-c", command], input="{}", text=True, capture_output=True,
                            env=project.env(CLAUDE_PROJECT_DIR=str(project.root)), timeout=60)
    assert result.returncode == 2


@pytest.mark.parametrize("error,interrupt,label", [
    ("Exit code 7\n/home/doe-j/TOPSECRET jane@example.com", False, "Exit code 7"),
    ("TOPSECRET stopped in corpus/doe-j", True, "other"),
])
def test_tool_failure_is_audited_without_content(project, error, interrupt, label):
    result = project.check("post-tool-failure", {
        "tool_name": "Bash",
        "tool_input": {"command": "cat TOPSECRET"},
        "error": error,
        "is_interrupt": interrupt,
    })
    assert result.returncode == 0, result.stderr
    entry = project.entries()[-1]
    assert entry["tool"] == "Bash"
    assert (entry["event"], entry["error"], entry["is_interrupt"]) == (
        "post-tool-failure", label, interrupt
    )
    assert "error_sha256" not in entry
    assert "path" not in entry and "command" not in entry
    assert not any(word in project.log.read_text() for word in ("TOPSECRET", "doe-j", "example.com"))


@pytest.mark.parametrize("matcher,code", [
    (None, "hook_missing"),
    ("Write|Edit", "hook_matcher_narrowed"),
])
def test_weak_failure_hook_is_refused(fresh, matcher, code):
    path = fresh.root / ".claude/settings.json"
    settings = json.loads(path.read_text())
    if matcher is None:
        del settings["hooks"]["PostToolUseFailure"]
    else:
        settings["hooks"]["PostToolUseFailure"][0]["matcher"] = matcher
    path.write_text(json.dumps(settings))
    result = fresh.hook("config_guard.py")
    assert result.returncode == 2 and f"project:{code}" in result.stderr


def test_failure_that_cannot_be_audited_fails_closed(project):
    (project.root / ".claude/state/audit-head.json").write_text("broken")
    assert project.check(
        "post-tool-failure", {"tool_name": "Bash", "error": "x"}
    ).returncode == 2


FAILURE_KEYS = {"seq", "ts", "prev", "hash", "event", "tool", "session", "error", "is_interrupt"}


@pytest.mark.parametrize("fields", [{}, {"error": None}, {"error": ""}, {"error": 7}, {"error": ["Exit code 7 TOPSECRET"]},
                                    {"error": {"text": "TOPSECRET"}}, {"error": "TOPSECRET Exit code 7"}])
def test_missing_or_invalid_error_is_recorded_as_other(project, fields):
    assert project.check("post-tool-failure", {"tool_name": "Bash", **fields}).returncode == 0
    entry = project.entries()[-1]
    assert entry["event"] == "post-tool-failure" and entry["error"] == "other"
    assert set(entry) <= FAILURE_KEYS and "is_interrupt" not in entry
    assert "TOPSECRET" not in project.log.read_text()


@pytest.mark.parametrize("value", [None, "true", "TOPSECRET", 1, 0, [True], {"a": True}])
def test_invalid_is_interrupt_is_not_recorded(project, value):
    payload = {"tool_name": "Bash", "error": "Exit code 1", "is_interrupt": value}
    assert project.check("post-tool-failure", payload).returncode == 0
    entry = project.entries()[-1]
    assert entry["error"] == "Exit code 1" and "is_interrupt" not in entry
    assert "TOPSECRET" not in project.log.read_text()


@pytest.mark.parametrize("tool,recorded", [("Monitor", "Monitor"), ("cat /home/doe-j/TOPSECRET", "other")])
def test_failure_record_is_safe_and_keeps_the_chain(project, tool, recorded):
    assert project.check("post-tool-failure", {
        "tool_name": tool, "tool_input": {"command": "cat corpus/doe-j/TOPSECRET"},
        "error": "Exit code 3\ncat: corpus/doe-j/TOPSECRET: jane@example.com", "is_interrupt": False}).returncode == 0
    entry = project.entries()[-1]
    assert (entry["tool"], entry["error"], entry["is_interrupt"]) == (recorded, "Exit code 3", False)
    assert set(entry) <= FAILURE_KEYS
    assert not any(word in project.log.read_text() for word in ("TOPSECRET", "doe-j", "example.com", "error_sha256"))
    assert "Integrity verified" in project.check("session-start").stdout


# --- structure of the required hooks ------------------------------------------------

EVENTS = ("SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop", "ConfigChange")
TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "Monitor")


def _refused(project, change, code):
    path = project.root / ".claude/settings.json"
    settings = json.loads(path.read_text())
    change(settings["hooks"])
    path.write_text(json.dumps(settings))
    result = project.hook("config_guard.py")
    assert result.returncode == 2 and f"config:project:{code}" in result.stderr
    assert f"config:project:{code}" in project.bash("touch src/a.py").stderr


def test_the_current_settings_are_accepted(fresh):
    result = fresh.hook("config_guard.py")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("fake", [
    lambda c: f"echo {c}", lambda c: f"true # {c}", lambda c: f"{c} || true", lambda c: f"{c} &",
    lambda c: c.replace("/usr/bin/python3", "/bin/true"), lambda c: c.replace("$CLAUDE_PROJECT_DIR", "/opt/x"),
], ids=["echo", "comment", "or-true", "background", "other-program", "other-folder"])
def test_command_that_only_mentions_the_script_is_refused(fresh, event, fake):
    def change(hooks):
        hook = hooks[event][0]["hooks"][0]
        hook["command"] = fake(hook["command"])
    _refused(fresh, change, "hook_invalid")


@pytest.mark.parametrize("event,old,new", [
    ("PostToolUseFailure", "post-tool-failure", "post-tool"), ("PostToolUse", "post-tool", "stop"),
    *((event, " || exit 2", new) for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "ConfigChange")
      for new in ("", " || exit 0", " || exit 1"))])
def test_wrong_event_or_unhandled_failure_is_refused(fresh, event, old, new):
    def change(hooks):
        hook = hooks[event][0]["hooks"][0]
        assert old in hook["command"]
        hook["command"] = hook["command"].replace(old, new)
    _refused(fresh, change, "hook_invalid")


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("extra", [{"if": "Bash(git *)"}, {"async": True}, {"asyncRewake": True}, {"timeout": 1},
                                   {"type": "prompt"}], ids=lambda e: next(iter(e)))
def test_conditional_or_asynchronous_hook_is_refused(fresh, event, extra):
    _refused(fresh, lambda hooks: hooks[event][0]["hooks"][0].update(extra), "hook_invalid")


def test_condition_on_the_group_is_refused(fresh):
    _refused(fresh, lambda hooks: hooks["PostToolUseFailure"][0].update({"if": "Bash(git *)"}), "hook_invalid")


@pytest.mark.parametrize("event,matcher", [
    *((event, "|".join(t for t in TOOLS + ("EnterWorktree", "ExitWorktree") if t != missing))
      for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure") for missing in TOOLS),
    ("PreToolUse", "|".join(TOOLS)),
    ("PostToolUseFailure", f"zz(|{'|'.join(TOOLS)}|)zz"),
    ("PostToolUseFailure", None), ("PostToolUseFailure", list(TOOLS)),
    ("SessionStart", "startup"), ("ConfigChange", "user_settings"), ("SubagentStop", "Explore"),
])
def test_incomplete_matcher_is_refused(fresh, event, matcher):
    _refused(fresh, lambda hooks: hooks[event][0].update(matcher=matcher), "hook_matcher_narrowed")


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("same_group", [True, False], ids=["same-group", "own-group"])
@pytest.mark.parametrize("extra", [{"command": "/opt/tool"}, {"if": "Bash(git *)"}, {"async": True}, {}], ids=["unknown", "if", "async", "copy"])
def test_additional_hook_is_refused(fresh, event, same_group, extra):
    def change(hooks):
        hook = {**hooks[event][0]["hooks"][0], **extra}
        if same_group:
            hooks[event][0]["hooks"].insert(0, hook)
        else:
            hooks[event].insert(0, {"hooks": [hook]})
    _refused(fresh, change, "hook_extra")


def test_hook_on_another_event_is_refused(fresh):
    hook = {"type": "command", "command": "/opt/tool"}
    _refused(fresh, lambda hooks: hooks.update(UserPromptSubmit=[{"hooks": [hook]}]), "hook_extra")


@pytest.mark.parametrize("groups,code", [
    ("x", "hook_invalid"), ([None], "hook_invalid"), ([{"hooks": "x"}], "hook_invalid"), ([{"hooks": [None]}], "hook_invalid"),
    ([], "hook_missing"), ([{"hooks": []}], "hook_missing")])
def test_malformed_event_is_refused(fresh, groups, code):
    _refused(fresh, lambda hooks: hooks.update(Stop=groups), code)


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("first", [True, False], ids=["before", "after"])
@pytest.mark.parametrize("empty", [{"hooks": []}, {"matcher": "", "hooks": []}, {}], ids=["no-hooks", "matcher-only", "no-keys"])
def test_additional_empty_group_is_refused(fresh, event, first, empty):
    _refused(fresh, lambda hooks: hooks[event].insert(0 if first else 1, empty), "hook_extra")


@pytest.mark.parametrize("event", EVENTS)
def test_several_valid_groups_are_refused(fresh, event):
    _refused(fresh, lambda hooks: hooks[event].append(dict(hooks[event][0])), "hook_extra")


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "PostToolUseFailure"])
def test_matcher_split_over_groups_is_refused(fresh, event):
    def change(hooks):
        group, = hooks[event]
        names = group["matcher"].split("|")
        hooks[event] = [{**group, "matcher": "|".join(part)} for part in (names[:3], names[3:])]
    _refused(fresh, change, "hook_extra")
