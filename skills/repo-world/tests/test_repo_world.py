import json
import os
import shlex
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


READY_HOOKS = {
    "hooks": {
        "PreToolUse": [{"hooks": [{"type": "command", "command": "uv run --script install_gate.py"}]}],
        "SubagentStart": [{"hooks": [{"type": "command", "command": "uv run --script repo_world.py x"}]}],
        "CwdChanged": [{"hooks": [{"type": "command", "command": "uv run --script repo_world.py y"}]}],
    }
}


def ready_machine(tmp_path: Path) -> dict[str, str]:
    """A workspace root with a worlds file and Vault notes, and a Claude home with every hook registered."""
    root = tmp_path / "workspace"
    (root / "Personal-Vault" / "Workspace").mkdir(parents=True)
    (root / "Personal-Vault" / "Workspace" / "worlds.env").write_text(WORLDS_FILE, encoding="utf-8")
    for folder in ("EdWire", "Constelutions"):
        notes = root / "Personal-Vault" / folder / "Architecture"
        notes.mkdir(parents=True)
        (notes / "overview.md").write_text(f"# {folder}: overview\n", encoding="utf-8")
        (notes / "ubiquitous-language.md").write_text("# Glossary\n", encoding="utf-8")
    home = tmp_path / "claude-home"
    (home / "docs" / "constelutions" / "architecture").mkdir(parents=True)
    (home / "settings.json").write_text(json.dumps(READY_HOOKS), encoding="utf-8")
    return {"CLAUDE_WORKSPACE_ROOT": str(root), "CLAUDE_CONFIG_DIR": str(home)}


def payload(directory: Path, source: str = "startup") -> str:
    return json.dumps({"cwd": str(directory), "source": source})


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
        tmp_path / "Proyectos" / "constelutions" / "site", "git@github-diracspace:DiracSpace/x"
    )

    assert repo_world.detect_world(repository, tmp_path / "Proyectos") == (
        "constelutions",
        "folder Proyectos/constelutions",
    )


def test_a_world_folder_outside_the_root_is_not_detected_by_folder(tmp_path):
    repository = make_repository(tmp_path / "Documents" / "constelutions" / "site")

    assert repo_world.detect_world(repository, tmp_path / "Proyectos") is None


def test_the_workspace_root_comes_from_the_environment(tmp_path):
    assert repo_world.workspace_root({"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}) == tmp_path
    assert repo_world.workspace_root({}) == Path.home() / "Documents"
    assert repo_world.default_worlds_file({"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}) == (
        tmp_path / "Personal-Vault" / "Workspace" / "worlds.env"
    )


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

    detected = repo_world.detect_world(repository, tmp_path / "root")

    assert detected is not None and detected[0] == world


def test_detect_returns_nothing_for_an_unknown_owner(tmp_path):
    repository = make_repository(tmp_path / "repo", "git@github.com:someone-else/repo.git")

    assert repo_world.detect_world(repository, tmp_path / "root") is None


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
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "edwire" / "repo")
    repo_world.stamp(repository, "edwire", worlds_file(tmp_path), {}, dry_run=False)

    context, notice = repo_world.session_context(payload(repository), environ)

    assert "- claude.world = edwire (local)" in context
    assert "- claude.github-account = work-account (local)" in context
    assert "Setup gaps" not in context
    assert notice == ""


def test_session_context_gives_the_world_bootstrap_with_absolute_paths(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    (repository / "CONTEXT.md").write_text("# Context\n", encoding="utf-8")
    vault = tmp_path / "workspace" / "Personal-Vault" / "Constelutions" / "Architecture"

    context, _ = repo_world.session_context(payload(repository), environ)

    assert "World bootstrap for constelutions (detected by folder workspace/constelutions" in context
    assert f"{vault}/" in context
    assert "  - overview.md: Constelutions: overview" in context
    assert f"read {vault / 'overview.md'}, {vault / 'ubiquitous-language.md'}, {repository / 'CONTEXT.md'}" in context
    assert "Plan mode does not skip this." in context
    assert str(Path("rules/startup/components.md")) in context


def test_bootstrap_names_the_worlds_environments_and_tiers(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    descriptor = tmp_path / "workspace" / "Personal-Vault" / "Constelutions" / "environments.json"
    descriptor.write_text(
        json.dumps(
            {
                "environments": {
                    "local": {"tier": "local"},
                    "production": {"tier": "production", "targets": {"logs": {}}},
                }
            }
        ),
        encoding="utf-8",
    )

    context, _ = repo_world.session_context(payload(repository), environ)

    assert (
        "- Environments: local (local), production (production: logs). Reach them only through the remote-env skill"
        in (context)
    )


def test_bootstrap_has_no_environments_line_without_a_descriptor(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")

    context, _ = repo_world.session_context(payload(repository), environ)

    assert "Environments:" not in context


def test_bootstrap_flags_an_invalid_descriptor(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    descriptor = tmp_path / "workspace" / "Personal-Vault" / "Constelutions" / "environments.json"
    descriptor.write_text("{not json", encoding="utf-8")

    context, _ = repo_world.session_context(payload(repository), environ)

    assert "is not valid; run the remote-env skill's `check`" in context


def test_session_context_says_when_the_world_is_unknown(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "misc" / "repo")

    context, notice = repo_world.session_context(payload(repository), environ)

    assert "World bootstrap: the world is unknown" in context
    assert "ask the user which world" in context
    assert "no claude.world" in notice


def test_an_unconnected_repository_warns_the_user_and_asks_first(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(
        tmp_path / "workspace" / "constelutions" / "FincaApp", "git@github-personal:Constelutions/FincaApp.git"
    )

    context, notice = repo_world.session_context(payload(repository), environ)

    assert notice.startswith("FincaApp is not fully set up (no claude.world (detected constelutions by folder")
    assert "no user.email" in notice
    assert notice.endswith("Claude will offer /repo-world constelutions.")
    assert "In your first reply, before any other work, raise these with AskUserQuestion" in context


def test_gaps_are_not_raised_again_after_compaction(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")

    context, notice = repo_world.session_context(payload(repository, "compact"), environ)

    assert notice == ""
    assert "don't raise them again" in context
    assert "World bootstrap for constelutions" in context


def test_a_github_account_in_the_worlds_file_but_not_the_repository_is_a_gap(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "edwire" / "repo")
    subprocess.run(["git", "-C", str(repository), "config", "--local", "claude.world", "edwire"], check=True)
    subprocess.run(["git", "-C", str(repository), "config", "--local", "user.email", "w@example.test"], check=True)

    _, notice = repo_world.session_context(payload(repository), environ)

    assert "no claude.github-account, though the worlds file has one for edwire" in notice


def test_a_repository_outside_the_root_and_missing_vault_notes_are_gaps(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "elsewhere" / "repo", "git@github.com:EdGraph-Private/x.git")
    vault = tmp_path / "workspace" / "Personal-Vault" / "EdWire" / "Architecture"
    for note in vault.iterdir():
        note.unlink()
    vault.rmdir()

    _, notice = repo_world.session_context(payload(repository), environ)

    assert f"no Vault notes at {vault}" in notice
    assert "the repository is outside the workspace root" in notice


def test_machine_gaps_point_at_setup(tmp_path, monkeypatch):
    # Without a workspace root the script falls back to the home folder, which on a ready machine has a worlds file.
    monkeypatch.setattr(repo_world.Path, "home", lambda: tmp_path / "home")
    repository = make_repository(tmp_path / "repo")
    environ = {"CLAUDE_CONFIG_DIR": str(tmp_path / "empty-home")}

    context, notice = repo_world.session_context(payload(repository), environ)

    assert "CLAUDE_WORKSPACE_ROOT is not set" in notice
    assert "no worlds file at" in notice
    assert "the package install gate hook is not registered" in notice
    assert notice.endswith("Run /setup.")
    assert "run /setup now or later" in context


def test_outside_a_repository_the_bootstrap_says_no_world_applies(tmp_path):
    environ = ready_machine(tmp_path)
    set_worlds_file(environ, "")

    context, notice = repo_world.session_context(payload(tmp_path), environ)

    assert context == f"World bootstrap: {tmp_path} is not a git repository, so no world applies."
    assert notice == ""


def test_outside_a_repository_machine_gaps_are_still_reported(tmp_path):
    context, notice = repo_world.session_context(payload(tmp_path), {"CLAUDE_CONFIG_DIR": str(tmp_path / "x")})

    assert "Setup gaps" in context
    assert "Run /setup." in notice


def set_worlds_file(environ: dict[str, str], text: str) -> None:
    repo_world.default_worlds_file(environ).write_text(text, encoding="utf-8")


def pointer_command() -> str:
    return f'`uv run --script "{repo_world.SCRIPT.as_posix()}" ticket-context`'


def test_session_context_points_to_ticket_context_with_the_worlds_other_name(tmp_path):
    environ = ready_machine(tmp_path)
    set_worlds_file(environ, "CONSTELUTIONS_TICKET_CONTEXT=beta\n")
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    subprocess.run(
        ["git", "-C", str(repository), "config", "--local", "claude.ticket-context", "constelutions/app"], check=True
    )

    context, _ = repo_world.session_context(payload(repository), environ)

    command = pointer_command()
    assert (
        "- Ticket skills may call `constelutions` `beta`."
        f" Before the first ticket skill, run {command} and follow what it says."
    ) in context.splitlines()
    assert context.index("Before the first ticket skill") < context.index("World bootstrap for")
    assert "git config --local claude.ticket-context" not in context


def test_a_world_with_one_name_gets_the_pointer_without_another_name(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "personal" / "app")

    context, _ = repo_world.session_context(payload(repository), environ)

    assert f"- Before the first ticket skill, run {pointer_command()} and follow what it says." in context.splitlines()
    assert "Ticket skills may" not in context


def test_outside_a_repository_the_pointer_lists_the_worlds_with_two_names(tmp_path):
    environ = ready_machine(tmp_path)
    set_worlds_file(environ, "EDWIRE_TICKET_CONTEXT=alpha\nPERSONAL_TICKET_CONTEXT=personal\n")

    context, _ = repo_world.session_context(payload(tmp_path), environ)

    command = pointer_command().removesuffix("`") + " --world <world>`"
    assert (
        "- Ticket skills may use another name for a world: `alpha` for `edwire`."
        f" Before the first ticket skill, run {command} and follow what it says."
    ) in context.splitlines()


def test_an_unreadable_worlds_file_costs_the_worlds_other_name_only(tmp_path):
    environ = ready_machine(tmp_path)
    repo_world.default_worlds_file(environ).write_bytes(b"\xff\xfe")
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")

    context, _ = repo_world.session_context(payload(repository), environ)

    assert "World bootstrap for constelutions" in context
    assert "Ticket skills may" not in context


def test_a_long_note_list_is_shortened_and_the_directives_survive(tmp_path):
    environ = ready_machine(tmp_path)
    vault = tmp_path / "workspace" / "Personal-Vault" / "Constelutions" / "Architecture"
    for index in range(200):
        (vault / f"note-{index:03}.md").write_text(f"# {'Long heading ' * 8}\n", encoding="utf-8")
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")

    context, _ = repo_world.session_context(payload(repository), environ)

    assert len(context) < 10_000
    assert "… and 162 more: list the folder" in context
    assert "Plan mode does not skip this." in context
    assert "In your first reply, before any other work" in context


def test_cap_cuts_at_a_line_boundary():
    capped = repo_world.cap("a" * 50 + "\n" + "b" * 50, limit=60)

    assert capped == "a" * 50 + "\n(truncated: list the folders above for the rest)"


def test_subagent_context_names_the_world_and_where_to_look(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    vault = tmp_path / "workspace" / "Personal-Vault" / "Constelutions" / "Architecture"

    context = repo_world.subagent_context(payload(repository), environ)

    assert context.startswith("World: constelutions (detected by folder")
    assert f"- Ubiquitous language: {vault / 'ubiquitous-language.md'}" in context
    assert "label every finding with the component" in context
    assert len(context.splitlines()) <= 12


def test_subagent_context_for_an_unknown_world(tmp_path):
    repository = make_repository(tmp_path / "repo")

    assert repo_world.subagent_context(payload(repository), {}).startswith("World: unknown.")


def test_brief_prints_the_bootstrap(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "edwire" / "repo")

    code, output = repo_world.run(["brief", str(repository)], environ)

    assert code == 0
    assert output.startswith("World bootstrap for edwire")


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
    command = repo_world.hook_command(script=Path("C:/x/repo_world.py"))

    assert repo_world.register_hook(settings, old) is True
    assert repo_world.register_hook(settings, command) is True
    assert repo_world.register_hook(settings, command) is False

    written = json.loads(settings.read_text(encoding="utf-8"))
    assert written["model"] == "opus"
    assert written["hooks"]["SessionStart"] == [
        other,
        {"hooks": [{"type": "command", "command": command, "timeout": 30}]},
    ]


def test_setup_registers_the_session_subagent_and_cwd_hooks(tmp_path):
    settings = tmp_path / "settings.json"

    code, output = repo_world.run(["setup", "--settings", str(settings)], {})

    written = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
    assert code == 0
    assert output.count("Registered") == 3
    assert written["CwdChanged"][0]["hooks"][0]["command"].endswith("cwd-environment")
    assert written["SessionStart"][0]["hooks"][0]["command"].endswith("session-context")
    assert written["SubagentStart"][0]["hooks"][0]["command"].endswith("subagent-context")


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

    context, notice = repo_world.session_context(payload(repository), ready_machine(tmp_path))

    assert "- user.email = global@example.test (global)" in context
    assert "user.email comes from the global config, so it may be another world's identity" in notice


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

    context, _ = repo_world.session_context("", ready_machine(tmp_path))

    assert context.startswith("Repository config for this session")


def test_the_hook_prints_context_and_a_system_message_as_json(tmp_path):
    environ = ready_machine(tmp_path)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "session-context"],
        input=payload(repository),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **environ},
    )

    output = json.loads(result.stdout)
    assert output["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "World bootstrap for constelutions" in output["hookSpecificOutput"]["additionalContext"]
    assert output["systemMessage"].startswith("app is not fully set up")


ACCOUNT_LOOKUP = 'export GH_TOKEN="$(gh auth token --user work-account)"'


def stamped_repository(tmp_path: Path, account: str | None = "work-account") -> Path:
    repository = make_repository(tmp_path / "workspace" / "edwire" / "app")
    if account:
        subprocess.run(
            ["git", "-C", str(repository), "config", "--local", "claude.github-account", account], check=True
        )
    return repository


def test_a_bash_session_gets_a_lookup_line_and_the_account_is_quoted():
    assert repo_world.github_environment_lines("work-account", "ghp_example", windows=False) == [ACCOUNT_LOOKUP]
    assert repo_world.github_environment_lines("a b; rm", "ghp_example", windows=False) == [
        "export GH_TOKEN=\"$(gh auth token --user 'a b; rm')\""
    ]


def test_a_windows_session_gets_the_plain_token():
    assert repo_world.github_environment_lines("work-account", "ghp_example", windows=True) == ["GH_TOKEN=ghp_example"]


@pytest.mark.parametrize(("account", "token"), [(None, None), (None, "ghp_example"), ("work-account", None)])
@pytest.mark.parametrize("windows", [False, True])
def test_without_an_account_or_a_login_the_token_is_cleared(account, token, windows):
    assert repo_world.github_environment_lines(account, token, windows=windows) == ["GH_TOKEN="]


def test_nothing_is_written_without_an_env_file(tmp_path):
    folder = tmp_path / "untouched"
    folder.mkdir()

    repo_world.write_environment({}, ["GH_TOKEN="])

    assert list(folder.iterdir()) == []


def test_the_account_comes_from_the_repository_config(tmp_path):
    assert repo_world.github_account(stamped_repository(tmp_path)) == "work-account"
    assert repo_world.github_account(make_repository(tmp_path / "other")) is None
    assert repo_world.github_account(tmp_path / "missing") is None


def test_the_hook_exports_the_account_and_reports_nothing_when_signed_in(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    monkeypatch.setattr(repo_world, "read_github_token", lambda account: "ghp_example")
    monkeypatch.setattr(repo_world, "IS_WINDOWS", False)

    signed_out = repo_world.export_github_account(
        stamped_repository(tmp_path), {"CLAUDE_ENV_FILE": str(env_file)}, clear_when_unset=False
    )

    assert signed_out is None
    assert env_file.read_text(encoding="utf-8") == ACCOUNT_LOOKUP + "\n"


def test_a_windows_session_exports_the_plain_token(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    monkeypatch.setattr(repo_world, "read_github_token", lambda account: "ghp_example")
    monkeypatch.setattr(repo_world, "IS_WINDOWS", True)

    repo_world.export_github_account(
        stamped_repository(tmp_path), {"CLAUDE_ENV_FILE": str(env_file)}, clear_when_unset=False
    )

    assert env_file.read_text(encoding="utf-8") == "GH_TOKEN=ghp_example\n"


def test_a_missing_login_is_reported_and_a_folder_change_clears_the_token(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    environ = {"CLAUDE_ENV_FILE": str(env_file)}
    monkeypatch.setattr(repo_world, "read_github_token", lambda account: None)

    signed_out = repo_world.export_github_account(stamped_repository(tmp_path), environ, clear_when_unset=True)

    assert signed_out == "work-account"
    assert env_file.read_text(encoding="utf-8") == "GH_TOKEN=\n"


@pytest.mark.parametrize("account", [None, "work-account"])
def test_session_start_leaves_a_user_exported_token_alone(tmp_path, monkeypatch, account):
    env_file = tmp_path / "env"
    monkeypatch.setattr(repo_world, "read_github_token", lambda name: None)

    repo_world.export_github_account(
        stamped_repository(tmp_path, account), {"CLAUDE_ENV_FILE": str(env_file)}, clear_when_unset=False
    )

    assert not env_file.exists()


def test_a_hung_gh_writes_nothing_and_is_not_reported_as_signed_out(tmp_path, monkeypatch):
    env_file = tmp_path / "env"

    def hang(account):
        raise subprocess.TimeoutExpired(["gh"], repo_world.GITHUB_LOOKUP_TIMEOUT_SECONDS)

    monkeypatch.setattr(repo_world, "read_github_token", hang)

    signed_out = repo_world.export_github_account_safely(
        stamped_repository(tmp_path), {"CLAUDE_ENV_FILE": str(env_file)}, clear_when_unset=True
    )

    assert signed_out is None
    assert not env_file.exists()


@pytest.mark.skipif(os.name == "nt", reason="the fake gh is a shell script")
def test_a_failing_env_file_still_gives_the_session_its_bootstrap(tmp_path):
    repository = stamped_repository(tmp_path)
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "session-context"],
        input=payload(repository),
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            **ready_machine(tmp_path),
            **fake_gh(tmp_path),
            "CLAUDE_ENV_FILE": str(tmp_path / "missing-folder" / "env"),
        },
    )

    assert result.returncode == 0
    assert "World bootstrap for edwire" in json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


def test_session_context_asks_for_a_login_when_the_account_is_signed_out(tmp_path):
    repository = stamped_repository(tmp_path)

    context, notice = repo_world.session_context(payload(repository), ready_machine(tmp_path), "work-account")

    assert "! gh auth login --hostname github.com --git-protocol ssh --web" in context
    assert "Before the first gh call" in context
    assert notice.startswith("gh is not signed in as work-account.")


def test_session_context_stays_quiet_when_the_account_is_signed_in(tmp_path):
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    _, notice = repo_world.session_context(payload(repository), ready_machine(tmp_path))

    assert "gh is not signed in" not in notice


def fake_gh(tmp_path: Path) -> dict[str, str]:
    """A `gh` that knows one invented account, so the hook can run as a subprocess without the real one."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text('#!/bin/sh\n[ "$4" = "work-account" ] && echo ghp_example || exit 1\n', encoding="utf-8")
    gh.chmod(0o755)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


@pytest.mark.skipif(os.name == "nt", reason="the fake gh is a shell script")
def test_the_session_hook_never_prints_the_token(tmp_path):
    env_file = tmp_path / "env"
    repository = stamped_repository(tmp_path)
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "session-context"],
        input=payload(repository),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **ready_machine(tmp_path), **fake_gh(tmp_path), "CLAUDE_ENV_FILE": str(env_file)},
    )

    assert result.returncode == 0
    assert "ghp_example" not in result.stdout + result.stderr
    assert "ghp_example" not in env_file.read_text(encoding="utf-8")
    assert env_file.read_text(encoding="utf-8") == ACCOUNT_LOOKUP + "\n"


@pytest.mark.skipif(os.name == "nt", reason="the fake gh is a shell script")
def test_the_cwd_hook_switches_and_clears_the_account(tmp_path):
    env_file = tmp_path / "env"
    environ = {**os.environ, **fake_gh(tmp_path), "CLAUDE_ENV_FILE": str(env_file)}
    folders = [stamped_repository(tmp_path), make_repository(tmp_path / "plain"), tmp_path / "missing"]

    for folder in folders:
        result = subprocess.run(
            [sys.executable, str(repo_world.SCRIPT), "cwd-environment"],
            input=json.dumps({"new_cwd": str(folder)}),
            capture_output=True,
            text=True,
            check=False,
            env=environ,
        )
        assert (result.returncode, result.stdout) == (0, "")

    assert env_file.read_text(encoding="utf-8").splitlines() == [ACCOUNT_LOOKUP, "GH_TOKEN=", "GH_TOKEN="]


@pytest.mark.skipif(os.name == "nt", reason="the fake gh is a shell script")
def test_the_cwd_hook_tells_the_user_when_the_new_folders_account_is_signed_out(tmp_path):
    repository = stamped_repository(tmp_path, "other-account")
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "cwd-environment"],
        input=json.dumps({"new_cwd": str(repository)}),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **fake_gh(tmp_path), "CLAUDE_ENV_FILE": str(tmp_path / "env")},
    )

    assert result.returncode == 0
    assert "not signed in as other-account" in json.loads(result.stdout)["systemMessage"]


def test_the_cwd_hook_exits_cleanly_on_bad_input():
    result = subprocess.run(
        [sys.executable, str(repo_world.SCRIPT), "cwd-environment"],
        input="{not json",
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode, result.stdout) == (0, "")


def ticket_machine(tmp_path: Path, *namespaces: str, saved: str | None = None) -> tuple[dict[str, str], Path]:
    """A clone of a world the ticket skills also call `beta`, and a ticket home holding the given namespaces."""
    environ = ready_machine(tmp_path)
    set_worlds_file(environ, "CONSTELUTIONS_TICKET_CONTEXT=beta\n")
    environ["SDLC_HOME"] = str(tmp_path / "sdlc")
    for namespace in namespaces:
        (tmp_path / "sdlc" / namespace).mkdir(parents=True)
    repository = make_repository(tmp_path / "workspace" / "constelutions" / "app")
    values = {"claude.world": "constelutions", "claude.ticket-context": saved}
    for key, value in values.items():
        if value:
            subprocess.run(["git", "-C", str(repository), "config", "--local", key, value], check=True)
    return environ, repository


def save_command(repository: Path, value: str) -> str:
    return f"`git -C {shlex.quote(repository.resolve().as_posix())} config --local claude.ticket-context {value}`"


def ticket_context(environ: dict[str, str], *arguments: str) -> str:
    code, output = repo_world.run(["ticket-context", *arguments], environ)
    assert code == 0, output
    return output


def test_a_saved_name_the_ticket_skills_have_is_used_without_asking(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta/app", saved="beta/app")

    output = ticket_context(environ, str(repository))

    assert output == "Ticket skills: use `beta/app`, saved in this clone. Nothing to ask."


def test_with_no_saved_name_it_asks_to_use_the_one_the_ticket_skills_have(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta")

    output = ticket_context(environ, str(repository))

    assert output.splitlines() == [
        "Ask the user, and wait for a yes: this repository is `constelutions`, which the ticket skills here call"
        " `beta`. Use `beta`?",
        f"After a yes: {save_command(repository, 'beta')}",
    ]
    assert local(repository, "claude.ticket-context") is None


def test_a_saved_name_the_ticket_skills_do_not_have_is_offered_an_update(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta/app", saved="constelutions/app")

    output = ticket_context(environ, str(repository))

    assert output.splitlines() == [
        "Ask the user, and wait for a yes: this clone holds `constelutions/app`, which the ticket skills here do not"
        " have. They call this world `beta`. Use `beta/app`?",
        f"After a yes: {save_command(repository, 'beta/app')}",
    ]
    assert local(repository, "claude.ticket-context") == "constelutions/app"


def test_when_the_ticket_skills_have_neither_name_it_proposes_setting_up_the_generic_one(tmp_path):
    environ, repository = ticket_machine(tmp_path, "elsewhere")

    output = ticket_context(environ, str(repository))

    assert output.splitlines() == [
        "Ask the user, and wait for a yes: the ticket skills here have neither `beta` nor `constelutions` for this"
        " world. Set up `beta` with /sdlc:setup?",
        f"After a yes, and once it is set up: {save_command(repository, 'beta')}",
    ]


def test_when_the_ticket_skills_have_both_names_it_proposes_the_generic_one_and_mentions_the_other(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta", "constelutions")

    output = ticket_context(environ, str(repository))

    assert output.splitlines()[0] == (
        "Ask the user, and wait for a yes: this repository is `constelutions`, which the ticket skills here call"
        " `beta`. Use `beta`? `constelutions` also exists there."
    )


def test_outside_a_repository_it_proposes_the_same_name_with_nothing_to_save(tmp_path):
    environ, _ = ticket_machine(tmp_path, "beta")
    folder = tmp_path / "workspace" / "constelutions" / "notes"
    folder.mkdir()

    output = ticket_context(environ, str(folder))

    assert output == (
        "Ask the user, and wait for a yes: this folder is `constelutions`, which the ticket skills here call `beta`."
        " Use `beta`?\nThere is no clone to save it in, so ask once per session."
    )


def test_outside_the_workspace_the_world_can_be_named(tmp_path):
    environ, _ = ticket_machine(tmp_path, "beta")

    output = ticket_context(environ, str(tmp_path), "--world", "constelutions")

    assert "which the ticket skills here call `beta`" in output


def test_an_unknown_world_is_stated_and_does_not_fail(tmp_path):
    environ, _ = ticket_machine(tmp_path, "beta")

    output = ticket_context(environ, str(tmp_path))

    assert output == "Ticket skills: no world is known for this folder. Ask the user which one, then pass --world."


def test_an_unreadable_worlds_file_is_stated_and_does_not_fail(tmp_path):
    environ, repository = ticket_machine(tmp_path, "constelutions")
    repo_world.default_worlds_file(environ).write_bytes(b"\xff\xfe")

    output = ticket_context(environ, str(repository))

    assert output.startswith("Ticket skills: cannot read the worlds file")
    assert "the ticket skills here have it under that name. Use `constelutions`?" in output


def test_when_only_the_worlds_own_name_exists_the_question_says_it_is_not_under_the_other(tmp_path):
    environ, repository = ticket_machine(tmp_path, "constelutions")

    output = ticket_context(environ, str(repository))

    assert output.splitlines()[0] == (
        "Ask the user, and wait for a yes: this repository is `constelutions`, and the ticket skills here have it"
        " under that name, not `beta`. Use `constelutions`?"
    )


def test_a_proposed_product_the_ticket_skills_lack_is_left_out_and_said(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta")
    set_worlds_file(environ, "CONSTELUTIONS_TICKET_CONTEXT=beta/app\n")

    output = ticket_context(environ, str(repository))

    assert output.splitlines() == [
        "Ask the user, and wait for a yes: this repository is `constelutions`, which the ticket skills here call"
        " `beta`. They have no `beta/app`. Use `beta`?",
        f"After a yes: {save_command(repository, 'beta')}",
    ]


def test_a_proposed_product_the_ticket_skills_have_is_kept(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta/app")
    set_worlds_file(environ, "CONSTELUTIONS_TICKET_CONTEXT=beta/app\n")

    output = ticket_context(environ, str(repository))

    assert "Use `beta/app`?" in output


def test_a_saved_product_the_ticket_skills_lack_is_offered_an_update(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta", saved="beta/app")

    output = ticket_context(environ, str(repository))

    assert output.splitlines() == [
        "Ask the user, and wait for a yes: this clone holds `beta/app`, which the ticket skills here do not"
        " have. They call this world `beta`. Use `beta`?",
        f"After a yes: {save_command(repository, 'beta')}",
    ]


def test_the_default_product_needs_no_folder(tmp_path):
    environ, repository = ticket_machine(tmp_path, "beta", saved="beta/default")

    output = ticket_context(environ, str(repository))

    assert output == "Ticket skills: use `beta/default`, saved in this clone. Nothing to ask."


@pytest.mark.parametrize("with_another_name", [True, False])
def test_a_repository_with_no_known_world_is_still_pointed_to_ticket_context(tmp_path, with_another_name):
    environ = ready_machine(tmp_path)
    set_worlds_file(environ, "EDWIRE_TICKET_CONTEXT=alpha\n" if with_another_name else "")
    repository = make_repository(tmp_path / "elsewhere")

    context, _ = repo_world.session_context(payload(repository), environ)

    lead = "Ticket skills may use another name for a world: `alpha` for `edwire`. " if with_another_name else ""
    command = pointer_command().removesuffix("`") + " --world <world>`"
    assert f"- {lead}Before the first ticket skill, run {command} and follow what it says." in context.splitlines()


def test_without_sdlc_home_the_ticket_skills_folder_is_in_the_users_home(tmp_path):
    environ, repository = ticket_machine(tmp_path)
    del environ["SDLC_HOME"]
    environ["HOME"] = environ["USERPROFILE"] = str(tmp_path / "user")
    (tmp_path / "user" / ".sdlc" / "beta").mkdir(parents=True)

    output = ticket_context(environ, str(repository))

    assert "which the ticket skills here call `beta`. Use `beta`?" in output
