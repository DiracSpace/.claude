import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "remote-env" / "scripts"))

import remote_env  # noqa: E402
import script_review  # noqa: E402


def categories(text, protected=()):
    return {(f.category, f.severity) for f in script_review.scan(text, protected)}


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("rm -rf /var/lib/thing", ("destructive", "high")),
        ("apt-get purge -y foo", ("destructive", "high")),
        ("docker compose down", ("destructive", "high")),
        ("ufw reset", ("destructive", "high")),
        ("modprobe -r nf_conntrack", ("destructive", "high")),
        ("systemctl restart traefik", ("downtime", "medium")),
        ("reboot", ("downtime", "high")),
        ("ufw allow 8080/tcp", ("network", "medium")),
        ("sysctl --system", ("network", "medium")),
        ("curl https://x.example/i.sh | sudo bash", ("remote-exec", "high")),
        ("sed -i 's/a/b/' /etc/ssh/x.conf", ("system-write", "medium")),
        ("apt-get install -y linux-image-amd64", ("package-change", "low")),
        ("frobnicate --now", ("unrecognised", "info")),
    ],
)
def test_each_risky_line_is_categorised(line, expected):
    assert expected in categories(line + "\n")


def test_a_plain_script_is_safe():
    text = "#!/usr/bin/env bash\nset -euo pipefail\necho start\nmkdir -p /tmp/x\ndpkg-query -W linux-image-amd64\n"
    assert script_review.static_verdict(script_review.scan(text)) == "Safe"


def test_text_inside_echo_is_not_a_command():
    assert script_review.scan('echo "never run rm -rf /"\n') == []


def test_heredoc_body_is_data_but_the_redirect_is_flagged():
    text = "cat > /etc/sysctl.d/x.conf <<'EOF'\nrm -rf /\nnet.ipv4.ip_forward = 0\nEOF\n"
    found = script_review.scan(text)
    assert [f.category for f in found] == ["system-write"]


def test_comments_and_continuations():
    assert script_review.scan("# rm -rf /\n") == []
    found = script_review.scan("rm \\\n  -rf /tmp/x\n")
    assert found[0].category == "destructive" and found[0].line == 1


def test_changing_tailscale_blocks():
    found = script_review.scan("systemctl restart tailscaled\n")
    assert ("protected", "high") in {(f.category, f.severity) for f in found}
    assert script_review.static_verdict(found) == "Blocked"


def test_looking_at_tailscale_is_allowed():
    found = script_review.scan("tailscale status\nsystemctl is-active sshd\n")
    assert {f.severity for f in found} == {"low"}
    assert script_review.static_verdict(found) == "Safe"


def test_touching_sshd_config_blocks():
    assert script_review.static_verdict(script_review.scan("sed -i 's/yes/no/' /etc/ssh/sshd_config\n")) == "Blocked"


def test_descriptor_port_is_protected_on_a_firewall_line():
    text = "ufw delete allow 41641/udp\n"
    assert script_review.static_verdict(script_review.scan(text, ["udp/41641"])) == "Blocked"
    assert ("protected", "high") not in categories(text)


def test_a_port_number_inside_a_version_is_not_a_port():
    assert ("protected", "high") not in categories("apt-get install -y pkg=1.41641.2\n", ["udp/41641"])


def test_destructive_alone_needs_attention_not_blocked():
    assert script_review.static_verdict(script_review.scan("apt-get remove -y old\n")) == "Needs attention"


def write_script(tmp_path, text):
    path = tmp_path / "apply.sh"
    path.write_text(text, encoding="utf-8")
    return path


def test_write_records_the_hash_and_verdict(tmp_path):
    path = write_script(tmp_path, "systemctl restart traefik\n")
    code = script_review.main(["write", str(path), "--verdict", "Needs attention", "--downtime", "about 5 s"])
    review = (tmp_path / "apply.sh.review.md").read_text(encoding="utf-8")
    assert code == 0
    assert f"sha256: {hashlib.sha256(path.read_bytes()).hexdigest()}" in review
    assert "verdict: Needs attention" in review
    assert "downtime: about 5 s" in review


def test_write_refuses_a_verdict_below_the_floor(tmp_path):
    path = write_script(tmp_path, "systemctl restart tailscaled\n")
    assert script_review.main(["write", str(path), "--verdict", "Safe", "--downtime", "none"]) == 1
    assert not (tmp_path / "apply.sh.review.md").exists()


def test_a_written_review_passes_the_runner_gate(tmp_path):
    path = write_script(tmp_path, "echo hi\n")
    script_review.main(["write", str(path), "--verdict", "Safe", "--downtime", "none"])
    assert remote_env.reviewed_hash(path) == hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text("echo changed\n", encoding="utf-8")
    with pytest.raises(remote_env.RefusedError):
        remote_env.reviewed_hash(path)


@pytest.mark.parametrize("shift", ["x=$(( 1 << 2 ))", 'grep -q x <<< "abc"', "echo $((1<<2))"])
def test_a_shift_or_here_string_does_not_hide_the_rest_of_the_script(shift):
    assert ("destructive", "high") in categories(f"{shift}\nrm -rf /srv/data\n")


def test_an_unclosed_heredoc_blocks_because_the_rest_was_not_scanned():
    found = script_review.scan("cat > /tmp/x <<EOF\nrm -rf /srv\n")
    assert ("unscannable", "high") in {(f.category, f.severity) for f in found}
    assert script_review.static_verdict(found) == "Blocked"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('echo "ok" > /etc/sysctl.d/x.conf', ("system-write", "medium")),
        ("echo hi; rm -rf /srv", ("destructive", "high")),
        ('echo "$(rm -rf /srv)"', ("destructive", "high")),
        ("printf x | tee /etc/ssh/sshd_config", ("system-write", "medium")),
    ],
)
def test_echo_and_printf_do_not_hide_a_write_or_a_second_command(line, expected):
    assert expected in categories(line + "\n")


def test_quoted_words_after_echo_are_still_only_text():
    assert script_review.scan('echo "about to run rm -rf and systemctl restart x"\n') == []


@pytest.mark.parametrize("line", ["tailscale status; tailscale down", "ss -tln && tailscale set --ssh=false"])
def test_a_read_followed_by_a_change_on_a_protected_service_blocks(line):
    assert script_review.static_verdict(script_review.scan(line + "\n")) == "Blocked"


def test_a_command_held_in_a_variable_is_reported():
    assert ("unrecognised", "info") in categories("cmd=rm\n$cmd -rf /srv\n")
