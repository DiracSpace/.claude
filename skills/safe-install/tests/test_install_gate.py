import io
import json
from datetime import UTC, datetime
from pathlib import Path

import install_gate
import pytest
from guard_helpers import Router, no_sleep, place_lockfile
from lockfiles import PYPI, Package
from store import Store, lockfile_stamp_key, package_stamp_key

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
OLD = "2024-01-01T00:00:00Z"


def actions(command: str, cwd: Path, *, powershell: bool = False) -> list[tuple]:
    return [
        (gate.action, gate.post_check, tuple(p.key for p in gate.packages))
        for gate in install_gate.gates(command, cwd, powershell=powershell)
    ]


ALLOW = ("allow", False, ())
RESOLVE = ("allow", True, ())
LOCKFILE = ("lockfile", False, ())
DENY = ("deny", False, ())
MALWARE = ("malware", False, ())


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git status", []),
        ("pnpm --version", [ALLOW]),
        ("pnpm run build", [ALLOW]),
        ("pnpm", [DENY]),
        ("pnpm install", [DENY]),
        ("pnpm i --frozen-lockfile", [LOCKFILE]),
        ("pnpm add zod", [DENY]),
        ("pnpm add zod -D --lockfile-only", [RESOLVE]),
        ("pnpm -C web install --lockfile-only", [RESOLVE]),
        ("pnpm update --lockfile-only", [RESOLVE]),
        ("pnpm add -g typescript", [DENY]),
        ("pnpm add -g typescript@5.4.5", [("packages", False, ("npm:typescript@5.4.5",))]),
        ("pnpm dlx create-vite", [DENY]),
        ("pnpm dlx create-vite@5.2.0 app", [("packages", False, ("npm:create-vite@5.2.0",))]),
        ("npx cowsay", [DENY]),
        ("npx @scope/tool@1.0.0", [("packages", False, ("npm:@scope/tool@1.0.0",))]),
        ("npm install", [DENY]),
        ("npm ci", [DENY]),
        ("npm test", [ALLOW]),
        ("yarn add react", [DENY]),
        ("uv lock", [RESOLVE]),
        ("uv add httpx --no-sync", [RESOLVE]),
        ("uv add httpx", [DENY]),
        ("uv sync", [DENY]),
        ("uv sync --locked", [LOCKFILE]),
        ("uv run pytest", [MALWARE]),
        ("uv run --no-project tool.py", [ALLOW]),
        ("uv run --script tool.py", [ALLOW]),
        ("uv run --script ~/.claude/skills/safe-install/scripts/package_guard.py check uv.lock", []),
        ("uv pip install requests", [DENY]),
        ("uv pip install requests==2.32.3", [("packages", False, ("PyPI:requests@2.32.3",))]),
        ("uv pip install -r requirements.txt", [DENY]),
        ("pip install 'black[d]==24.4.2'", [("packages", False, ("PyPI:black@24.4.2",))]),
        ("python -m pip install rich", [DENY]),
        ("uvx ruff check", [DENY]),
        ("uvx ruff@0.6.0 check", [("packages", False, ("PyPI:ruff@0.6.0",))]),
        ("uvx --from httpie==3.2.2 http", [("packages", False, ("PyPI:httpie@3.2.2",))]),
        ("uv tool install ruff", [DENY]),
        ("pipx install poetry==1.8.3", [("packages", False, ("PyPI:poetry@1.8.3",))]),
        ("dart pub get", [RESOLVE]),
        ("flutter pub add http", [RESOLVE]),
        ("dart pub global activate fvm", [DENY]),
        ("dart pub global activate fvm 3.1.0", [("packages", False, ("Pub:fvm@3.1.0",))]),
        ("dotnet restore", [RESOLVE]),
        ("dotnet add package Serilog", [RESOLVE]),
        ("dotnet add src/Api.csproj package Serilog", [RESOLVE]),
        ("dotnet build", [MALWARE]),
        ("dotnet test --no-build", [MALWARE]),
        ("dotnet --info", [ALLOW]),
        ("flutter run", [MALWARE]),
        ("dart compile exe bin/main.dart", [MALWARE]),
        ("dotnet tool install -g dotnet-ef", [DENY]),
        ("dotnet tool install -g dotnet-ef --version 8.0.4", [("packages", False, ("NuGet:dotnet-ef@8.0.4",))]),
        ("cd web && pnpm add zod && pnpm install --frozen-lockfile", [DENY, LOCKFILE]),
        ("echo hi | pnpm install", [DENY]),
        ("CI=1 pnpm add zod", [DENY]),
        ("env CI=1 pnpm add zod", [DENY]),
        ("true & pnpm add zod", [DENY]),
        ("pnpm install --frozen-lockfile 2>&1", [LOCKFILE]),
        ("(cd web && pnpm add zod)", [DENY]),
        ("echo $(pnpm add zod)", [DENY]),
        ("echo `pnpm add zod`", [DENY]),
        ('echo "$(pnpm add zod)"', [DENY]),
        ("bash -c 'pnpm add zod'", [DENY]),
        ("echo 'pnpm add zod; uv sync'", []),
        ("sed -i 's|`pnpm add zod`|x|' notes.md", []),
        ("echo pnpm add zod \\; ls", []),
        ("pn add zod", [DENY]),
        ("pnx cowsay", [DENY]),
        ("pnpx cowsay@1.6.0", [("packages", False, ("npm:cowsay@1.6.0",))]),
        ("pnpm create vite", [DENY]),
        ("npm init", [ALLOW]),
        ("npm init vite", [DENY]),
        ("npm cit", [DENY]),
        ("yarn create vite", [DENY]),
        ("uv run --with rich pytest", [DENY, MALWARE]),
        ("uv run --with rich==13.7.1 pytest", [("packages", False, ("PyPI:rich@13.7.1",)), MALWARE]),
        ("uv run --no-project --with=rich==13.7.1 x.py", [("packages", False, ("PyPI:rich@13.7.1",))]),
        ("uv run --with-requirements r.txt pytest", [DENY]),
        ("uvx --with rich ruff@0.6.0", [DENY]),
        ("uvx --with rich==13.7.1 ruff@0.6.0", [("packages", False, ("PyPI:ruff@0.6.0", "PyPI:rich@13.7.1"))]),
        ("uv pip sync requirements.txt", [DENY]),
        ("uv run --script ./package_guard.py check uv.lock", []),
        ("pnpm add evil package_guard.py", [DENY]),
        ("dotnet tool restore", [LOCKFILE]),
        ("dotnet new install Avalonia.Templates", [DENY]),
        (
            "dotnet new install Avalonia.Templates::11.0.10",
            [("packages", False, ("NuGet:Avalonia.Templates@11.0.10",))],
        ),
        ("dotnet new install ./templates/my.nupkg", [ALLOW]),
        ("python - <<'EOF'\npnpm add zod\nEOF", []),
        ("bash <<EOF\npnpm add zod\nEOF", [DENY]),
        ("cat <<EOF | sh\npnpm add zod\nEOF", [DENY]),
        ("cat <<EOF\ndon't\nEOF\npnpm add zod", [DENY]),
        ("echo '<<X'\npnpm add zod", [DENY]),
        ("git commit -m \"$(cat <<'EOF'\nfix: run uv sync\nEOF\n)\"", []),
        ("git commit -m \"$(cat <<'EOF'\nuv sync\nEOF\n)\" && pnpm add zod", [DENY]),
        ("# don't\npnpm add zod", [DENY]),
        ("ls # pnpm add zod", []),
    ],
)
def test_bash_commands_are_classified(tmp_path, command, expected):
    assert actions(command, tmp_path) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("Install-Module PSReadLine", [DENY]),
        (
            "Install-Module -Name PSReadLine -RequiredVersion 2.3.6 -Scope CurrentUser",
            [("packages", False, ("PSGallery:PSReadLine@2.3.6",))],
        ),
        ("Install-PSResource -Name Pester -Version 5.6.1", [("packages", False, ("PSGallery:Pester@5.6.1",))]),
        ("Install-Module -Name A,B -RequiredVersion 1.0.0", [DENY]),
        ("Set-Location C:\\Users\\me\\web; pnpm install", [DENY]),
        ("& pnpm.cmd install --frozen-lockfile", [LOCKFILE]),
        (
            "Install-Module -Scope CurrentUser Pester -RequiredVersion 5.6.1",
            [("packages", False, ("PSGallery:Pester@5.6.1",))],
        ),
        ("Install-Script Get-WindowsAutopilotInfo", [DENY]),
        ("pwsh -Command 'pnpm add zod'", [DENY]),
        ("Write-Output 'a; pnpm add zod'", []),
        ("Write-Output `$`(pnpm add zod`)", []),
        ("Write-Output (pnpm add zod)", [DENY]),
        ("$text = @'\npnpm add zod\n'@\npnpm install --frozen-lockfile", [LOCKFILE]),
    ],
)
def test_powershell_commands_are_classified(tmp_path, command, expected):
    assert actions(command, tmp_path, powershell=True) == expected


def test_cd_changes_the_folder_the_lockfile_is_looked_for_in(tmp_path):
    (tmp_path / "web").mkdir()

    gate = install_gate.gates("cd web && pnpm install --frozen-lockfile", tmp_path)[0]
    powershell_gate = install_gate.gates(
        f"Set-Location {tmp_path}\\web; pnpm install --frozen-lockfile", Path.home(), powershell=True
    )[0]

    assert gate.folder == (tmp_path / "web").resolve()
    assert powershell_gate.folder == (tmp_path / "web").resolve()


def checker(tmp_path: Path, opener: Router) -> install_gate.Checker:
    return install_gate.Checker(Store(tmp_path / "home"), opener, no_sleep, NOW)


def clean_npm(tmp_path: Path) -> Router:
    return Router(
        {
            "cve.now": {"affected": [], "checked": 1},
            "registry.npmjs.org": lambda request: {
                "time": {v: OLD for v in ("20.11.0", "6.0.0", "3.0.1", "5.26.5", "18.2.0")}
            },
        }
    )


def project(tmp_path: Path) -> Path:
    folder = tmp_path / "web"
    place_lockfile(folder, "pnpm-lock-v9.yaml", "pnpm-lock.yaml")
    return folder


def trust_non_registry(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    trusted = [{"ecosystem": "npm", "name": name, "reason": "test"} for name in ("forked", "private-lib")]
    (home / "config.json").write_text(json.dumps({"trusted": trusted}), encoding="utf-8")


def test_frozen_install_without_a_stamp_runs_the_check_and_passes(tmp_path):
    folder = project(tmp_path)
    trust_non_registry(tmp_path)
    gate_checker = checker(tmp_path, clean_npm(tmp_path))

    reason = install_gate.pre_tool_use("pnpm install --frozen-lockfile", folder, gate_checker, powershell=False)

    assert reason is None
    assert gate_checker.store.has_valid_stamp(lockfile_stamp_key(folder / "pnpm-lock.yaml"), NOW, 24)


def test_frozen_install_with_a_fresh_stamp_sends_nothing(tmp_path):
    folder = project(tmp_path)
    store = Store(tmp_path / "home")
    store.write_stamp(lockfile_stamp_key(folder / "pnpm-lock.yaml"), NOW, "x")
    opener = Router({})

    reason = install_gate.pre_tool_use(
        "pnpm install --frozen-lockfile",
        folder / "src",
        install_gate.Checker(store, opener, no_sleep, NOW),
        powershell=False,
    )

    assert reason is None
    assert opener.requests == []


def test_frozen_install_is_denied_with_the_findings(tmp_path):
    folder = project(tmp_path)

    reason = install_gate.pre_tool_use(
        "pnpm install --frozen-lockfile", folder, checker(tmp_path, clean_npm(tmp_path)), powershell=False
    )

    assert reason is not None
    assert "not from a public registry npm:private-lib@2.0.0" in reason
    assert "Malware is never bypassed" in reason


def test_frozen_install_without_a_lockfile_is_denied(tmp_path):
    reason = install_gate.pre_tool_use("uv sync --locked", tmp_path, checker(tmp_path, Router({})), powershell=False)

    assert reason is not None and "No uv.lock found" in reason


def test_pinned_tool_with_a_fresh_stamp_runs(tmp_path):
    store = Store(tmp_path / "home")
    store.write_stamp(package_stamp_key(Package(PYPI, "ruff", "0.6.0")), NOW, "x")

    reason = install_gate.pre_tool_use(
        "uvx ruff@0.6.0 check", tmp_path, install_gate.Checker(store, Router({}), no_sleep, NOW), powershell=False
    )

    assert reason is None


def test_post_tool_use_reports_a_passing_lockfile(tmp_path):
    folder = project(tmp_path)
    trust_non_registry(tmp_path)

    outcome = install_gate.post_tool_use(
        "pnpm add zod --lockfile-only", folder, checker(tmp_path, clean_npm(tmp_path)), powershell=False
    )

    assert outcome is not None
    blocked, message = outcome
    assert not blocked and "passed the package check" in message


def test_post_tool_use_checks_every_nuget_project_and_asks_to_revert(tmp_path):
    place_lockfile(tmp_path, "project.assets.json", "src/Api/obj/project.assets.json")
    place_lockfile(tmp_path, "project.assets.json", "src/Core/obj/project.assets.json")
    opener = Router(
        {
            "cve.now": {
                "affected": [
                    {
                        "id": "MAL-9",
                        "malicious": True,
                        "package": {"ecosystem": "nuget", "name": "Newtonsoft.Json", "version": "13.0.3"},
                    }
                ]
            },
            "api.nuget.org": {"items": [{"items": [{"catalogEntry": {"version": "13.0.3", "published": OLD}}]}]},
        }
    )

    outcome = install_gate.post_tool_use("dotnet restore", tmp_path, checker(tmp_path, opener), powershell=False)

    assert outcome is not None
    blocked, message = outcome
    assert blocked
    assert message.count("MALWARE") == 2
    assert "Revert this change before any build" in message


def run_hook(event: dict, store: Store, opener: Router) -> dict | None:
    stdout = io.StringIO()
    install_gate.main(io.StringIO(json.dumps(event)), stdout, store, opener, no_sleep, NOW)
    return json.loads(stdout.getvalue()) if stdout.getvalue() else None


def test_main_is_silent_for_unrelated_commands(tmp_path):
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "cwd": str(tmp_path),
        "tool_input": {"command": "ls -la"},
    }

    assert run_hook(event, Store(tmp_path / "home"), Router({})) is None


def test_main_denies_an_unsafe_install(tmp_path):
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "cwd": str(tmp_path),
        "tool_input": {"command": "pnpm add zod"},
    }

    output = run_hook(event, Store(tmp_path / "home"), Router({}))

    assert output is not None
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "--lockfile-only" in output["hookSpecificOutput"]["permissionDecisionReason"]


def test_main_denies_when_the_gate_itself_fails(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_text("{not json", encoding="utf-8")
    store = Store(home)
    store.write_stamp("unused", NOW, "x")
    place_lockfile(tmp_path, "uv.lock", "uv.lock")
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "cwd": str(tmp_path),
        "tool_input": {"command": "uv sync --locked"},
    }

    output = run_hook(event, store, Router({}))

    assert output is not None
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "could not check this command" in output["hookSpecificOutput"]["permissionDecisionReason"]


def test_main_ignores_input_that_is_not_json(tmp_path):
    stdout = io.StringIO()

    assert install_gate.main(io.StringIO("not json"), stdout, Store(tmp_path), Router({}), no_sleep, NOW) == 0
    assert stdout.getvalue() == ""


def malware_router(findings: list[dict]) -> Router:
    return Router({"cve.now": {"affected": findings, "checked": 1}})


def test_implicit_restore_blocks_on_malware_only(tmp_path):
    place_lockfile(tmp_path, "uv.lock", "uv.lock")
    cve = {
        "id": "CVE-1",
        "rating": "critical",
        "package": {"ecosystem": "pypi", "name": "requests", "version": "2.32.3"},
    }
    mal = cve | {"id": "MAL-1", "malicious": True}

    with_cve = install_gate.pre_tool_use(
        "uv run pytest", tmp_path, checker(tmp_path, malware_router([cve])), powershell=False
    )
    with_malware = install_gate.pre_tool_use(
        "uv run pytest", tmp_path, checker(tmp_path / "other", malware_router([mal])), powershell=False
    )

    assert with_cve is None
    assert with_malware is not None and "MALWARE PyPI:requests@2.32.3" in with_malware


def test_implicit_restore_trusts_a_fresh_full_stamp(tmp_path):
    lockfile = place_lockfile(tmp_path, "uv.lock", "uv.lock")
    store = Store(tmp_path / "home")
    store.write_stamp(lockfile_stamp_key(lockfile), NOW, "x")
    opener = Router({})

    reason = install_gate.pre_tool_use(
        "uv run pytest", tmp_path, install_gate.Checker(store, opener, no_sleep, NOW), powershell=False
    )

    assert reason is None
    assert opener.requests == []


def test_implicit_restore_checks_every_project_in_one_scan(tmp_path):
    place_lockfile(tmp_path, "project.assets.json", "src/Api/obj/project.assets.json")
    place_lockfile(tmp_path, "packages.lock.json", "src/Core/packages.lock.json")
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    place_lockfile(tmp_path, "packages.lock.json", "node_modules/x/packages.lock.json")
    opener = malware_router([])

    reason = install_gate.pre_tool_use("dotnet build", tmp_path, checker(tmp_path, opener), powershell=False)

    assert reason is None
    assert len(opener.bodies("cve.now")) == 1
    assert len(opener.bodies("cve.now")[0]["packages"]) == 2


@pytest.mark.parametrize(
    ("command", "allowed"), [("dotnet build", False), ("flutter run", False), ("uv run pytest", True)]
)
def test_implicit_restore_without_a_lockfile(tmp_path, command, allowed):
    reason = install_gate.pre_tool_use(command, tmp_path, checker(tmp_path, Router({})), powershell=False)

    assert (reason is None) == allowed
    if not allowed:
        assert reason is not None and "first" in reason


def test_a_lockfile_that_failed_its_full_check_cannot_be_run(tmp_path):
    lockfile = place_lockfile(tmp_path, "uv.lock", "uv.lock")
    store = Store(tmp_path / "home")
    store.write_failure(lockfile_stamp_key(lockfile), NOW, "x")
    opener = Router({})

    reason = install_gate.pre_tool_use(
        "uv run pytest", tmp_path, install_gate.Checker(store, opener, no_sleep, NOW), powershell=False
    )

    assert reason is not None and "failed the full package check" in reason
    assert opener.requests == []


def test_a_passing_check_clears_the_failure(tmp_path):
    lockfile = place_lockfile(tmp_path, "uv.lock", "uv.lock")
    store = Store(tmp_path / "home")
    store.write_failure(lockfile_stamp_key(lockfile), NOW, "x")
    store.write_stamp(lockfile_stamp_key(lockfile), NOW, "x")

    reason = install_gate.pre_tool_use(
        "uv run pytest", tmp_path, install_gate.Checker(store, Router({}), no_sleep, NOW), powershell=False
    )

    assert reason is None


def test_bypass_hint_names_the_guard_beside_the_hook():
    guard = install_gate.GUARD.split('"')[1]

    assert Path(guard).is_file()
    assert Path(guard).name == "package_guard.py"


def test_main_ignores_a_tool_input_that_is_not_an_object(tmp_path):
    stdout = io.StringIO()

    code = install_gate.main(io.StringIO(json.dumps({"tool_input": "pnpm add zod"})), stdout, Store(tmp_path))

    assert code == 0 and stdout.getvalue() == ""
