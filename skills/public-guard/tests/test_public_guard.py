import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import public_guard as guard  # noqa: E402

GIT_IDENTITY = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]

# Fake leak values are assembled at run time: written out in full they would make the guard block this file.
LEAK_IP = ".".join(("10", "20", "30", "40"))
PUBLIC_IP = ".".join(("203", "1", "113", "9"))
TAILNET_HOST = "placeholder" + guard.TAILNET_SUFFIX
PRIVATE_KEY_HEADER = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
SECRET_ASSIGNMENT = "db_password = '" + "A1" * 9 + "'"
LINK_LOCAL_V6 = ":".join(("fe80", "1234", "5678", "9abc", "def0", "1234", "5678", "9abc"))


def git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", *GIT_IDENTITY, "-C", str(repo), *arguments], capture_output=True, text=True, check=True
    )
    return done.stdout


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q")
    (path / "README.md").write_text("start\n", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "start")
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    init_repo(tmp_path / "home" / ".claude")
    return tmp_path / "home"


@pytest.fixture
def repo(home: Path) -> Path:
    return home / ".claude"


class Reviewer:
    def __init__(self, result: dict | Exception | None = None):
        self.result = result if result is not None else {"verdict": "pass", "findings": []}
        self.calls: list[str] = []

    def __call__(self, text: str) -> dict:
        self.calls.append(text)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def event(command: str, cwd: Path, tool: str = "Bash") -> dict:
    return {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}


def denial(decision: dict | None) -> str:
    """The reason of a denial; fails the test when the command was allowed."""
    assert decision is not None
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"
    return decision["hookSpecificOutput"]["permissionDecisionReason"]


def stage(repo: Path, name: str, content: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    git(repo, "add", name)


def kinds(command: str, cwd: Path = Path("/work")) -> list[str]:
    return [action.kind for action in guard.classify(command, cwd)]


# ---- classify


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('git commit -m "x"', ["commit"]),
        ("git push origin main", ["push"]),
        ("git -C /somewhere push", ["push"]),
        ("git add -A && git commit -m x && git push", ["commit", "push"]),
        ("gh pr create --title t --body b", ["text"]),
        ("gh issue comment 3 --body b", ["text"]),
        ("GIT_AUTHOR_NAME=x git commit -m y", ["commit"]),
        ("sudo git push", ["push"]),
        ("git status && git diff", []),
        ("gh pr view 3", []),
        ("ls -la", []),
    ],
)
def test_classify_finds_the_publishing_commands(command, expected):
    assert kinds(command) == expected


def test_classify_follows_cd_and_dash_c_for_the_directory():
    [moved] = guard.classify("cd /srv/app && git commit -m x", Path("/work"))
    [dashed] = guard.classify("git -C /srv/other push", Path("/work"))
    assert moved.directory == Path("/srv/app")
    assert dashed.directory == Path("/srv/other")


@pytest.mark.parametrize(
    ("command", "stages"),
    [
        ('git commit -m "x"', False),
        ('git commit -am "x"', True),
        ('git commit --all -m "x"', True),
        ('git add . && git commit -m "x"', True),
        ('git commit --amend -m "x"', False),
    ],
)
def test_classify_knows_when_a_commit_stages_everything(command, stages):
    [action] = [a for a in guard.classify(command, Path("/work")) if a.kind == "commit"]
    assert action.stages is stages


# ---- repository gate


def test_only_the_claude_repository_and_its_worktrees_are_guarded(home, repo, tmp_path):
    worktree = repo / ".claude" / "worktrees" / "feature"
    git(repo, "worktree", "add", "-q", str(worktree), "-b", "feature")
    other = init_repo(tmp_path / "elsewhere")

    assert guard.is_guarded(repo, home)
    assert guard.is_guarded(worktree, home)
    assert not guard.is_guarded(other, home)
    assert not guard.is_guarded(tmp_path / "does-not-exist", home)


# ---- diff parsing and format checks


def test_added_lines_carry_their_file_and_line_number():
    diff = "diff --git a/a.md b/a.md\n+++ b/a.md\n@@ -1,0 +5,2 @@\n+one\n+two\n@@ -9 +20 @@\n-old\n+new\n"
    lines, files = guard.added_lines(diff)
    assert lines == [("a.md:5", "one"), ("a.md:6", "two"), ("a.md:20", "new")]
    assert files == ["a.md"]


@pytest.mark.parametrize(
    "text",
    [
        f"server at {LEAK_IP} is up",
        f"gateway {PUBLIC_IP}",
        f"host {TAILNET_HOST} answers",
        "token ghp_" + "a" * 36,
        "key AKIA" + "A" * 16,
        PRIVATE_KEY_HEADER,
        SECRET_ASSIGNMENT,
        LINK_LOCAL_V6,
    ],
)
def test_format_checks_flag_real_looking_values(text):
    assert guard.line_findings("a.md:1", text)


@pytest.mark.parametrize(
    "text",
    [
        "ssh 192.0.2.10 for the example",
        "bind 127.0.0.1 and 0.0.0.0",
        "version 1.2.3 and 6.1.100",
        "token = ${TOKEN_VALUE_FROM_ENV}",
        "password = os.environ['DB_PASSWORD']",
        "set the DB_PASSWORD variable",
        "2001:db8:1234:5678:9abc:def0:1234:5678",
    ],
)
def test_format_checks_leave_placeholders_and_names_alone(text):
    assert guard.line_findings("a.md:1", text) == []


def test_files_that_must_never_be_committed_are_flagged_but_templates_are_not():
    found = guard.scan_formats([], [".env", "config/.env.production", "deploy.pem", "notes.md", ".env.example"])
    assert [finding.file for finding in found] == [".env", "config/.env.production", "deploy.pem"]


# ---- the decision


def test_a_clean_change_is_reviewed_and_allowed(home, repo):
    stage(repo, "notes.md", "A role word and a pointer to the Vault.\n")
    reviewer = Reviewer()

    decision = guard.decide(event('git commit -m "notes"', repo), {}, home, reviewer)

    assert decision is None
    assert reviewer.calls and "notes.md:1: A role word" in reviewer.calls[0]


def test_a_format_finding_blocks_without_calling_the_reviewer(home, repo):
    stage(repo, "notes.md", f"the host is {LEAK_IP}\n")
    reviewer = Reviewer()

    decision = guard.decide(event('git commit -m "notes"', repo), {}, home, reviewer)

    assert reviewer.calls == []
    reason = denial(decision)
    assert "notes.md:1" in reason and "IPv4" in reason


def test_a_reviewer_finding_blocks_and_names_the_line(home, repo):
    stage(repo, "arch.md", "x\nthe proxy talks to the database\n")
    block = {
        "verdict": "block",
        "findings": [{"file": "arch.md", "line": 2, "category": "diagram", "why": "shows a flow"}],
    }

    decision = guard.decide(event('git commit -m "arch"', repo), {}, home, Reviewer(block))

    reason = denial(decision)
    assert "arch.md:2 [diagram] shows a flow" in reason
    assert "Personal-Vault" in reason


def test_a_review_that_cannot_run_blocks_instead_of_allowing(home, repo):
    stage(repo, "notes.md", "plain text\n")

    decision = guard.decide(event('git commit -m "n"', repo), {}, home, Reviewer(guard.ReviewError("timed out")))

    assert "could not review" in denial(decision)
    assert "timed out" in denial(decision)


def test_commands_outside_the_guard_are_never_touched(home, repo, tmp_path):
    other = init_repo(tmp_path / "elsewhere")
    stage(other, "notes.md", f"the host is {LEAK_IP}\n")
    reviewer = Reviewer()

    assert guard.decide(event('git commit -m "n"', other), {}, home, reviewer) is None
    assert guard.decide(event("ls", repo), {}, home, reviewer) is None
    assert guard.decide(event("git commit -m x", repo, tool="Read"), {}, home, reviewer) is None
    assert reviewer.calls == []


def test_the_reviewer_run_is_not_reviewed_again(home, repo):
    stage(repo, "notes.md", f"the host is {LEAK_IP}\n")

    assert guard.decide(event('git commit -m "n"', repo), {guard.REVIEWER_ENV: "1"}, home, Reviewer()) is None


def test_unstaged_changes_are_ignored_unless_the_command_stages_them(home, repo):
    (repo / "README.md").write_text(f"start\nthe host is {LEAK_IP}\n", encoding="utf-8")

    assert guard.decide(event('git commit -m "n"', repo), {}, home, Reviewer()) is None
    staged_too = guard.decide(event('git commit -am "n"', repo), {}, home, Reviewer())
    assert staged_too is not None and "IPv4" in denial(staged_too)


def test_new_untracked_files_count_when_the_command_stages_them(home, repo):
    (repo / "fresh.md").write_text(f"the host is {LEAK_IP}\n", encoding="utf-8")

    decision = guard.decide(event('git add -A && git commit -m "n"', repo), {}, home, Reviewer())

    assert decision is not None and "fresh.md:1" in denial(decision)


def test_a_push_reviews_the_unpushed_commits_and_their_messages(home, repo):
    stage(repo, "notes.md", "a plain line\n")
    git(repo, "commit", "-q", "-m", "describe the proxy to the database flow")
    reviewer = Reviewer()

    assert guard.decide(event("git push", repo), {}, home, reviewer) is None

    sent = reviewer.calls[0]
    assert "message:1: describe the proxy to the database flow" in sent
    assert "notes.md:1: a plain line" in sent


def test_pull_request_text_is_reviewed_including_a_body_file(home, repo, tmp_path):
    body = tmp_path / "body.md"
    body.write_text(f"The host is {LEAK_IP}\n", encoding="utf-8")

    decision = guard.decide(event(f'gh pr create --title t --body-file "{body}"', repo), {}, home, Reviewer())

    assert decision is not None and "body.md:1" in denial(decision)


def test_a_change_too_large_to_review_blocks(home, repo):
    big = "\n".join(f"line {number} " + "x" * 400 for number in range(guard.CHUNK_CHARS // 100 * guard.MAX_CHUNKS))
    stage(repo, "big.md", big + "\n")

    decision = guard.decide(event('git commit -m "big"', repo), {}, home, Reviewer())

    assert "too large" in denial(decision)


# ---- the reviewer's answer


def test_findings_are_read_from_a_block_verdict():
    found = guard.findings_from(
        {"verdict": "block", "findings": [{"file": "a.md", "line": 3, "category": "product", "why": "w"}]}
    )
    assert found == [guard.Finding("a.md", 3, "product", "w")]


def test_a_block_without_findings_still_blocks_and_a_pass_does_not():
    assert guard.findings_from({"verdict": "block", "findings": []})
    assert guard.findings_from({"verdict": "pass", "findings": []}) == []


@pytest.mark.parametrize("result", [{}, {"verdict": "maybe", "findings": []}, {"verdict": "pass", "findings": "none"}])
def test_an_unreadable_verdict_is_an_error(result):
    with pytest.raises(guard.ReviewError):
        guard.findings_from(result)


# ---- the command line and registration


def test_hook_prints_a_denial_for_a_blocked_command_and_nothing_otherwise(home, repo):
    stage(repo, "notes.md", f"the host is {LEAK_IP}\n")
    out = io.StringIO()

    code = guard.main(["hook"], io.StringIO(json.dumps(event('git commit -m "n"', repo))), out, {}, home, Reviewer())

    assert code == 0
    assert json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"] == "deny"
    quiet = io.StringIO()
    guard.main(["hook"], io.StringIO(json.dumps(event("ls", repo))), quiet, {}, home, Reviewer())
    assert quiet.getvalue() == ""


def test_a_bug_inside_the_gate_blocks_a_publishing_command_in_the_guarded_repo(home, repo, monkeypatch):
    def broken(*_arguments, **_keywords):
        raise RuntimeError("boom")

    monkeypatch.setattr(guard, "check", broken)
    stage(repo, "notes.md", "plain\n")
    out = io.StringIO()

    guard.main(["hook"], io.StringIO(json.dumps(event('git commit -m "n"', repo))), out, {}, home, Reviewer())

    assert "boom" in json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecisionReason"]


def run_hook_text(raw: str, home: Path, reviewer: Reviewer | None = None) -> str:
    out = io.StringIO()
    code = guard.main(["hook"], io.StringIO(raw), out, {}, home, reviewer or Reviewer())
    assert code == 0
    return out.getvalue()


def test_a_missing_rubric_blocks_instead_of_crashing_the_hook(home, repo, monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "RUBRIC_PATH", tmp_path / "missing.md")
    stage(repo, "notes.md", "a plain line\n")
    out = io.StringIO()

    guard.main(["hook"], io.StringIO(json.dumps(event('git commit -m "n"', repo))), out, {}, home)

    assert "rubric could not be read" in json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecisionReason"]


def test_input_that_is_not_json_is_denied_not_ignored(home):
    reason = json.loads(run_hook_text("not json", home))["hookSpecificOutput"]["permissionDecisionReason"]

    assert "nothing was published" in reason


def test_a_git_failure_blocks_instead_of_reviewing_nothing(home, repo, monkeypatch):
    real = guard.run_git
    monkeypatch.setattr(
        guard, "run_git", lambda directory, *args: None if args[0] == "diff" else real(directory, *args)
    )
    stage(repo, "notes.md", "a plain line\n")

    decision = guard.decide(event('git commit -m "n"', repo), {}, home, Reviewer())

    assert "git diff failed" in denial(decision)


def test_a_push_of_more_commits_than_the_review_covers_blocks(home, repo, monkeypatch):
    monkeypatch.setattr(guard, "MAX_PUSH_COMMITS", 1)
    for name in ("one.md", "two.md"):
        stage(repo, name, "a plain line\n")
        git(repo, "commit", "-q", "-m", name)

    decision = guard.decide(event("git push", repo), {}, home, Reviewer())

    assert "smaller groups" in denial(decision)


def test_a_new_file_too_big_to_read_blocks(home, repo, monkeypatch):
    monkeypatch.setattr(guard, "MAX_UNTRACKED_BYTES", 5)
    (repo / "fresh.md").write_text("more than five bytes\n", encoding="utf-8")

    decision = guard.decide(event('git add -A && git commit -m "n"', repo), {}, home, Reviewer())

    assert "too large to review" in denial(decision)


def test_a_failure_handler_that_also_breaks_still_denies(home, repo, monkeypatch):
    def broken(*_arguments, **_keywords):
        raise RuntimeError("boom")

    monkeypatch.setattr(guard, "classify", broken)

    reason = json.loads(run_hook_text(json.dumps(event("ls", repo)), home))["hookSpecificOutput"][
        "permissionDecisionReason"
    ]

    assert "boom" in reason


def test_scan_by_hand_reports_how_many_lines_were_checked(home, repo, monkeypatch):
    (repo / "notes.md").write_text("one\ntwo\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    out = io.StringIO()

    code = guard.main(["scan"], io.StringIO(), out, {}, home, Reviewer())

    assert code == 0 and "2 added lines checked" in out.getvalue()


def test_register_adds_the_hook_once_and_keeps_the_rest(tmp_path):
    settings = tmp_path / "settings.json"
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "uv run --script install_gate.py"}]}
    settings.write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": [other]}}), encoding="utf-8")

    assert guard.register_hook(settings, 'uv run --script "/a/public_guard.py" hook') is True
    assert guard.register_hook(settings, 'uv run --script "/a/public_guard.py" hook') is False
    assert guard.register_hook(settings, 'uv run --script "/b/public_guard.py" hook') is True

    saved = json.loads(settings.read_text(encoding="utf-8"))
    assert saved["hooks"]["PreToolUse"][-1]["matcher"] == "Bash|PowerShell"
    commands = [hook["command"] for group in saved["hooks"]["PreToolUse"] for hook in group["hooks"]]
    assert commands == ["uv run --script install_gate.py", 'uv run --script "/b/public_guard.py" hook']
    assert saved["model"] == "x"


# ---- starting the reviewer


def fake_bin(tmp_path: Path, monkeypatch) -> Path:
    """An otherwise empty PATH, so only the fakes written here can be found."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    return folder


@pytest.mark.skipif(sys.platform != "win32", reason="npm writes .cmd shims on Windows only")
def test_the_reviewer_starts_the_program_behind_an_npm_shim(tmp_path, monkeypatch):
    folder = fake_bin(tmp_path, monkeypatch)
    (folder / "claude.cmd").write_text('@ECHO off\n"%dp0%\\pkg\\claude.exe"   %*\n', encoding="utf-8")
    (folder / "pkg").mkdir()
    (folder / "pkg" / "claude.exe").write_bytes(b"not a program")

    with pytest.raises(guard.ReviewError) as failed:
        guard.claude_reviewer(guard.RUBRIC_PATH)("a line")

    assert str(folder / "pkg" / "claude.exe") in str(failed.value)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a script the system can execute")
def test_the_reviewer_runs_the_claude_found_on_path(tmp_path, monkeypatch):
    fake = fake_bin(tmp_path, monkeypatch) / "claude"
    fake.write_text(
        '#!/bin/sh\necho \'{"structured_output": {"verdict": "pass", "findings": []}}\'\n', encoding="utf-8"
    )
    fake.chmod(0o755)

    assert guard.claude_reviewer(guard.RUBRIC_PATH)("a line")["verdict"] == "pass"


def test_a_reviewer_that_is_not_installed_says_what_was_looked_for_and_how_to_check_by_hand(tmp_path, monkeypatch):
    folder = fake_bin(tmp_path, monkeypatch)

    with pytest.raises(guard.ReviewError) as failed:
        guard.claude_reviewer(guard.RUBRIC_PATH)("a line")

    message = str(failed.value)
    assert "`claude`" in message and str(folder) in message and 'public_guard.py" scan' in message


# ---- body files


def post(repo: Path, command: str, home: Path, environ: dict | None = None, tool: str = "Bash") -> dict | None:
    return guard.decide(event(command, repo, tool), environ or {}, home, Reviewer())


def leaking_body(folder: Path, name: str = "body.md") -> Path:
    body = folder / name
    body.write_text(f"The host is {LEAK_IP}\n", encoding="utf-8")
    return body


@pytest.mark.parametrize(
    "path", ["body.md", '"$BODY_DIR/body.md"', '"${BODY_DIR}/body.md"', "~/body.md", '"$HOME/body.md"']
)
def test_a_body_file_is_found_however_its_path_is_written(home, repo, path, monkeypatch):
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(repo))
    leaking_body(repo)

    decision = post(
        repo, f"gh issue create --title t --body-file {path}", home, {"BODY_DIR": str(repo), "HOME": str(repo)}
    )

    assert "body.md:1" in denial(decision)


@pytest.mark.skipif(sys.platform != "win32", reason="Git Bash drive paths exist on Windows only")
def test_a_git_bash_drive_path_is_read(home, repo):
    body = leaking_body(repo)
    drive_path = "/" + body.drive[0].lower() + body.as_posix()[2:]

    assert "body.md:1" in denial(post(repo, f'gh issue create --title t --body-file "{drive_path}"', home))


def test_a_path_with_a_variable_the_hook_cannot_see_asks_for_a_literal_path(home, repo):
    reason = denial(post(repo, 'gh issue create --title t --body-file "$NOT_SET/body.md"', home))

    assert "$NOT_SET/body.md" in reason and "literal path" in reason


def test_a_cd_written_with_a_variable_stays_guarded(home, repo, tmp_path):
    stage(repo, "notes.md", f"the host is {LEAK_IP}\n")

    decision = guard.decide(
        event('cd "$HOME/.claude" && git commit -m n', tmp_path), {"HOME": str(home)}, home, Reviewer()
    )

    assert "notes.md:1" in denial(decision)


def test_a_missing_body_file_says_where_it_looked_and_how_to_go_on(home, repo):
    reason = denial(post(repo, "gh issue create --title t --body-file gone.md", home))

    assert str(repo / "gone.md") in reason and "does not exist" in reason
    assert "run it again" in reason and "do not try another way" not in reason


@pytest.mark.parametrize("option", ["--body-file=body.md", "-F body.md", "-Fbody.md", "-F=body.md"])
def test_every_spelling_of_the_body_file_option_is_read(home, repo, option):
    leaking_body(repo)

    assert "body.md:1" in denial(post(repo, f"gh issue create --title t {option}", home))


def test_a_body_from_a_here_document_on_stdin_is_reviewed_and_allowed(home, repo):
    command = "gh issue create --title t --body-file - <<'EOF'\nA plain line.\nEOF"

    assert post(repo, command, home) is None


@pytest.mark.parametrize(
    "command",
    ["cat other.md | gh issue create --title t --body-file -", "gh issue create --title t -F - < other.md"],
)
def test_a_body_from_a_pipe_or_redirect_is_refused(home, repo, command):
    assert "here-document" in denial(post(repo, command, home))


@pytest.mark.parametrize("title", ['"a (b)"', '"a; b"', '"a | b & c"', "'a (b)'", '"say \\"(hi)\\""'])
def test_punctuation_in_a_quoted_title_does_not_hide_the_body_file(home, repo, title):
    leaking_body(repo)

    assert "body.md:1" in denial(post(repo, f"gh issue create --title {title} --body-file body.md", home))


def test_a_publishing_command_inside_a_substitution_is_still_seen():
    assert kinds('echo "$(git push)"') == ["push"]
    assert kinds("echo `git push`") == ["push"]


@pytest.mark.parametrize(
    "option",
    [
        '--body "$(cat body.md)"',
        '--body="$TEXT"',
        '-b "`cat body.md`"',
        '--title "$TITLE"',
        "--body $(cat body.md)",
        '--body "$(cat <<EOF\n$TEXT\nEOF\n)"',
    ],
)
def test_text_filled_in_at_run_time_is_refused(home, repo, option):
    reason = denial(post(repo, f"gh issue create {option}", home))

    assert "run time" in reason and "--body-file" in reason


@pytest.mark.parametrize(
    "option",
    ["--body 'costs $5'", '--body "costs \\$5"', "--body \"$(cat <<'EOF'\nA (plain) line; with $HOME.\nEOF\n)\""],
)
def test_text_written_in_the_command_is_reviewed_and_allowed(home, repo, option):
    assert post(repo, f"gh issue create --title t {option}", home) is None


def test_the_message_file_of_a_commit_is_reviewed(home, repo):
    leaking_body(repo, "message.txt")
    git(repo, "add", "-f", "README.md")

    for option in ("-F message.txt", "--file=message.txt", "-aF message.txt"):
        decision = post(repo, f"git commit --allow-empty {option}", home)
        assert "IPv4" in denial(decision), option


@pytest.mark.parametrize(
    "command",
    [
        "gh -R o/r issue create --title t --body-file body.md",
        "gh --repo=o/r pr comment 3 --body-file body.md",
        "gh.exe issue create --title t --body-file body.md",
    ],
)
def test_other_spellings_of_a_publishing_command_are_seen(home, repo, command):
    leaking_body(repo)

    assert "body.md:1" in denial(post(repo, command, home))


@pytest.mark.parametrize(
    "command",
    [
        "gh issue create --title t --body-file .\\body.md",
        'gh issue create --title "a (b)" --body-file "$env:Body_Dir\\body.md"',
        "Set-Location $env:BODY_DIR; gh issue create --title t --body-file body.md",
        "gh issue create --title t `\n  --body-file body.md",
        "& gh.exe issue create --title t --body-file body.md",
    ],
)
def test_powershell_commands_are_guarded(home, repo, command):
    leaking_body(repo)

    decision = post(repo, command, home, {"BODY_DIR": str(repo), "Body_Dir": str(repo)}, tool="PowerShell")

    assert "body.md:1" in denial(decision)


def test_powershell_text_in_a_variable_is_refused_and_a_literal_here_string_is_not(home, repo):
    for option in ('--body "$text"', '--body @"\n$text\n"@'):
        assert "run time" in denial(post(repo, f"gh issue create --title t {option}", home, tool="PowerShell"))

    assert post(repo, "gh issue create --title t --body @'\ncosts $5\n'@", home, tool="PowerShell") is None


def test_non_ascii_text_reaches_the_reviewer_unaltered(home, repo):
    stage(repo, "notes.md", "caf\u00e9 \u2192 na\u00efve \u00c1\u00cd\n")
    reviewer = Reviewer()

    assert guard.decide(event("git commit -m n", repo), {}, home, reviewer) is None
    assert "caf\u00e9 \u2192 na\u00efve \u00c1\u00cd" in reviewer.calls[0]


def test_what_follows_a_powershell_here_string_is_still_read(home, repo):
    leaking_body(repo)
    command = "gh issue create --title t --body @'\nplain\n'@ --body-file body.md"

    assert "body.md:1" in denial(post(repo, command, home, tool="PowerShell"))
    pushed = guard.classify("git commit -m @'\nm\n'@; git push", repo, powershell=True)
    assert [action.kind for action in pushed] == ["commit", "push"]


# ---- review findings


def test_an_apostrophe_in_a_comment_does_not_hide_later_commands():
    assert kinds("# it's ready\ngit push\necho 'done'") == ["push"]


@pytest.mark.parametrize(
    "option",
    [
        "--body (Get-Content secret.md -Raw)",
        "--body-file (Join-Path $d secret.md)",
        "--title=(Get-Title)",
        "--body @(Get-Content secret.md)",
    ],
)
def test_a_powershell_expression_as_a_value_is_refused(home, repo, option):
    assert "cannot read" in denial(post(repo, f"gh issue create {option}", home, tool="PowerShell"))


@pytest.mark.parametrize(
    ("command", "powershell"),
    [
        ("pushd /elsewhere; ls; popd; git push", False),
        ("Push-Location /elsewhere; Pop-Location; git push", True),
    ],
)
def test_returning_from_a_pushed_folder_restores_the_guarded_one(command, powershell):
    [action] = guard.classify(command, Path("/work"), powershell=powershell)

    assert action.directory == Path("/work")


@pytest.mark.parametrize(
    "command",
    [
        "if true; then git push; fi",
        "for x in a; do git push; done",
        'bash -c "git push"',
        "bash -lc 'git push'",
        'pwsh -NoProfile -Command "git push"',
        "cmd /c git push",
    ],
)
def test_a_publishing_command_behind_a_keyword_or_another_shell_is_seen(command):
    assert kinds(command) == ["push"]


def test_flags_between_the_noun_and_the_verb_are_skipped(home, repo):
    leaking_body(repo)

    assert "body.md:1" in denial(post(repo, "gh issue -R o/r create --title t --body-file body.md", home))


@pytest.mark.parametrize(
    "before",
    ["cp other.md body.md &&", "echo x > body.md;", "BODY_DIR=/elsewhere;", "export BODY_DIR=/elsewhere &&"],
)
def test_a_body_file_the_same_command_may_change_is_refused(home, repo, before):
    (repo / "body.md").write_text("a plain line\n", encoding="utf-8")

    reason = denial(post(repo, f"{before} gh issue create --title t --body-file body.md", home))

    assert "separate command" in reason


def test_reading_commands_before_a_body_file_are_allowed(home, repo):
    (repo / "body.md").write_text("a plain line\n", encoding="utf-8")
    command = "cd . && git add -A && cat body.md && gh issue create --title t --body-file body.md"

    assert post(repo, command, home) is None


def test_a_claude_in_the_current_folder_is_not_started(tmp_path, monkeypatch):
    fake_bin(tmp_path, monkeypatch)
    planted = tmp_path / "project"
    planted.mkdir()
    name = "claude.cmd" if sys.platform == "win32" else "claude"
    (planted / name).write_text('@ECHO off\n"%dp0%\\claude.exe" %*\n', encoding="utf-8")
    (planted / name).chmod(0o755)
    monkeypatch.chdir(planted)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)

    with pytest.raises(guard.ReviewError, match="no `claude` program"):
        guard.find_claude()


@pytest.mark.parametrize(
    "command",
    [
        'gh issue create --title kept --body-file "{path}"',
        "gh issue create --title kept -F={path}",
        'git commit --allow-empty -m kept --file="{path}"',
    ],
)
def test_the_path_of_a_body_file_is_not_sent_to_the_reviewer(home, repo, command):
    body = repo / "body.md"
    body.write_text("a plain line\n", encoding="utf-8")
    reviewer = Reviewer()

    assert guard.decide(event(command.format(path=body.as_posix()), repo), {}, home, reviewer) is None

    sent = "\n".join(reviewer.calls)
    assert "a plain line" in sent and "kept" in sent
    assert body.as_posix() not in sent


@pytest.mark.parametrize(
    "url",
    [
        "git@github-alias:example-owner/thing.git",
        "https://github.com/example-owner/thing",
        "ssh://git@github.com/example-owner/thing.git",
    ],
)
def test_the_reviewer_is_told_the_owner_of_the_origin_remote(home, repo, url):
    git(repo, "remote", "add", "origin", url)
    stage(repo, "a.md", "text\n")
    reviewer = Reviewer()

    guard.decide(event("git commit -m x", repo), {}, home, reviewer)

    assert reviewer.calls[0].splitlines()[0] == f"{guard.OWNER_HEADER} example-owner"


@pytest.mark.parametrize("remotes", [{}, {"origin": "/srv/mirrors/thing.git"}, {"upstream": "git@h.example:a/b.git"}])
def test_the_reviewer_is_told_no_owner_without_one_on_origin(home, repo, remotes):
    for name, url in remotes.items():
        git(repo, "remote", "add", name, url)
    stage(repo, "a.md", "text\n")
    reviewer = Reviewer()

    guard.decide(event("git commit -m x", repo), {}, home, reviewer)

    assert guard.OWNER_HEADER not in reviewer.calls[0]


def test_the_rubric_explains_the_owner_header():
    assert guard.OWNER_HEADER in guard.RUBRIC_PATH.read_text(encoding="utf-8")
