import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import setup_check  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def make_repository(path: Path, remote: str | None = None) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(path)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", remote], check=True)
    return path


def by_name(checks: list[setup_check.Check]) -> dict[str, setup_check.Check]:
    return {check.name: check for check in checks}


def test_set_root_merges_into_settings_and_is_idempotent(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text(json.dumps({"model": "opus", "env": {"A": "1"}}), encoding="utf-8")
    environ = {"CLAUDE_CONFIG_DIR": str(home)}

    first = setup_check.set_root(tmp_path, environ)
    second = setup_check.set_root(tmp_path, environ)

    written = json.loads((home / "settings.json").read_text(encoding="utf-8"))
    assert first.startswith("Set CLAUDE_WORKSPACE_ROOT")
    assert second.startswith("Already set")
    assert written == {"model": "opus", "env": {"A": "1", "CLAUDE_WORKSPACE_ROOT": str(tmp_path.resolve())}}


def test_set_root_refuses_a_missing_folder(tmp_path):
    with pytest.raises(setup_check.UsageError, match="is not a folder"):
        setup_check.set_root(tmp_path / "absent", {"CLAUDE_CONFIG_DIR": str(tmp_path)})


def test_set_root_refuses_a_broken_settings_file(tmp_path):
    (tmp_path / "settings.json").write_text("{oops", encoding="utf-8")

    code, output = setup_check.run(["set-root", str(tmp_path)], {"CLAUDE_CONFIG_DIR": str(tmp_path)})

    assert code == 2
    assert "cannot be read as JSON" in output


def test_exclude_conventions_adds_each_pattern_once(tmp_path):
    environ = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    (tmp_path / "settings.json").write_text(json.dumps({"claudeMdExcludes": ["other"]}), encoding="utf-8")

    setup_check.exclude_conventions(environ)
    again = setup_check.exclude_conventions(environ)

    excludes = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["claudeMdExcludes"]
    assert again.startswith("Already excluded")
    assert excludes[0] == "other"
    assert "**/rules/external/alexcr97/csharp-conventions.md" in excludes
    assert len(excludes) == 1 + len(setup_check.CONVENTION_RULES)


def test_conventions_are_needed_while_a_rule_imports_one(tmp_path):
    settings = {"claudeMdExcludes": setup_check.convention_excludes()}
    rules = tmp_path / "rules"
    (rules / "external" / "alexcr97").mkdir(parents=True)
    (rules / "external" / "alexcr97" / "index.md").write_text("@./csharp-conventions.md\n")
    wrapper = rules / "conventions-csharp.md"
    mirror = "~/.claude/external/AlexCR97/.claude/rules/csharp-conventions.md"
    wrapper.write_text(f"---\npaths:\n  - '**/*.cs'\n---\n\n@{mirror}\n")

    imported = setup_check.check_conventions(settings, tmp_path)
    wrapper.write_text(f"Read `{mirror}` first.\n")
    referenced = setup_check.check_conventions(settings, tmp_path)

    assert imported.status == "needed"
    assert "rules/conventions-csharp.md" in imported.detail
    assert referenced.status == "ready"


def test_conventions_are_needed_until_excluded(tmp_path):
    assert setup_check.check_conventions({}, tmp_path).status == "needed"


def test_the_root_comes_from_settings_before_the_environment(tmp_path):
    settings = {"env": {"CLAUDE_WORKSPACE_ROOT": str(tmp_path / "a")}}

    assert setup_check.configured_root(settings, {"CLAUDE_WORKSPACE_ROOT": str(tmp_path / "b")}) == tmp_path / "a"
    assert setup_check.configured_root({}, {"CLAUDE_WORKSPACE_ROOT": str(tmp_path / "b")}) == tmp_path / "b"
    assert setup_check.configured_root({}, {}) is None


def test_an_unset_root_proposes_the_folder_that_holds_the_vault(tmp_path):
    (tmp_path / "Proyectos" / "Personal-Vault").mkdir(parents=True)

    check = setup_check.check_root({}, {}, tmp_path)

    assert check.status == "needed"
    assert check.fix == f"setup_check.py set-root {tmp_path / 'Proyectos'}"


def test_a_missing_worlds_file_names_files_with_invisible_characters(tmp_path):
    folder = tmp_path / "Personal-Vault" / "Workspace"
    folder.mkdir(parents=True)
    (folder / "worlds.example.env‎").write_text("", encoding="utf-8")

    check = setup_check.check_worlds_file(tmp_path)

    assert check.status == "needed"
    assert "'worlds.example.env\\u200e'" in check.detail


def test_the_worlds_file_is_ready_without_reading_it(tmp_path):
    folder = tmp_path / "Personal-Vault" / "Workspace"
    folder.mkdir(parents=True)
    (folder / "worlds.env").write_text("SECRET=1", encoding="utf-8")

    check = setup_check.check_worlds_file(tmp_path)

    assert check.status == "ready"
    assert "SECRET" not in check.detail


def test_hooks_are_found_in_settings():
    settings = {
        "hooks": {
            "SessionStart": [{"hooks": [{"command": "uv run --script x/repo_world.py session-context"}]}],
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "uv run --script y/install_gate.py"}]}],
        }
    }

    assert setup_check.check_world_hooks(settings).detail == "not registered: SubagentStart, CwdChanged"
    assert setup_check.check_install_gate(settings).status == "ready"
    assert setup_check.check_install_gate({}).status == "needed"


def test_public_guard_check_needs_the_hook_in_pre_tool_use():
    hook = {"command": "uv run --script y/public_guard.py hook"}
    registered = {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [hook]}]}}
    bash_only = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [hook]}]}}
    assert setup_check.check_public_guard(registered).status == "ready"
    assert setup_check.check_public_guard(bash_only).detail == "the guard does not watch PowerShell"
    for everything in ("", "*"):
        catch_all = {"hooks": {"PreToolUse": [{"matcher": everything, "hooks": [hook]}]}}
        assert setup_check.check_public_guard(catch_all).status == "ready"
    assert setup_check.check_public_guard({}).status == "needed"


@pytest.mark.parametrize("script", ["clone-workspace.sh", "clone-workspace.ps1"])
def test_a_missing_vault_is_cloned_from_an_ssh_host_the_developer_picks(tmp_path, script):
    source = (Path(__file__).resolve().parents[3] / "scripts" / script).read_text(encoding="utf-8")
    found = re.search(r"^\$?(?:VAULT_URL|VaultUrl)\s*=\s*'[^':]+:([^']+)'", source, re.MULTILINE)
    assert found
    repository = found.group(1)

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "needed"
    assert check.fix == f'git clone git@<ssh-host>:{repository} "{tmp_path / "Personal-Vault"}"'


@pytest.mark.parametrize("root", [None, Path("absent")])
def test_the_vault_clone_is_unknown_without_a_root_folder(tmp_path, root):
    check = setup_check.check_vault_clone(tmp_path / root if root else None)

    assert check.status == "needed"
    assert check.detail == "unknown until the workspace root is set"
    assert check.fix == ""


def commit(repository: Path, message: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    command = ["git", "-C", str(repository), *identity, "commit", "--quiet", "--allow-empty", "-m", message]
    subprocess.run(command, check=True)


def make_vault_clone(root: Path) -> tuple[Path, Path]:
    """A Vault clone under the root, with the local repository that stands in for its upstream."""
    upstream = make_repository(root / "upstream")
    commit(upstream, "first")
    vault = root / "Personal-Vault"
    subprocess.run(["git", "clone", "--quiet", str(upstream), str(vault)], check=True)
    url = "git@github-example:DiracSpace/Personal-Vault.git"
    subprocess.run(["git", "-C", str(vault), "remote", "set-url", "origin", url], check=True)
    return vault, upstream


def fetch_from(clone: Path, upstream: Path) -> None:
    refspec = "+refs/heads/*:refs/remotes/origin/*"
    subprocess.run(["git", "-C", str(clone), "fetch", "--quiet", str(upstream), refspec], check=True)


def test_a_vault_in_step_with_its_upstream_is_ready(tmp_path):
    make_vault_clone(tmp_path)

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "ready"
    assert check.fix == ""


def test_a_vault_behind_its_upstream_is_fast_forwarded(tmp_path):
    vault, upstream = make_vault_clone(tmp_path)
    commit(upstream, "second")
    fetch_from(vault, upstream)

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "warn"
    assert "1 commit(s) behind" in check.detail
    assert check.fix == f'git -C "{vault}" pull --ff-only'


@pytest.mark.parametrize("behind", [False, True])
def test_a_vault_with_local_commits_gets_no_command(tmp_path, behind):
    vault, upstream = make_vault_clone(tmp_path)
    commit(vault, "local")
    if behind:
        commit(upstream, "second")
        fetch_from(vault, upstream)

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "warn"
    assert "1 commit(s) ahead" in check.detail
    assert ("a fast-forward cannot settle it" in check.detail) is behind
    assert ("not pushed" in check.detail) is not behind
    assert check.fix == ""


def test_a_vault_with_no_upstream_says_it_was_not_compared(tmp_path):
    vault, _ = make_vault_clone(tmp_path)
    subprocess.run(["git", "-C", str(vault), "branch", "--unset-upstream"], check=True)

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "warn"
    assert "behind was not checked" in check.detail
    assert check.fix == ""


@pytest.mark.parametrize("inside_another_repository", [False, True])
def test_a_vault_folder_that_is_not_a_clone_is_left_alone(tmp_path, inside_another_repository):
    vault_remote = "git@github.com:DiracSpace/Personal-Vault.git"
    root = make_repository(tmp_path / "root", vault_remote) if inside_another_repository else tmp_path
    (root / "Personal-Vault").mkdir(parents=True)

    check = setup_check.check_vault_clone(root)

    assert check.status == "warn"
    assert "is not a clone of Personal-Vault" in check.detail
    assert check.fix == ""


def test_a_vault_folder_holding_another_repository_is_left_alone(tmp_path):
    make_repository(tmp_path / "Personal-Vault", "git@github.com:someone/else.git")

    check = setup_check.check_vault_clone(tmp_path)

    assert check.status == "warn"
    assert "is not a clone of Personal-Vault" in check.detail
    assert check.fix == ""


@pytest.mark.parametrize(
    "url",
    ["git@github.com:DiracSpace/Personal-Vault.git", "https://github.com/DiracSpace/Personal-Vault"],
)
def test_the_vault_is_recognised_by_any_form_of_its_remote(tmp_path, url):
    vault, _ = make_vault_clone(tmp_path)
    subprocess.run(["git", "-C", str(vault), "remote", "set-url", "origin", url], check=True)

    assert setup_check.check_vault_clone(tmp_path).status == "ready"


def test_missing_vault_notes_point_at_the_vault_clone_check(tmp_path):
    fix = setup_check.check_vault(tmp_path).fix

    assert "see vault-clone" in fix
    assert "up to date" in fix


def test_missing_vault_notes_are_listed(tmp_path):
    (tmp_path / "Personal-Vault" / "EdWire" / "Architecture").mkdir(parents=True)

    check = setup_check.check_vault(tmp_path)

    assert check.status == "needed"
    assert "Constelutions" in check.detail and "EdWire" not in check.detail


def test_clones_without_a_world_are_listed(tmp_path):
    make_repository(tmp_path / "constelutions" / "FincaApp")
    done = make_repository(tmp_path / "edwire" / "saas")
    subprocess.run(["git", "-C", str(done), "config", "--local", "claude.world", "edwire"], check=True)

    check = setup_check.check_clones(tmp_path)

    assert check.status == "needed"
    assert check.detail.endswith("clone(s): constelutions/FincaApp")


def test_a_vault_clone_without_a_world_is_listed(tmp_path):
    vault, _ = make_vault_clone(tmp_path)

    unstamped = setup_check.check_clones(tmp_path)
    subprocess.run(["git", "-C", str(vault), "config", "--local", "claude.world", "vault"], check=True)

    assert unstamped.status == "needed"
    assert unstamped.detail.endswith("clone(s): Personal-Vault")
    assert setup_check.check_clones(tmp_path).status == "ready"


def test_clones_only_mention_the_vault_when_it_is_there(tmp_path):
    without_vault = setup_check.check_clones(tmp_path)
    vault, _ = make_vault_clone(tmp_path)
    subprocess.run(["git", "-C", str(vault), "config", "--local", "claude.world", "vault"], check=True)

    assert without_vault.detail == "every clone under the world folders has claude.world"
    assert (
        setup_check.check_clones(tmp_path).detail
        == "the Vault and every clone under the world folders have claude.world"
    )


def test_a_folder_that_is_not_the_vault_is_not_counted_as_a_clone(tmp_path):
    make_repository(tmp_path / "Personal-Vault", "git@github.com:someone/else.git")

    assert setup_check.check_clones(tmp_path).status == "ready"


def test_a_second_clone_of_this_repository_is_a_warning(tmp_path):
    home = make_repository(tmp_path / "home", "git@github.com:DiracSpace/.claude.git")
    make_repository(tmp_path / "root" / "personal" / ".claude", "git@github-personal:DiracSpace/.claude.git")

    check = setup_check.check_claude_home(home, tmp_path / "root")

    assert check.status == "warn"
    assert str(tmp_path / "root" / "personal" / ".claude") in check.detail


def test_the_home_clone_is_not_counted_as_a_second_clone(tmp_path):
    home = make_repository(tmp_path / "root" / "personal" / ".claude", "git@github.com:DiracSpace/.claude.git")

    check = setup_check.check_claude_home(home, tmp_path / "root")

    assert "other clones" not in check.detail
    assert "origin/main is unknown here" in check.detail


def test_a_home_that_is_not_this_repository_is_needed(tmp_path):
    home = make_repository(tmp_path / "home", "git@github.com:someone/.claude.git")

    assert setup_check.check_claude_home(home, None).status == "needed"


def change(repository: Path, name: str, content: str) -> None:
    """Write the file and commit it."""
    (repository / name).parent.mkdir(parents=True, exist_ok=True)
    (repository / name).write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repository), "add", name], check=True)
    commit(repository, name)


def make_home_clone(tmp_path: Path) -> tuple[Path, Path]:
    """A clone of this repository on main, with the local repository that stands in for origin."""
    upstream = make_repository(tmp_path / "upstream")
    change(upstream, "notes.md", "first")
    subprocess.run(["git", "-C", str(upstream), "branch", "-M", "main"], check=True)
    home = tmp_path / "home"
    subprocess.run(["git", "clone", "--quiet", str(upstream), str(home)], check=True)
    url = "git@github.com:DiracSpace/.claude.git"
    subprocess.run(["git", "-C", str(home), "remote", "set-url", "origin", url], check=True)
    return home, upstream


@pytest.mark.parametrize(
    ("second_clone", "advice"),
    [(False, ""), (True, "; remove the other clones by hand once their work is pushed")],
)
def test_a_home_only_behind_on_main_is_fast_forwarded(tmp_path, second_clone, advice):
    home, upstream = make_home_clone(tmp_path)
    commit(upstream, "second")
    fetch_from(home, upstream)
    if second_clone:
        make_repository(tmp_path / "root" / "personal" / ".claude", "git@github.com:DiracSpace/.claude.git")

    check = setup_check.check_claude_home(home, tmp_path / "root")

    assert check.status == "warn"
    assert "1 commit(s) behind origin/main" in check.detail
    assert check.fix == f'git -C "{home}" pull --ff-only --no-rebase origin main' + advice


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("name", ["notes.md", "new.md"])
def test_a_home_whose_uncommitted_file_the_pull_would_overwrite_is_offered_no_command(tmp_path, name, staged):
    home, upstream = make_home_clone(tmp_path)
    change(upstream, name, "theirs")
    fetch_from(home, upstream)
    (home / name).write_text("mine", encoding="utf-8")
    if staged:
        subprocess.run(["git", "-C", str(home), "add", name], check=True)

    check = setup_check.check_claude_home(home, None)

    assert check.status == "warn"
    assert "git would refuse the fast-forward: " in check.detail
    assert f"'{name}'" in check.detail
    assert check.fix == ""


def leave_an_unmerged_file(home: Path) -> None:
    """A conflict in notes.md that nobody resolved, as a stash that does not apply cleanly leaves it."""
    command = ["git", "-C", str(home), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    (home / "notes.md").write_text("stashed", encoding="utf-8")
    subprocess.run([*command, "stash", "--quiet"], check=True)
    (home / "notes.md").write_text("staged", encoding="utf-8")
    subprocess.run([*command, "add", "notes.md"], check=True)
    subprocess.run([*command, "stash", "apply", "--quiet"], capture_output=True, check=False)


def leave_a_file_where_a_folder_arrives(home: Path) -> None:
    (home / "sub").write_text("mine", encoding="utf-8")


def delete_the_file(home: Path) -> None:
    (home / "notes.md").unlink()


def stage_the_incoming_edit(home: Path) -> None:
    (home / "notes.md").write_text("theirs", encoding="utf-8")
    subprocess.run(["git", "-C", str(home), "add", "notes.md"], check=True)


def touch_the_file(home: Path) -> None:
    os.utime(home / "notes.md", (0, 0))


def status_of(repository: Path) -> str:
    command = ["git", "-C", str(repository), "status", "--porcelain"]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


@pytest.mark.parametrize(
    ("incoming", "leave", "named"),
    [("new.md", leave_an_unmerged_file, ""), ("sub/new.md", leave_a_file_where_a_folder_arrives, "'sub'")],
)
def test_a_home_git_would_refuse_to_fast_forward_is_offered_no_command(tmp_path, incoming, leave, named):
    home, upstream = make_home_clone(tmp_path)
    change(upstream, incoming, "theirs")
    fetch_from(home, upstream)
    leave(home)
    before = status_of(home)

    check = setup_check.check_claude_home(home, None)

    assert "git would refuse the fast-forward: " in check.detail
    assert named in check.detail
    assert check.fix == ""
    assert status_of(home) == before


@pytest.mark.parametrize("leave", [delete_the_file, stage_the_incoming_edit, touch_the_file])
def test_a_home_git_would_fast_forward_over_local_changes_is_offered_the_pull(tmp_path, leave):
    home, upstream = make_home_clone(tmp_path)
    change(upstream, "notes.md", "theirs")
    fetch_from(home, upstream)
    leave(home)

    check = setup_check.check_claude_home(home, None)
    subprocess.run(["git", "-C", str(home), "remote", "set-url", "origin", str(upstream)], check=True)
    subprocess.run(shlex.split(check.fix), check=True)

    assert (home / "notes.md").read_text(encoding="utf-8") == "theirs"


def test_the_offered_pull_runs_over_uncommitted_files_for_someone_who_pulls_with_rebase(tmp_path):
    home, upstream = make_home_clone(tmp_path)
    change(upstream, "new.md", "theirs")
    fetch_from(home, upstream)
    (home / "notes.md").write_text("mine", encoding="utf-8")
    subprocess.run(["git", "-C", str(home), "config", "pull.rebase", "true"], check=True)

    check = setup_check.check_claude_home(home, None)
    subprocess.run(["git", "-C", str(home), "remote", "set-url", "origin", str(upstream)], check=True)
    subprocess.run(shlex.split(check.fix), check=True)

    assert (home / "new.md").read_text(encoding="utf-8") == "theirs"
    assert (home / "notes.md").read_text(encoding="utf-8") == "mine"


def test_a_home_with_uncommitted_files_the_pull_leaves_alone_is_fast_forwarded(tmp_path):
    home, upstream = make_home_clone(tmp_path)
    change(upstream, "new.md", "theirs")
    fetch_from(home, upstream)
    (home / "notes.md").write_text("mine", encoding="utf-8")
    (home / "scratch.md").write_text("mine", encoding="utf-8")

    check = setup_check.check_claude_home(home, None)

    assert check.detail == "1 commit(s) behind origin/main"
    assert check.fix == f'git -C "{home}" pull --ff-only --no-rebase origin main'


@pytest.mark.parametrize(
    ("second_clone", "fix"),
    [(False, ""), (True, "remove the other clones by hand once their work is pushed")],
)
def test_a_diverged_home_is_offered_no_pull(tmp_path, second_clone, fix):
    home, upstream = make_home_clone(tmp_path)
    commit(home, "local")
    commit(upstream, "second")
    fetch_from(home, upstream)
    if second_clone:
        make_repository(tmp_path / "root" / "personal" / ".claude", "git@github.com:DiracSpace/.claude.git")

    check = setup_check.check_claude_home(home, tmp_path / "root")

    assert check.status == "warn"
    assert "1 commit(s) behind origin/main" in check.detail
    assert "1 commit(s) ahead of origin/main" in check.detail
    assert "a fast-forward cannot settle it" in check.detail
    assert check.fix == fix


def test_a_home_only_ahead_is_offered_no_command(tmp_path):
    home, _ = make_home_clone(tmp_path)
    commit(home, "local")

    check = setup_check.check_claude_home(home, None)

    assert check.status == "warn"
    assert check.detail == "1 commit(s) ahead of origin/main"
    assert check.fix == ""


@pytest.mark.parametrize("diverged", [False, True])
@pytest.mark.parametrize(
    ("switch", "where"),
    [(["--create", "feat/x"], "on branch feat/x, not main"), (["--detach"], "on a detached HEAD, not main")],
)
def test_a_home_behind_and_off_main_is_offered_no_command(tmp_path, switch, where, diverged):
    home, upstream = make_home_clone(tmp_path)
    subprocess.run(["git", "-C", str(home), "switch", "--quiet", *switch], check=True)
    if diverged:
        commit(home, "local")
    commit(upstream, "second")
    fetch_from(home, upstream)

    check = setup_check.check_claude_home(home, None)

    assert check.status == "warn"
    assert where in check.detail
    assert ("a fast-forward cannot settle it" in check.detail) is diverged
    assert check.fix == ""


def test_missing_tools(tmp_path):
    def which(tool: str) -> str | None:
        return None if tool in ("gh", "pnpm") else f"/bin/{tool}"

    assert setup_check.check_tools(which).detail == "not on PATH: gh"


def without_claude_sync(tool: str) -> str | None:
    return None if tool == "claude-sync" else f"/bin/{tool}"


def with_claude_sync(tool: str) -> str | None:
    return f"/bin/{tool}"


def test_claude_sync_only_warns_without_the_command_and_the_lock(tmp_path):
    check = setup_check.check_claude_sync(tmp_path, which=without_claude_sync)

    assert check.status == "warn"
    assert "https://github.com/DiracSpace/ClaudeSync" in check.detail
    assert check.fix.startswith("install ")
    assert check.fix.endswith("claude-sync update")


@pytest.mark.parametrize("mirrored", [True, False])
def test_claude_sync_only_warns_without_the_command_whatever_the_lock_lists(tmp_path, mirrored):
    lock = {"repositories": {"owner": {"mirror": "external/Owner/.claude", "files": {"agents/a.md": "sha"}}}}
    (tmp_path / "claude-sync.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    if mirrored:
        (tmp_path / "external" / "Owner" / ".claude" / "agents").mkdir(parents=True)
        (tmp_path / "external" / "Owner" / ".claude" / "agents" / "a.md").write_text("", encoding="utf-8")

    check = setup_check.check_claude_sync(tmp_path, which=without_claude_sync)

    assert check.status == "warn"
    assert "https://github.com/DiracSpace/ClaudeSync" in check.detail
    assert check.fix.startswith("install ")
    assert ("owner: agents/a.md" in check.detail) is not mirrored


def test_claude_sync_only_warns_before_the_first_update(tmp_path):
    check = setup_check.check_claude_sync(tmp_path, which=with_claude_sync)

    assert check.status == "warn"
    assert "expected until the first claude-sync update" in check.detail
    assert "https://github.com/DiracSpace/ClaudeSync" in check.detail
    assert check.fix == "claude-sync update"


def test_claude_sync_needs_a_lock_it_can_read(tmp_path):
    (tmp_path / "claude-sync.lock.json").write_text("{", encoding="utf-8")

    assert setup_check.check_claude_sync(tmp_path, which=with_claude_sync).status == "needed"


@pytest.mark.parametrize(
    "text", ["[]", '{"repositories": []}', '{"repositories": {"o": null}}', '{"repositories": {"o": {"files": 5}}}']
)
@pytest.mark.parametrize(("which", "status"), [(with_claude_sync, "needed"), (without_claude_sync, "warn")])
def test_claude_sync_treats_a_lock_of_the_wrong_shape_as_unreadable(tmp_path, text, which, status):
    (tmp_path / "claude-sync.lock.json").write_text(text, encoding="utf-8")

    assert setup_check.check_claude_sync(tmp_path, which=which).status == status


def test_claude_sync_reports_files_that_are_not_active(tmp_path):
    mirror = tmp_path / "external" / "Owner" / ".claude"
    (mirror / "rules").mkdir(parents=True)
    (mirror / "rules" / "a.md").write_text("", encoding="utf-8")
    lock = {"repositories": {"owner": {"mirror": "external/Owner/.claude", "files": {"rules/a.md": "sha"}}}}
    (tmp_path / "claude-sync.lock.json").write_text(json.dumps(lock), encoding="utf-8")

    missing = setup_check.check_claude_sync(tmp_path, which=with_claude_sync)
    (tmp_path / "rules" / "external" / "owner").mkdir(parents=True)
    (tmp_path / "rules" / "external" / "owner" / "a.md").write_text("", encoding="utf-8")

    assert missing.status == "needed"
    assert "rules/external/owner/a.md" in missing.detail
    assert setup_check.check_claude_sync(tmp_path, which=with_claude_sync).status == "ready"


def test_check_prints_every_area_as_json(tmp_path):
    code, output = setup_check.run(["check", "--json"], {"CLAUDE_CONFIG_DIR": str(tmp_path)})

    names = [check["name"] for check in json.loads(output)]
    assert code == 0
    assert names == [
        "claude-home",
        "tools",
        "workspace-root",
        "vault-clone",
        "worlds-file",
        "vault-notes",
        "world-hooks",
        "install-gate",
        "public-guard",
        "conventions",
        "plugins",
        "vault-plugins",
        "claude-sync",
        "clones",
        "remote-env",
    ]


def tailscale_runner(state: str):
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, json.dumps({"BackendState": state}), "")

    return run


def test_remote_env_is_ready_with_tailscale_running_and_secret_tool():
    check = setup_check.check_remote_env(
        "Linux", which=lambda tool: f"/usr/bin/{tool}", runner=tailscale_runner("Running")
    )

    assert check.status == "ready"


def test_remote_env_warns_when_tailscale_is_missing():
    check = setup_check.check_remote_env("Windows", which=lambda tool: None, runner=tailscale_runner("Running"))

    assert check.status == "warn"
    assert "tailscale is not on PATH" in check.detail


def test_remote_env_warns_when_tailscale_is_stopped():
    check = setup_check.check_remote_env("Windows", which=lambda tool: "/bin/x", runner=tailscale_runner("Stopped"))

    assert check.status == "warn"
    assert check.fix == "tailscale up"


def test_remote_env_warns_without_secret_tool_on_linux():
    def which(tool):
        return "/usr/bin/tailscale" if tool == "tailscale" else None

    check = setup_check.check_remote_env("Linux", which=which, runner=tailscale_runner("Running"))

    assert "secret-tool is not on PATH" in check.detail


def write_marketplace(home: Path) -> None:
    (home / ".claude-plugin").mkdir(parents=True)
    manifest = {"name": "mine", "plugins": [{"name": "work"}, {"name": "finance"}]}
    (home / ".claude-plugin" / "marketplace.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_plugins_warns_with_the_install_commands_when_none_is_enabled(tmp_path):
    write_marketplace(tmp_path)

    check = setup_check.check_plugins({}, tmp_path)

    assert check.status == "warn"
    assert "work, finance not enabled" in check.detail
    assert "marketplace add" in check.fix
    assert "claude plugin install work@mine" in check.fix


def test_plugins_skips_the_marketplace_add_once_it_is_known(tmp_path):
    write_marketplace(tmp_path)
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "known_marketplaces.json").write_text('{"mine": {}}', encoding="utf-8")

    check = setup_check.check_plugins({"enabledPlugins": {"work@mine": True}}, tmp_path)

    assert "marketplace add" not in check.fix
    assert check.fix == "claude plugin install finance@mine"


def test_plugins_is_ready_when_every_plugin_is_enabled(tmp_path):
    write_marketplace(tmp_path)

    check = setup_check.check_plugins({"enabledPlugins": {"work@mine": True, "finance@mine": True}}, tmp_path)

    assert check.status == "ready"


def test_plugins_warns_when_the_manifest_cannot_be_read(tmp_path):
    check = setup_check.check_plugins({}, tmp_path)

    assert check.status == "warn"
    assert "cannot read" in check.detail


def test_plugins_ignores_a_marketplace_name_inside_another_entry(tmp_path):
    write_marketplace(tmp_path)
    (tmp_path / "plugins").mkdir()
    other = {"other": {"installLocation": "C:/x/mine"}}
    (tmp_path / "plugins" / "known_marketplaces.json").write_text(json.dumps(other), encoding="utf-8")

    check = setup_check.check_plugins({}, tmp_path)

    assert "marketplace add" in check.fix


def test_plugins_tells_a_disabled_plugin_to_enable_not_install(tmp_path):
    write_marketplace(tmp_path)

    check = setup_check.check_plugins({"enabledPlugins": {"work@mine": False, "finance@mine": True}}, tmp_path)

    assert "claude plugin enable work@mine" in check.fix
    assert "install" not in check.fix


def test_plugins_treats_a_non_dict_enabled_plugins_as_empty(tmp_path):
    write_marketplace(tmp_path)

    check = setup_check.check_plugins({"enabledPlugins": ["work@mine"]}, tmp_path)

    assert check.status == "warn"


def write_vault_marketplace(root: Path) -> Path:
    make_vault_clone(root)
    folder: Path = root / "Personal-Vault" / "Workspace" / "claude-plugins"
    (folder / ".claude-plugin").mkdir(parents=True)
    manifest = {"name": "private", "plugins": [{"name": "servers"}]}
    (folder / ".claude-plugin" / "marketplace.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def test_vault_plugins_are_unknown_without_a_root_folder(tmp_path):
    check = setup_check.check_vault_plugins({}, tmp_path, None)

    assert check.status == "needed"


def test_vault_plugins_are_unknown_until_the_vault_is_cloned(tmp_path):
    check = setup_check.check_vault_plugins({}, tmp_path, tmp_path)

    assert check.status == "warn"
    assert "until the Vault is cloned" in check.detail


def test_vault_plugins_are_not_offered_from_a_folder_that_is_not_the_vault(tmp_path):
    folder: Path = tmp_path / "Personal-Vault" / "Workspace" / "claude-plugins" / ".claude-plugin"
    folder.mkdir(parents=True)
    (folder / "marketplace.json").write_text('{"name": "other", "plugins": [{"name": "x"}]}', encoding="utf-8")

    check = setup_check.check_vault_plugins({}, tmp_path, tmp_path)

    assert check.status == "warn"
    assert check.fix == ""


def test_vault_plugins_is_ready_when_the_vault_ships_none(tmp_path):
    make_vault_clone(tmp_path)

    check = setup_check.check_vault_plugins({}, tmp_path, tmp_path)

    assert check.status == "ready"
    assert "ships no plugins" in check.detail


def test_vault_plugins_offers_the_vault_marketplace_and_its_plugins(tmp_path):
    folder = write_vault_marketplace(tmp_path)

    check = setup_check.check_vault_plugins({}, tmp_path / "home", tmp_path)

    assert (check.name, check.status) == ("vault-plugins", "warn")
    assert check.fix == f'claude plugin marketplace add "{folder}"; claude plugin install servers@private'


def test_vault_plugins_is_ready_when_every_one_is_enabled(tmp_path):
    write_vault_marketplace(tmp_path)

    check = setup_check.check_vault_plugins({"enabledPlugins": {"servers@private": True}}, tmp_path, tmp_path)

    assert (check.name, check.status) == ("vault-plugins", "ready")
