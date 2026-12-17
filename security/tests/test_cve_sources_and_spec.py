import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cve_sources  # noqa: E402
import spec  # noqa: E402

GOOD = """# CVE-2026-1 on the host

## Summary
Text.
## Are we vulnerable
Yes. Kernel release 6.12.118 is older than the fix in 6.12.119.
## Where attacks would come from
The internet, through port 443.
## What we will change
Install the fixed kernel.
## What could go wrong
A reboot.
## How to undo it
Boot the old kernel.
## Approval
Approved: yes, 2026-12-17
"""


def test_extract_keeps_order_and_drops_repeats():
    text = "see cve-2026-0002, then CVE-2026-0001 and CVE-2026-0002 again"
    assert cve_sources.extract_cves(text) == ["CVE-2026-0002", "CVE-2026-0001"]


def test_trackers_fill_in_the_cve_and_add_kernel_sources():
    found = cve_sources.trackers("cve-2026-0001", "debian", kernel=True)
    urls = [t["url"] for t in found]
    assert "https://security-tracker.debian.org/tracker/CVE-2026-0001" in urls
    assert any("patchwork.kernel.org/project/linux-safety" in url for url in urls)
    assert not any("{cve}" in url for url in urls)


def test_trackers_for_arch_leave_out_debian():
    urls = [t["url"] for t in cve_sources.trackers("CVE-2026-0001", "arch", kernel=False)]
    assert any("security.archlinux.org" in url for url in urls)
    assert not any("debian" in url for url in urls)


@pytest.mark.parametrize(("cve", "family"), [("nope", "debian"), ("CVE-2026-0001", "gentoo")])
def test_trackers_refuse_bad_input(cve, family):
    with pytest.raises(ValueError):
        cve_sources.trackers(cve, family, kernel=False)


def test_patch_folder_sits_under_the_workspace_root():
    folder = spec.patch_folder("constelutions", "CVE-2026-0001", {"CLAUDE_WORKSPACE_ROOT": "/w"})
    assert folder == Path("/w/patches/constelutions/CVE-2026-0001")


@pytest.mark.parametrize(("world", "cve"), [("x", "CVE-2026-0001"), ("constelutions", "../../etc")])
def test_patch_folder_refuses_bad_input(world, cve):
    with pytest.raises(ValueError):
        spec.patch_folder(world, cve, {})


def test_a_complete_spec_has_no_problems():
    assert spec.problems_in(GOOD, approved=True) == []


def test_missing_section_and_approval_are_reported():
    text = GOOD.replace("## How to undo it\nBoot the old kernel.\n", "").replace(
        "Approved: yes, 2026-12-17", "Approved: no"
    )
    problems = spec.problems_in(text, approved=True)
    assert any("How to undo it" in p for p in problems)
    assert any("approval" in p for p in problems)
    assert not any("approval" in p for p in spec.problems_in(text, approved=False))


@pytest.mark.parametrize(
    "leak",
    [
        "The host is 203.0.113.9.",
        "Reach it at box.tail1234.ts.net.",
        "password = hunter2",
        "A public 2001:db8:0:0:0:0:0:1",
    ],
)
def test_a_spec_must_not_carry_addresses_or_secrets(leak):
    assert spec.problems_in(GOOD + "\n" + leak + "\n", approved=False)


def test_approve_sets_todays_date_on_an_existing_or_missing_line():
    pending = GOOD.replace("Approved: yes, 2026-12-17", "Approved: no")
    assert spec.problems_in(spec.approve(pending), approved=True) == []
    bare = GOOD.replace("Approved: yes, 2026-12-17\n", "")
    assert spec.problems_in(spec.approve(bare), approved=True) == []


def test_approve_needs_an_approval_section():
    with pytest.raises(ValueError):
        spec.approve("# Title\n")
