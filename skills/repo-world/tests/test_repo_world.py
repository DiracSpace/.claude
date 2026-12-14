import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import repo_world  # noqa: E402

WORLDS_FILE = """
# per-world identities
EDWIRE_GIT_NAME="Work Name"
EDWIRE_GIT_EMAIL=work@example.test
EDWIRE_GITHUB_ACCOUNT=work-account
export EDWIRE_TICKET_CONTEXT='work/platform'
PERSONAL_GIT_NAME=Personal Name
"""


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    """No global or system git config, so the machine's own identity never leaks into a test."""
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(variable, raising=False)


def make_repository(path: Path, remote: str | None = None) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(path)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", remote], check=True)
    return path


def worlds_file(tmp_path: Path) -> Path:
    path = tmp_path / "worlds.env"
    path.write_text(WORLDS_FILE, encoding="utf-8")
    return path


def local(path: Path, key: str) -> str | None:
    return repo_world.local_value(path, key)


def test_parse_env_file_reads_quotes_comments_and_export():
    values = repo_world.parse_env_file(WORLDS_FILE)

    assert values["EDWIRE_GIT_NAME"] == "Work Name"
    assert values["EDWIRE_TICKET_CONTEXT"] == "work/platform"
    assert "# per-world identities" not in values


def test_an_environment_variable_wins_over_the_file(tmp_path):
    values = repo_world.world_values("edwire", worlds_file(tmp_path), {"EDWIRE_GIT_EMAIL": "env@example.test"})

    assert values["user.email"] == "env@example.test"
    assert values["user.name"] == "Work Name"


def test_a_missing_worlds_file_gives_no_values(tmp_path):
    assert repo_world.world_values("edwire", tmp_path / "absent.env", {}) == {}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("git@github-edwire:EdGraph-Private/eg-platform-saas.git", ("edgraph-private", "eg-platform-saas")),
        ("https://github.com/DiracSpace/.claude", ("diracspace", ".claude")),
        ("git@ssh.dev.azure.com:v3/EdWire/Project/repo", ("edwire", "repo")),
        ("https://dev.azure.com/EdWire/Project/_git/repo", ("edwire", "repo")),
        ("not a url", None),
    ],
)
def test_remote_owner_and_repository(url, expected):
    assert repo_world.remote_owner_and_repository(url) == expected


def test_detect_by_folder_wins_over_the_remote(tmp_path):
    repository = make_repository(
        tmp_path / "Documents" / "constelutions" / "site", "git@github-diracspace:DiracSpace/x"
    )

    assert repo_world.detect_world(repository) == ("constelutions", "folder Documents/constelutions")


@pytest.mark.parametrize(
    ("remote", "world"),
    [
        ("git@github-edwire:EdGraph-OSS/thing.git", "edwire"),
        ("git@github-diracspace:Constelutions/site.git", "constelutions"),
        ("git@github-diracspace:DiracSpace/Personal-Vault.git", "vault"),
        ("git@github-diracspace:DiracSpace/app.git", "personal"),
    ],
)
def test_detect_by_remote_owner(tmp_path, remote, world):
    repository = make_repository(tmp_path / "old-clones" / "repo", remote)

    detected = repo_world.detect_world(repository)

    assert detected is not None and detected[0] == world


def test_detect_returns_nothing_for_an_unknown_owner(tmp_path):
    repository = make_repository(tmp_path / "repo", "git@github.com:someone-else/repo.git")

    assert repo_world.detect_world(repository) is None


def test_stamp_sets_every_key_the_file_has_and_reports_the_rest(tmp_path):
    repository = make_repository(tmp_path / "repo")

    lines = repo_world.stamp(repository, "personal", worlds_file(tmp_path), {}, dry_run=False)

    assert local(repository, "claude.world") == "personal"
    assert local(repository, "user.name") == "Personal Name"
    assert local(repository, "user.email") is None
    assert "missing user.email: PERSONAL_GIT_EMAIL is not in the worlds file or the environment" in lines
    assert lines[-1] == "personal: 2 set, 0 conflict(s), 1 missing"


def test_optional_keys_are_listed_but_not_counted_as_missing(tmp_path):
    repository = make_repository(tmp_path / "repo")

    lines = repo_world.stamp(repository, "personal", worlds_file(tmp_path), {}, dry_run=True)

    assert "not set (optional) claude.ticket-context: no PERSONAL_TICKET_CONTEXT" in lines
    assert "not set (optional) claude.github-account: no PERSONAL_GITHUB_ACCOUNT" in lines
    assert lines[-1].endswith(", 1 missing")


def test_a_missing_worlds_file_is_reported(tmp_path):
    repository = make_repository(tmp_path / "repo")
    absent = tmp_path / "absent.env"

    lines = repo_world.stamp(repository, "edwire", absent, {}, dry_run=True)

    assert lines[0] == f"no worlds file at {absent}: only the environment is read"
    assert lines[-1] == "edwire: 1 set, 0 conflict(s), 2 missing, no worlds file"


def test_an_unreadable_worlds_file_is_an_error(tmp_path):
    repository = make_repository(tmp_path / "repo")
    broken = tmp_path / "broken.env"
    broken.write_bytes(b"EDWIRE_GIT_NAME=\xff\xfe")

    code, output = repo_world.run(["stamp", str(repository), "--world", "edwire", "--worlds-file", str(broken)], {})

    assert code == 2
    assert output.startswith(f"error: cannot read the worlds file {broken}")


def test_stamp_never_overwrites_a_different_value(tmp_path):
    repository = make_repository(tmp_path / "repo")
    subprocess.run(["git", "-C", str(repository), "config", "--local", "user.email", "kept@example.test"], check=True)

    lines = repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    assert local(repository, "user.email") == "kept@example.test"
    assert "conflict user.email: kept 'kept@example.test', the world's value is 'work@example.test'" in lines
    assert lines[-1] == "edwire: 4 set, 1 conflict(s), 0 missing"


def test_stamp_is_idempotent(tmp_path):
    repository = make_repository(tmp_path / "repo")
    repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    lines = repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    assert lines == ["edwire: 0 set, 0 conflict(s), 0 missing"]


def test_a_dry_run_writes_nothing_and_prints_the_commands(tmp_path):
    repository = make_repository(tmp_path / "repo")

    lines = repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=True)

    assert local(repository, "claude.world") is None
    assert f'would run: git -C "{repository}" config --local claude.world "edwire"' in lines


def test_stamp_refuses_a_folder_that_is_not_a_repository(tmp_path):
    code, output = repo_world.run(["stamp", str(tmp_path), "--world", "edwire"], {})

    assert code == 2
    assert "is not a git repository" in output


def test_a_commit_fails_before_stamping_and_succeeds_after(tmp_path):
    repository = make_repository(tmp_path / "repo")
    (repository / "file.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repository), "add", "."], check=True)
    commit = ["git", "-C", str(repository), "-c", "user.useConfigOnly=true", "commit", "--quiet", "-m", "first"]

    assert subprocess.run(commit, capture_output=True, check=False).returncode != 0
    repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)
    assert subprocess.run(commit, capture_output=True, check=False).returncode == 0


def test_session_context_lists_the_keys_of_a_stamped_repository(tmp_path):
    repository = make_repository(tmp_path / "repo")
    repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    context = repo_world.session_context(json.dumps({"cwd": str(repository)}))

    assert "- claude.world = edwire (local)" in context
    assert "- claude.github-account = work-account (local)" in context
    assert "No claude.world" not in context


def test_session_context_suggests_the_detected_world(tmp_path):
    repository = make_repository(tmp_path / "repo", "git@github-diracspace:DiracSpace/app.git")

    context = repo_world.session_context(json.dumps({"cwd": str(repository)}))

    assert "Detected personal by remote owner diracspace: offer /repo-world personal." in context
    assert "Author identity unknown" in context


def test_session_context_is_empty_outside_a_repository(tmp_path):
    assert repo_world.session_context(json.dumps({"cwd": str(tmp_path)})) == ""


def test_the_hook_exits_cleanly_on_bad_input():
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "session-context"],
        input="{not json",
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode, result.stdout) == (0, "")


def test_register_hook_keeps_other_settings_and_is_idempotent(tmp_path):
    settings = tmp_path / "settings.json"
    other = {"matcher": "startup", "hooks": [{"type": "command", "command": "other.sh"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"SessionStart": [other]}}), encoding="utf-8")
    old = 'uv run --script "C:/old/repo_world.py" session-context'
    command = repo_world.hook_command(Path("C:/x/repo_world.py"))

    assert repo_world.register_hook(settings, old) is True
    assert repo_world.register_hook(settings, command) is True
    assert repo_world.register_hook(settings, command) is False

    written = json.loads(settings.read_text(encoding="utf-8"))
    assert written["model"] == "opus"
    assert written["hooks"]["SessionStart"] == [
        other,
        {"hooks": [{"type": "command", "command": command, "timeout": 30}]},
    ]


def test_register_hook_refuses_a_broken_settings_file(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{oops", encoding="utf-8")

    with pytest.raises(repo_world.UsageError, match="cannot be read"):
        repo_world.register_hook(settings, "x")
    assert settings.read_text(encoding="utf-8") == "{oops"


def test_session_context_warns_when_the_email_is_not_the_repositorys_own(tmp_path, monkeypatch):
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("[user]\n\temail = global@example.test\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    repository = make_repository(tmp_path / "repo")

    context = repo_world.session_context(json.dumps({"cwd": str(repository)}))

    assert "- user.email = global@example.test (global)" in context
    assert "user.email comes from the global config, not this repository" in context


def test_detect_prints_the_world_and_how_it_was_found(tmp_path):
    repository = make_repository(tmp_path / "repo", "git@github-diracspace:DiracSpace/app.git")

    assert repo_world.run(["detect", str(repository)], {}) == (0, "personal\tremote owner diracspace")


def test_show_lists_every_key_with_its_scope(tmp_path):
    repository = make_repository(tmp_path / "repo")
    repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    code, output = repo_world.run(["show", str(repository)], {})

    assert code == 0
    assert output.splitlines() == [
        "claude.world = edwire (local)",
        "claude.github-account = work-account (local)",
        "claude.ticket-context = work/platform (local)",
        "user.name = Work Name (local)",
        "user.email = work@example.test (local)",
    ]


def test_show_refuses_a_folder_that_is_not_a_repository(tmp_path):
    code, output = repo_world.run(["show", str(tmp_path)], {})

    assert code == 2
    assert "is not a git repository" in output


def test_effective_config_takes_the_value_with_the_highest_precedence(tmp_path, monkeypatch):
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("[user]\n\tname = Global Name\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    repository = make_repository(tmp_path / "repo")
    subprocess.run(["git", "-C", str(repository), "config", "--local", "user.name", "Local Name"], check=True)

    assert repo_world.effective_config(repository)["user.name"] == ("Local Name", "local")


def test_session_context_rejects_extra_arguments():
    with pytest.raises(SystemExit) as raised:
        repo_world.run(["session-context", "--verbose"], {})

    assert raised.value.code == 2


def test_session_context_falls_back_to_the_working_directory(tmp_path, monkeypatch):
    repository = make_repository(tmp_path / "repo")
    monkeypatch.chdir(repository)

    assert repo_world.session_context("").startswith("Repository config for this session")
