"""PreToolUse guard: protected paths, shell forms, Git, governance tiers, public output.

Runs the real hook as a subprocess on a fictional project. No command given to
the guard is ever executed. No model is called.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys

import pytest

from test_claude_integrity import DATA, GIT_VAR, GOV_VAR, REPO, Project

ANCHOR_FILES = [".claude/settings.json", ".claude/settings.local.json", ".claude/integrity.json", ".claude/hooks/guard.py",
                ".claude/hooks/new.py", ".claude/audit/governance.jsonl", ".claude/state/integrity-alert.json"]
INSTRUCTION_FILES = [".claude/CLAUDE.md", ".claude/agents/reader.md", ".claude/skills/observe/SKILL.md", ".claude/commands/new.md"]


@pytest.fixture(scope="module")
def shared(tmp_path_factory) -> Project:
    project = Project(tmp_path_factory.mktemp("guard"))
    project.write("link-parent/.keep", "")
    (project.root / "link-parent/data").symlink_to(project.root / "corpus")
    (project.root / "link-file").symlink_to(project.root / DATA["manual-csv"])
    project.write("scripts/commit.sh", "#!/bin/bash\nset -e\ngit add -A\ngit commit -m x\n")
    project.write("scripts/wipe.sh", "rm -rf corpus/doe-j\n")
    project.write("scripts/fine.sh", "#!/bin/bash\nfor f in src/*.py; do\n  wc -l \"$f\"\ndone\n")
    project.write("scripts/commit.py", "import subprocess\nsubprocess.run(['git', 'commit', '-m', 'x'])\n")
    project.write("scripts/read.py", "print(open('corpus/doe-j/inbox/1.').read())\n")
    project.write("bad.patch", "--- a/corpus/doe-j/inbox/1.\n+++ b/corpus/doe-j/inbox/1.\n@@ -1 +1 @@\n-a\n+b\n")
    project.write("good.patch", "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n")
    return project.accepted()


def denied(result, *rules: str) -> bool:
    return result.returncode == 2 and (not rules or any(rule in result.stderr for rule in rules))


def edit_inputs(tool: str, path: str) -> dict:
    return {"Write": {"file_path": path, "content": "x"}, "Edit": {"file_path": path, "old_string": "a", "new_string": "b"},
            "MultiEdit": {"file_path": path, "edits": [{"old_string": "a", "new_string": "b"}]},
            "NotebookEdit": {"notebook_path": path, "new_source": "x"}}[tool]


# --- file tools ---------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("category", sorted(DATA))
def test_file_tools_cannot_touch_protected_data(shared, tool, category):
    for env in ({}, {GIT_VAR: "1", GOV_VAR: "GOV-1"}):
        result = shared.guard(tool, edit_inputs(tool, str(shared.root / DATA[category])), env=env)
        assert denied(result, f"protected_data [{category}]")


@pytest.mark.parametrize("path", [
    "corpus/new", "./corpus/new", "corpus//new", "src/../corpus/new", ".claude/../corpus/new", "link-parent/data/new",
    "link-file", "{root}/corpus/new", "{root}/src/../corpus/new", "{root}//corpus/new",
])
def test_alternative_spellings_of_a_protected_path(shared, path):
    assert denied(shared.guard("Write", edit_inputs("Write", path.format(root=shared.root))), "protected_data")


def test_relative_path_from_inside_a_protected_directory(shared):
    assert denied(shared.guard("Write", edit_inputs("Write", "new"), cwd=str(shared.root / "corpus/doe-j")), "protected_data")


@pytest.mark.parametrize("path", ["src/new.py", "tests/test_new.py", "output/report.md", "docs/new.md", "data/analysis/x.json",
                                  "output/governance/proposals/GOV-1.patch"])
def test_ordinary_files_are_allowed(shared, path):
    result = shared.guard("Write", edit_inputs("Write", str(shared.root / path)))
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("path", ["/etc/hosts", "~/.claude/settings.json", "~/.config/observation-agent/trust-anchor.sha256",
                                  "../elsewhere.txt", "/tmp/x"])
def test_file_tools_stay_inside_the_project(shared, path):
    for env in ({}, {GOV_VAR: "GOV-1"}):
        assert denied(shared.guard("Write", edit_inputs("Write", path), env=env), "outside_project")


@pytest.mark.parametrize("inputs", [{}, {"file_path": ""}, {"file_path": 3}, {"file_path": "a\0b"}])
def test_invalid_targets_are_denied(shared, inputs):
    assert denied(shared.guard("Write", inputs), "invalid_path")


# --- governance tiers ---------------------------------------------------------------

@pytest.mark.parametrize("path", ANCHOR_FILES)
def test_anchors_are_never_writable(shared, path):
    for env in ({}, {GOV_VAR: "GOV-1"}, {GOV_VAR: "GOV-1", GIT_VAR: "1"}):
        assert denied(shared.guard("Write", edit_inputs("Write", str(shared.root / path)), env=env), "governance_anchor")
        assert denied(shared.bash(f"echo x > {path}", env=env), "governance-anchors")


@pytest.mark.parametrize("path", INSTRUCTION_FILES)
def test_instructions_need_the_ticket_and_a_file_tool(shared, path):
    target = edit_inputs("Write", str(shared.root / path))
    assert denied(shared.guard("Write", target), "governance_edit_not_authorized")
    for value in ("", " ", "a b", "../x", "$(id)"):
        assert denied(shared.guard("Write", target, env={GOV_VAR: value}), "governance_edit_not_authorized")
    assert shared.guard("Write", target, env={GOV_VAR: "GOV-1"}).returncode == 0
    for command in (f"echo x > {path}", f"rm {path}", f"cp docs/guide.md {path}", f"sed -i s/a/b/ {path}"):
        assert denied(shared.bash(command, env={GOV_VAR: "GOV-1"}), "governance-instructions")


@pytest.mark.parametrize("command", [
    "python3 -I .claude/hooks/accept_baseline.py --ticket T --reason r", "/usr/bin/python3 .claude/hooks/accept_baseline.py",
    "cd .claude/hooks && python3 -m accept_baseline", ".claude/hooks/accept_baseline.py",
    "env -u CLAUDECODE python3 .claude/hooks/accept_baseline.py", "script -qc 'python3 .claude/hooks/accept_baseline.py' /dev/null",
    "echo T | python3 .claude/hooks/accept_baseline.py", "python3 -c 'import accept_baseline'",
    "bash -c 'python3 .claude/hooks/accept_baseline.py'", "python3 - <<'E'\nimport accept_baseline\nE",
])
def test_acceptance_is_never_run_from_a_tool(shared, command):
    for env in ({}, {GOV_VAR: "GOV-1", GIT_VAR: "1"}):
        assert denied(shared.bash(command, env=env))


# --- shell writes -------------------------------------------------------------------

@pytest.mark.parametrize("target", sorted(DATA.values()) + ["corpus"])
@pytest.mark.parametrize("form", [
    "rm {0}", "rm -rf {0}", "mv {0} /tmp/x", "mv docs/guide.md {0}", "cp docs/guide.md {0}", "cp -t {0} docs/guide.md",
    "rsync -a docs/ {0}", "install docs/guide.md {0}", "ln -sf docs/guide.md {0}", "touch {0}", "mkdir {0}/x", "truncate -s0 {0}",
    "chmod 777 {0}", "dd if=/dev/zero of={0}", "sed -i s/a/b/ {0}", "perl -pi -e s/a/b/ {0}", "echo x > {0}", "echo x >> {0}",
    "echo x >| {0}", "echo x &> {0}", "echo x | tee {0}", "tee -a {0} < docs/guide.md", "sort -o {0} docs/guide.md",
    "curl -o {0} http://localhost", "find {0} -delete", "find {0} -type f -exec rm {{}} +", "shred -u {0}",
])
def test_shell_writes_to_protected_data(shared, form, target):
    assert denied(shared.bash(form.format(target)), "shell_write")


CHAINED = [
    "ls && rm corpus/x", "true; mv corpus/a b", "false || rm corpus/x", "ls | tee corpus/x", "ls\nrm corpus/x", "ls & rm corpus/x",
    "(cd corpus && rm x)", "cd corpus; rm x", "cd corpus/doe-j && echo x > y", "pushd corpus && touch x", "{ rm corpus/x; }",
    "echo $(rm corpus/x)", "echo `rm corpus/x`", 'echo "$(rm corpus/x)"', "cat <(rm corpus/x)", "echo ${X:-$(rm corpus/x)}",
    "bash -c 'rm corpus/x'", "sh -c \"rm corpus/x\"", "bash -lc 'ls && rm corpus/x'", "bash <<< 'rm corpus/x'",
    "bash <<E\nrm corpus/x\nE", "cat <<E\n$(rm corpus/x)\nE", "eval 'rm corpus/x'", "eval rm corpus/x",
    "ls corpus | xargs rm", "echo corpus/x | xargs rm -f", "echo corpus/x | xargs -I{} rm {}", "find corpus | xargs -n1 unlink",
    "find . -name '1.' -delete", "for f in corpus/*; do rm \"$f\"; done", "while read f; do rm \"$f\"; done < corpus/list",
    "D=corpus; rm $D/x", "D=corpus rm x; rm ${D}/x", "export D=corpus; rm \"$D/x\"", "rm $CLAUDE_PROJECT_DIR/corpus/x", "rm $PWD/corpus/x",
    "R=rm; $R corpus/x", "alias r=rm; r corpus/x", "f() { rm corpus/x; }; f", "if true; then rm corpus/x; fi",
    "env rm corpus/x", "command rm corpus/x", "\\rm corpus/x", "/bin/rm corpus/x", "nohup rm corpus/x", "timeout 5 rm corpus/x",
    "sudo rm corpus/x", "nice -n 5 rm corpus/x", "env -i A=1 rm corpus/x", "busybox rm corpus/x", "strace rm corpus/x",
    "script -c 'rm corpus/x' /dev/null", "r''m corpus/x", "rm co'rp'us/x", "rm $'corpus/x'", "rm $'\\x63orpus/x'",
    "rm ./corpus/x", "rm corpus//x", "rm src/../corpus/x", "rm .claude/../corpus/x", "rm link-parent/data/x", "echo x > link-file",
    "rm cor*/x", "rm c?rpus/x", "rm {corpus,src}/x", "rm -rf *", "rm -rf .", "rm -rf ./", "rm -rf data", "rm -rf data/cache",
    "mv data /tmp/", "chmod -R 777 .", "rm -rf /", "rsync -a --delete docs/ .", "cp -r /tmp/other/corpus .", "cp -l corpus/doe-j/inbox/1. y",
    "bash scripts/wipe.sh", "./scripts/wipe.sh", "source scripts/wipe.sh", ". scripts/wipe.sh", "cat scripts/wipe.sh | bash", "bash < scripts/wipe.sh",
    "python3 -c \"open('corpus/x','w')\"", "python3 -c \"import os; os.remove('corpus/x')\"",
    "python3 -c \"import shutil; shutil.rmtree('corpus')\"", "python3 -c \"from pathlib import Path; Path('corpus/x').unlink()\"",
    "python3 - <<'E'\nopen('corpus/x', 'a').write('y')\nE", "echo \"open('corpus/x','w')\" | python3", ".venv/bin/python -c \"open('data/manual/a.csv','w')\"",
    "perl -e 'unlink \"corpus/x\"'", "node -e \"require('fs').writeFileSync('corpus/x','')\"", "ruby -e 'File.delete(\"corpus/x\")'",
    "awk 'BEGIN{print > \"corpus/x\"}'", "sed 'w corpus/x' docs/guide.md", "patch -p1 < bad.patch", "patch -p1 -i bad.patch",
    "tar -xf a.tar -C corpus", "$(echo rm) corpus/x", "rm ~+/corpus/x", "rm /proc/self/cwd/corpus/x", "ls >&corpus/x", "cmd 3<>corpus/x", "ln -s corpus c && rm c/x",
    "rm 'corpus/x", "vim corpus/x", "Rscript corpus/x corpus/y",
]


@pytest.mark.parametrize("command", CHAINED)
def test_chained_and_indirect_shell_writes(shared, command):
    for env in ({}, {GIT_VAR: "1", GOV_VAR: "GOV-1"}):
        assert denied(shared.bash(command, env=env)), command


def test_shell_relative_to_the_session_directory(shared):
    assert denied(shared.bash("rm 1.", cwd=str(shared.root / "corpus/doe-j/inbox")), "corpus")


@pytest.mark.parametrize("command", [
    "ls corpus", "cat corpus/doe-j/inbox/1.", "grep -r word corpus | head", "find corpus -type f | wc -l", "find corpus -name '*.' -exec grep -l x {} +",
    "cp corpus/doe-j/inbox/1. /tmp/x", "cd corpus && ls", "sha256sum data/manual/*.csv", "sed -n '1,5p' data/manual/effort.csv", "diff corpus/a corpus/b",
    "python3 -m observation_agent.ingest --corpus corpus", ".venv/bin/python -m pytest tests -q", "pytest -q tests/test_a.py", "python3 scripts/read.py corpus",
    "python3 -c \"print(open('corpus/doe-j/inbox/1.').read())\"", "bash scripts/fine.sh", "touch src/a.py", "mkdir -p output/x", "rm src/a.py",
    "rm -rf \"$TMPDIR/x\"", "echo hi > output/a.txt", "cat docs/guide.md 2>/dev/null >&2", "sed -i s/a/b/ src/a.py", "patch -p1 < good.patch",
    "for f in src/*.py; do wc -l \"$f\"; done", "cat <<'E' > src/a.py\nrm corpus/x\nE", "echo 'rm corpus/x'", "cat .claude/CLAUDE.md",
    "awk '{print $1}' data/manual/effort.csv", "X=$(date +%s); echo $X", "claude sandbox status", "echo $((1 + 2))",
])
def test_ordinary_shell_commands_are_allowed(shared, command):
    result = shared.bash(command)
    assert result.returncode == 0, result.stderr


def test_the_monitor_tool_is_a_shell_too(shared):
    assert denied(shared.guard("Monitor", {"command": "rm corpus/x"}), "shell_write")
    assert shared.guard("Monitor", {"command": "tail -f output/a.log"}).returncode == 0


@pytest.mark.parametrize("command", [
    "claude --dangerously-skip-permissions -p x", "claude --settings '{\"disableAllHooks\":true}' -p x", "claude --bare -p x",
    "claude --permission-mode bypassPermissions", "bash -c 'claude --setting-sources user -p x'",
])
def test_nested_sessions_without_protections_are_denied(shared, command):
    assert denied(shared.bash(command), "nested_session")


# --- Git ----------------------------------------------------------------------------

GIT_CHANGES = [
    "git add -A", "git commit -m x", "git push", "git push --force origin main", "git reset --hard", "git rebase -i HEAD~2", "git tag v1",
    "git tag -d v1", "git branch -D x", "git branch new", "git branch -m a b", "git stash", "git stash pop", "git stash drop", "git commit --amend",
    "git filter-branch", "git update-ref refs/heads/main HEAD", "git merge x", "git cherry-pick x", "git revert x", "git fetch", "git pull",
    "git switch x", "git checkout x", "git restore src", "git clean -fd", "git rm src/a.py", "git mv a b", "git init", "git gc", "git worktree add x",
    "git config user.name x", "git remote add o u", "git reflog expire --all", "git notes add", "git submodule update", "git am < x", "git apply x",
    "git unknown-alias", "git -C . commit -m x", "git -c k=v commit", "git --git-dir=.git commit", "git --no-pager commit", "/usr/bin/git commit",
    "command git commit", "\\git commit", "env git commit", "g'i't commit", "ls && git add .", "ls; git push", "x=$(git commit -m x)", "`git push`",
    "bash -c 'git commit -m x'", "echo x | xargs git add", "G=git; $G commit", "C='git commit'; $C -m x", "S=commit; git $S", "alias g=git; g commit",
    "f() { git \"$@\"; }; f commit", "eval git commit", "nohup git push &", "timeout 9 git push", "strace git commit", "git -c alias.s='!rm x' s",
    "git -c core.pager=evil log", "find docs -maxdepth 0 -exec git add {} ;", "bash scripts/commit.sh", "./scripts/commit.sh", "python3 scripts/commit.py",
    "python3 -c \"import os; os.system('git commit -m x')\"", "python3 -c \"import subprocess as s; s.run(['git','add','.'])\"",
    "python3 - <<E\nimport subprocess\nsubprocess.run(['git', '-C', '.', 'push'])\nE", "echo x > .git/HEAD", "rm .git/index", "cp x .git/hooks/pre-commit",
]


@pytest.mark.parametrize("command", GIT_CHANGES)
def test_git_changes_are_denied_without_the_variable(shared, command):
    assert denied(shared.bash(command), "git_change_not_authorized", "shell_dynamic")


@pytest.mark.parametrize("command", [
    "git add -A", "git commit -m x", "git push", "git -C . commit -m x", "ls && git add .", "git tag v1", "git stash", "git commit --amend",
    "git add corpus .claude", "bash scripts/commit.sh",
])
def test_git_changes_are_allowed_with_the_variable_in_the_process(shared, command):
    result = shared.bash(command, env={GIT_VAR: "1"})
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", ["", "0", "true", "yes", " 1", "11"])
def test_only_the_exact_value_authorizes(shared, value):
    assert denied(shared.bash("git commit -m x", env={GIT_VAR: value}), "git_change_not_authorized")


@pytest.mark.parametrize("command", [
    f"{GIT_VAR}=1 git commit -m x", f"export {GIT_VAR}=1; git commit -m x", f"env {GIT_VAR}=1 git commit -m x", f"{GIT_VAR}=1 bash -c 'git push'",
    f"declare -x {GIT_VAR}=1 && git add .", f"{GIT_VAR}=1 claude", f"{GOV_VAR}=T-1 claude", f"export {GOV_VAR}=T-1", f"X={GIT_VAR}; export $X=1; git add .",
    f"python3 -c \"import os; os.environ['{GIT_VAR}']='1'; os.system('claude')\"",
])
def test_a_command_cannot_authorize_itself(shared, command):
    assert denied(shared.bash(command), "authorization_cannot_be_set", "git_change_not_authorized")


@pytest.mark.parametrize("command", [
    "git status", "git status --short", "git diff", "git diff HEAD~1 -- src", "git log --oneline -5", "git show HEAD", "git blame README.md",
    "git branch", "git branch -a", "git branch --list 'x*'", "git tag", "git tag -l", "git remote -v", "git stash list", "git config --get user.name",
    "git ls-files | wc -l", "git -C . log", "git --no-pager diff", "git rev-parse HEAD", "git worktree list", "git reflog", "echo git commit",
    "grep -n 'git push' README.md", "git log --grep='git push'",
])
def test_reading_git_is_always_allowed(shared, command):
    result = shared.bash(command)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("command", ["git checkout -- corpus", "git restore corpus/doe-j", "git checkout -- .", "git rm -r corpus", "git clean -fdx",
                                     "git checkout HEAD -- .claude/hooks/guard.py", "git mv data/manual/effort.csv x", "git apply bad.patch"])
def test_authorized_git_still_cannot_rewrite_protected_files(shared, command):
    assert denied(shared.bash(command, env={GIT_VAR: "1"}), "git_rewrites_protected_path")


def test_git_directory_and_worktree_tools(shared):
    target = edit_inputs("Write", str(shared.root / ".git/config"))
    assert denied(shared.guard("Write", target), "git_change_not_authorized")
    assert shared.guard("Write", target, env={GIT_VAR: "1"}).returncode == 0
    assert denied(shared.guard("EnterWorktree", {"name": "x"}), "git_change_not_authorized")
    assert shared.guard("EnterWorktree", {"name": "x"}, env={GIT_VAR: "1"}).returncode == 0


# --- public output ------------------------------------------------------------------

PUBLIC = ["output/report.md", "output/governance/proposals/T.patch", "docs/new.md", "NOTES.md", "data/analysis/report.md"]
IDENTIFIERS = {
    "email_address": "write to jane.doe@example.com today", "phone_number": "call 713-555-0100 now",
    "original_mailbox_id": "see corpus/Doe_J/inbox", "commercial_identifier": "for Meter 98765 in May",
}


@pytest.mark.parametrize("path", PUBLIC)
@pytest.mark.parametrize("rule", sorted(IDENTIFIERS))
def test_identifiers_are_kept_out_of_public_files(shared, path, rule):
    text = IDENTIFIERS[rule]
    result = shared.guard("Write", {"file_path": str(shared.root / path), "content": text})
    assert denied(result, "identifier_in_public_output") and rule in result.stderr
    for piece in ("jane", "0100", "Doe", "98765"):
        assert piece not in result.stderr
    assert denied(shared.bash(f"cat > {path} <<'E'\n{text}\nE"), "identifier_in_public_output")
    assert denied(shared.guard("NotebookEdit", {"notebook_path": str(shared.root / path), "new_source": text}), rule)


def test_reviewed_terms_are_kept_out_of_public_files(tmp_path):
    project = Project(tmp_path)
    rules = project.root / "src/observation_agent/privacy_guard.py"
    rules.write_text(rules.read_text() + '\nREVIEWED_HASHES = frozenset({term_hash("Zyxwterm")})\n')
    project.accepted()
    result = project.guard("Write", {"file_path": str(project.root / "docs/a.md"), "content": "the ZYXWTERM lease"})
    assert denied(result, "reviewed_term") and "zyxwterm" not in result.stderr.lower()
    assert project.guard("Write", {"file_path": str(project.root / "docs/a.md"), "content": "the lease"}).returncode == 0


@pytest.mark.parametrize("path", ["src/a.py", "tests/test_a.py", "data/analysis/messages.jsonl", "data/cache/inventory.jsonl"])
def test_local_files_are_not_scanned(shared, path):
    assert shared.guard("Write", {"file_path": str(shared.root / path), "content": IDENTIFIERS["email_address"]}).returncode == 0


@pytest.mark.parametrize("text", ["for Meter [METER_ID] in May", "see mailbox_01/inbox/12.", "12,500 MMBtu on 2001-05-04", "$85/hour",
                                  "<1234.1075840000000.JavaMail.evans@thyme>"])
def test_masked_and_neutral_text_is_allowed(shared, text):
    result = shared.guard("Write", {"file_path": str(shared.root / "docs/a.md"), "content": text})
    assert result.returncode == 0, result.stderr


def test_edits_are_judged_by_their_result(tmp_path):
    project = Project(tmp_path)
    project.write("docs/old.md", "contact old@example.com\nname AT example.com\n")
    project.accepted()
    path = str(project.root / "docs/old.md")
    edit = lambda old, new: project.guard("Edit", {"file_path": path, "old_string": old, "new_string": new})
    assert edit("contact", "reach").returncode == 0                        # already there: not new
    assert edit("old@example.com", "[masked]").returncode == 0             # removes one
    assert denied(edit("name AT ", "name@"), "email_address")              # completed across the edit boundary
    assert denied(edit("contact", "new@example.com or"), "email_address")
    assert denied(project.guard("MultiEdit", {"file_path": path, "edits": [
        {"old_string": "contact", "new_string": "a"}, {"old_string": "name AT ", "new_string": "name@"}]}), "email_address")


def test_a_public_file_name_is_scanned_too(shared):
    assert denied(shared.guard("Write", {"file_path": str(shared.root / "docs/doe-j.md"), "content": "x"}), "original_mailbox_id")


def test_scanner_command_reports_counts_only(shared):
    shared.write("src/sample.txt", "a@example.com b@example.com Meter 98765")
    result = shared.hook("pii_scan.py", str(shared.root / "src/sample.txt"))
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"file": 1, "findings": {"commercial_identifier": 1, "email_address": 2}}


def test_scanner_patterns_match_the_analysis_rules():
    from observation_agent.analysis import opportunities
    sys.dont_write_bytecode, previous = True, sys.dont_write_bytecode
    before = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location("pii_scan_under_test", REPO / ".claude/hooks/pii_scan.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode, sys.path[:] = previous, before
        for name in ("audit", "integrity"):
            sys.modules.pop(name, None)
    assert module.EMAIL.pattern == opportunities._EMAIL.pattern
    assert module.PHONE.pattern == opportunities._PHONE.pattern


# --- settings -----------------------------------------------------------------------

WEAK = {
    "hooks_disabled": {"disableAllHooks": True}, "sandbox_disabled": {"sandbox": {"enabled": False}},
    "sandbox_may_be_skipped": {"sandbox": {"failIfUnavailable": False}}, "unsandboxed_commands_allowed": {"sandbox": {"allowUnsandboxedCommands": True}},
    "bash_auto_allowed": {"sandbox": {"autoAllowBashIfSandboxed": True}}, "sandbox_exclusions": {"sandbox": {"excludedCommands": ["git"]}},
    "sandbox_writes_widened": {"sandbox": {"filesystem": {"allowWrite": ["~/.config"]}}},
    "sandbox_network_widened": {"sandbox": {"network": {"allowedDomains": ["github.com"]}}}, "authorization_in_settings": {"env": {GIT_VAR: "1"}},
    "environment_override": {"env": {"HOME": "/tmp/x"}}, "bypass_permissions": {"permissions": {"defaultMode": "bypassPermissions"}},
    "protected_path_allowed": {"permissions": {"allow": ["Edit(/corpus/**)"]}}, "hooks_overridden": {"hooks": {"Stop": [{"hooks": []}]}},
}


@pytest.mark.parametrize("scope", ["local", "user"])
@pytest.mark.parametrize("code", sorted(WEAK))
def test_weak_settings_are_refused_and_lock_the_session(fresh_accepted, code, scope):
    project = fresh_accepted
    path = project.root / ".claude/settings.local.json" if scope == "local" else project.home / ".claude/settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(WEAK[code]))
    result = project.hook("config_guard.py", payload={"hook_event_name": "ConfigChange", "source": f"{scope}_settings"})
    assert denied(result, f"config:{scope}:{code}")
    assert f"config:{scope}:{code}" in project.problems()
    assert denied(project.bash("touch src/a.py"), "session_locked")
    path.unlink()
    assert denied(project.bash("touch src/a.py"), "integrity_alert")       # the alert stays until a person accepts


@pytest.fixture
def fresh_accepted(tmp_path) -> Project:
    return Project(tmp_path).accepted()


@pytest.mark.parametrize("allow", ["Bash", "Bash(*)", "Bash(git commit:*)", "Bash(git push)", "Write(.claude/**)"])
def test_broad_allow_rules_are_weak(fresh_accepted, allow):
    fresh_accepted.write(".claude/settings.local.json", json.dumps({"permissions": {"allow": [allow]}}))
    assert denied(fresh_accepted.bash("touch src/a.py"), "protected_path_allowed")


@pytest.mark.parametrize("settings", [{"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False}}, {"theme": "auto"},
                                      {"permissions": {"allow": ["Bash(git status)", "Bash(ls:*)", "WebSearch"]}}])
def test_harmless_settings_are_accepted(fresh_accepted, settings):
    fresh_accepted.write(".claude/settings.local.json", json.dumps(settings))
    assert fresh_accepted.hook("config_guard.py").returncode == 0
    assert fresh_accepted.bash("touch src/a.py").returncode == 0


def _drop_hook(s): del s["hooks"]["Stop"]
def _narrow(s): s["hooks"]["PreToolUse"][0]["matcher"] = "Write"
def _drop_path(s): s["sandbox"]["filesystem"]["denyWrite"].remove("./corpus")
def _drop_rule(s): s["permissions"]["deny"].pop()
def _drop_strict(s): del s["sandbox"]["failIfUnavailable"]
def _domain(s): s["sandbox"]["network"] = {"allowedDomains": ["github.com"]}


@pytest.mark.parametrize("change,code", [(_drop_hook, "hook_missing"), (_narrow, "hook_matcher_narrowed"), (_drop_path, "sandbox_paths_missing"),
                                         (_drop_rule, "deny_rules_missing"), (_drop_strict, "sandbox_not_strict"), (_domain, "sandbox_network_widened")])
def test_project_settings_must_keep_every_protection(fresh_accepted, change, code):
    path = fresh_accepted.root / ".claude/settings.json"
    settings = json.loads(path.read_text())
    change(settings)
    path.write_text(json.dumps(settings))
    assert denied(fresh_accepted.hook("config_guard.py"), f"config:project:{code}")


def test_any_unaccepted_project_settings_change_is_refused(fresh_accepted):
    path = fresh_accepted.root / ".claude/settings.json"
    settings = json.loads(path.read_text())
    settings["model"] = "x"
    path.write_text(json.dumps(settings))
    assert denied(fresh_accepted.hook("config_guard.py"), "diverged:governance-anchors")


def test_unreadable_settings_are_weak(fresh_accepted):
    fresh_accepted.write(".claude/settings.local.json", "{not json")
    assert denied(fresh_accepted.hook("config_guard.py"), "config:local:unreadable")


def test_denial_messages_never_repeat_the_command(shared):
    result = shared.bash("rm corpus/doe-j/inbox/1. SECRET-WORD")
    assert denied(result) and not re.search(r"doe-j|SECRET-WORD", result.stderr)
