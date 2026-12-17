import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import remote_env  # noqa: E402

STATUS = {
    "BackendState": "Running",
    "Peer": {
        "a": {
            "DNSName": "vps.tail1234.ts.net.",
            "HostName": "vps",
            "TailscaleIPs": ["100.64.0.2"],
            "Online": True,
            "sshHostKeys": ["ssh-ed25519 AAAA"],
        }
    },
}
HOST = {
    "os": "linux",
    "distro": "debian",
    "release": "trixie",
    "repo": "owner/infra",
    "patch_route": "infra-pr",
    "protected": {"services": ["tailscaled"], "ports": ["udp/41641"], "interfaces": ["tailscale0"]},
}


def descriptor(tier="production", host=HOST):
    return {"environments": {"main": {"tier": tier, "node": "vps", "ssh_user": "operator", "host": host}}}


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    folder = tmp_path / "Personal-Vault" / "Constelutions"
    folder.mkdir(parents=True)
    (folder / "environments.json").write_text(json.dumps(descriptor()), encoding="utf-8")
    return {"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}


class Recorder:
    """A fake subprocess.run: records each call and answers from a list of (returncode, stdout, stderr)."""

    def __init__(self, *answers: tuple[int, str, str]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        code, out, err = self.answers.pop(0) if self.answers else (0, "", "")
        return subprocess.CompletedProcess(command, code, out, err)


def reviewed_script(tmp_path: Path, verdict="Safe", body="echo hi\n") -> Path:
    script = tmp_path / "apply.sh"
    script.write_text(body, encoding="utf-8")
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    (tmp_path / "apply.sh.review.md").write_text(
        f"# Review\n\nsha256: {digest}\nverdict: {verdict}\n", encoding="utf-8"
    )
    return script


# --- host block ---


def test_host_block_is_kept():
    environments, problems = remote_env.parse_descriptor("constelutions", descriptor())
    assert problems == []
    assert environments[0].host == HOST


@pytest.mark.parametrize(
    "host",
    [
        {"os": "windows"},
        {"os": "linux", "patch_route": "ansible-pull"},
        {"os": "linux", "protected": {"secrets": ["x"]}},
        {"os": "linux", "protected": {"ports": "22"}},
        {"os": "linux", "repo": "no-slash"},
        {"os": "linux", "extra": 1},
        "debian",
    ],
)
def test_bad_host_block_is_reported(host):
    _, problems = remote_env.parse_descriptor("constelutions", descriptor(host=host))
    assert problems


# --- inspect ---


@pytest.mark.parametrize(
    ("probe", "argument"),
    [("nope", None), ("package", None), ("kernel", "x"), ("package", "-rf"), ("package", "a b"), ("module", "a;b")],
)
def test_inspect_refuses_a_bad_probe_or_argument(probe, argument):
    with pytest.raises(remote_env.UsageError):
        remote_env.validate_probe(probe, argument)


def test_inspect_local_pipes_the_probe_script_to_bash():
    runner = Recorder((0, "release=7.0\n", ""))
    result = remote_env.inspect_host("local", "kernel", None, approved=False, environ={}, runner=runner)
    command, kwargs = runner.calls[0]
    assert command == ["bash", "-s", "--", "kernel"]
    assert "probe" in kwargs["input"]
    assert result["output"] == "release=7.0\n"


def test_inspect_production_needs_approval(environ):
    with pytest.raises(remote_env.RefusedError):
        remote_env.inspect_host("constelutions/main", "kernel", None, approved=False, environ=environ, status=STATUS)


def test_inspect_remote_runs_one_quoted_probe_over_ssh(environ):
    runner = Recorder((0, "release=6.12\n", ""))
    result = remote_env.inspect_host(
        "constelutions/main",
        "package",
        "linux-image-amd64",
        approved=True,
        environ=environ,
        status=STATUS,
        runner=runner,
    )
    command, kwargs = runner.calls[0]
    assert command[-1] == "bash -s -- package linux-image-amd64"
    assert command[0] == "ssh" and "operator@100.64.0.2" in command
    assert "IdentityAgent=none" in command
    assert kwargs["input"]
    assert result["tier"] == "production"


def test_inspect_reports_the_sign_in_link(environ):
    runner = Recorder((255, "", "visit https://login.tailscale.com/a/abc123 to authenticate"))
    with pytest.raises(remote_env.UsageError, match="browser sign-in"):
        remote_env.inspect_host(
            "constelutions/main", "kernel", None, approved=True, environ=environ, status=STATUS, runner=runner
        )


# --- review gate ---


def test_review_gate_accepts_a_matching_safe_review(tmp_path):
    script = reviewed_script(tmp_path)
    assert remote_env.reviewed_hash(script) == hashlib.sha256(script.read_bytes()).hexdigest()


def test_review_gate_refuses_a_missing_review(tmp_path):
    script = tmp_path / "apply.sh"
    script.write_text("echo hi\n", encoding="utf-8")
    with pytest.raises(remote_env.RefusedError, match="no review"):
        remote_env.reviewed_hash(script)


def test_review_gate_refuses_an_edited_script(tmp_path):
    script = reviewed_script(tmp_path)
    script.write_text("echo changed\n", encoding="utf-8")
    with pytest.raises(remote_env.RefusedError, match="changed since its review"):
        remote_env.reviewed_hash(script)


def test_review_gate_refuses_a_blocked_review(tmp_path):
    with pytest.raises(remote_env.RefusedError, match="Blocked"):
        remote_env.reviewed_hash(reviewed_script(tmp_path, verdict="Blocked"))


def test_review_gate_accepts_needs_attention(tmp_path):
    assert remote_env.reviewed_hash(reviewed_script(tmp_path, verdict="Needs attention"))


# --- push and run-script ---


@pytest.mark.parametrize("destination", ["apply.sh", "../x/apply.sh", "CVE-1/apply.py", "CVE-1/a b.sh", "/etc/x.sh"])
def test_destination_must_be_a_script_under_the_patch_folder(destination):
    with pytest.raises(remote_env.UsageError):
        remote_env.script_destination(destination)


def test_push_to_production_needs_approval(environ, tmp_path):
    with pytest.raises(remote_env.RefusedError):
        remote_env.push_script(
            "constelutions/main",
            str(reviewed_script(tmp_path)),
            "CVE-1/apply.sh",
            approved=False,
            environ=environ,
            status=STATUS,
        )


def test_push_refuses_local(tmp_path):
    with pytest.raises(remote_env.UsageError):
        remote_env.push_script(
            "local", str(reviewed_script(tmp_path)), "CVE-1/apply.sh", approved=True, environ={}, status=STATUS
        )


def test_push_copies_with_scp_and_verifies_the_hash(environ, tmp_path):
    script = reviewed_script(tmp_path)
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    runner = Recorder((0, "", ""), (0, "", ""), (0, f"{digest}  patches/CVE-1/apply.sh\n", ""))
    result = remote_env.push_script(
        "constelutions/main",
        str(script),
        "CVE-1/apply.sh",
        approved=True,
        environ=environ,
        status=STATUS,
        runner=runner,
    )
    assert result == {
        "where": "constelutions/main",
        "path": "~/patches/CVE-1/apply.sh",
        "sha256": digest,
        "method": "scp",
    }
    scp = runner.calls[1][0]
    assert scp[0] == "scp" and scp[-1] == "operator@100.64.0.2:patches/CVE-1/apply.sh"
    assert "IdentityAgent=none" in scp


def test_push_falls_back_to_ssh_when_scp_fails(environ, tmp_path):
    script = reviewed_script(tmp_path)
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    runner = Recorder((0, "", ""), (1, "", "subsystem request failed"), (0, "", ""), (0, f"{digest}  x\n", ""))
    result = remote_env.push_script(
        "constelutions/main",
        str(script),
        "CVE-1/apply.sh",
        approved=True,
        environ=environ,
        status=STATUS,
        runner=runner,
    )
    assert result["method"] == "ssh"
    assert runner.calls[2][1]["input"] == "echo hi\n"


def test_push_fails_when_the_copy_differs(environ, tmp_path):
    runner = Recorder((0, "", ""), (0, "", ""), (0, f"{'0' * 64}  x\n", ""))
    with pytest.raises(remote_env.QueryError, match="differs"):
        remote_env.push_script(
            "constelutions/main",
            str(reviewed_script(tmp_path)),
            "CVE-1/apply.sh",
            approved=True,
            environ=environ,
            status=STATUS,
            runner=runner,
        )


def test_run_script_checks_the_hash_on_the_host_then_runs_with_sudo(environ, tmp_path):
    script = reviewed_script(tmp_path)
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    runner = Recorder((0, "", ""))
    code = remote_env.run_script(
        "constelutions/main",
        str(script),
        "CVE-1/apply.sh",
        approved=True,
        environ=environ,
        status=STATUS,
        runner=runner,
    )
    assert code == 0
    remote = runner.calls[0][0][-1]
    assert f"{digest}  patches/CVE-1/apply.sh" in remote
    assert remote.endswith("&& sudo -n bash patches/CVE-1/apply.sh")


def test_run_script_refuses_an_unreviewed_script(environ, tmp_path):
    script = tmp_path / "apply.sh"
    script.write_text("echo hi\n", encoding="utf-8")
    with pytest.raises(remote_env.RefusedError):
        remote_env.run_script(
            "constelutions/main", str(script), "CVE-1/apply.sh", approved=True, environ=environ, status=STATUS
        )


def test_a_timed_out_script_is_reported_not_a_traceback(environ, tmp_path):
    def hang(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    with pytest.raises(remote_env.QueryError, match="still running"):
        remote_env.run_script(
            "constelutions/main",
            str(reviewed_script(tmp_path)),
            "CVE-1/apply.sh",
            approved=True,
            environ=environ,
            status=STATUS,
            runner=hang,
        )


def test_a_missing_probe_script_is_a_usage_error(monkeypatch, tmp_path):
    monkeypatch.setattr(remote_env, "PROBE_SCRIPT", tmp_path / "gone.sh")
    with pytest.raises(remote_env.UsageError, match="probe script"):
        remote_env.inspect_host("local", "kernel", None, approved=False, environ={})


def test_scp_gets_an_absolute_source_even_for_a_dashed_file_name(environ, tmp_path, monkeypatch):
    script = tmp_path / "-oProxyCommand=x.sh"
    script.write_text("echo hi\n", encoding="utf-8")
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    (tmp_path / f"{script.name}.review.md").write_text(f"sha256: {digest}\nverdict: Safe\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runner = Recorder((0, "", ""), (0, "", ""), (0, f"{digest}  x\n", ""))
    remote_env.push_script(
        "constelutions/main",
        script.name,
        "CVE-1/apply.sh",
        approved=True,
        environ=environ,
        status=STATUS,
        runner=runner,
    )
    assert runner.calls[1][0][-2].startswith("/")
