import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sync_skills  # noqa: E402


@pytest.fixture
def plugins(tmp_path: Path) -> tuple[Path, Path]:
    source, dest = tmp_path / "source", tmp_path / "dest"
    for root, name in ((source, "edgraph"), (dest, "dotnet")):
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        (root / "skills").mkdir()
    return source, dest


def make_skill(source: Path, name: str, body: str) -> None:
    skill = source / "skills" / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    (skill / "__pycache__").mkdir()
    (skill / "__pycache__" / "x.pyc").write_bytes(b"\x00")


def sync(source: Path, dest: Path, *extra: str) -> int:
    return sync_skills.run(sync_skills.parse_args(["--source", str(source), "--dest", str(dest), *extra]))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("run /edgraph:cpm-setup", "run /dotnet:cpm-setup"),
        ("EdGraph.CodeAnalysis.props", "CodeAnalysis.props"),
        ("EdGraphAnalysisLevel", "CodeAnalysisLevel"),
        ("edgraph-code-analysis", "code-analysis"),
        ("backend/EG.Services.Forms", "backend/DiracSpace.Services.Forms"),
        ('python "{path-to-skill}/scan.py"', 'uv run --no-project "{path-to-skill}/scan.py"'),
        ("Bash(python *scan.py:*)", "Bash(uv run --no-project *scan.py:*)"),
        ("    python scan-comments.py --root x", "    uv run --no-project scan-comments.py --root x"),
        ("python is a language", "python is a language"),
    ],
)
def test_scrub_rewrites_brand_and_python_invocations(raw: str, expected: str) -> None:
    rules = sync_skills.build_scrub_rules("dotnet")

    assert sync_skills.scrub(raw, rules) == expected


@pytest.mark.parametrize("text", ["EdGraph", "edwire", "eg-platform", "EG.Foo"])
def test_find_residue_flags_brand_tokens(text: str) -> None:
    assert sync_skills.find_residue(text)


@pytest.mark.parametrize("text", ["begin-block", "leg.length", "DiracSpace"])
def test_find_residue_ignores_words_that_merely_contain_eg(text: str) -> None:
    assert sync_skills.find_residue(text) == []


def test_dry_run_reports_added_and_writes_nothing(plugins, capsys) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello /edgraph:demo\n")

    code = sync(source, dest, "--skill", "demo")

    assert code == 0
    assert "ADDED skills/demo/SKILL.md" in capsys.readouterr().out
    assert not (dest / "skills" / "demo").exists()


def test_apply_writes_scrubbed_file_and_skips_caches(plugins) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello /edgraph:demo\n")

    sync(source, dest, "--skill", "demo", "--apply")

    assert (dest / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8") == "hello /dotnet:demo\n"
    assert not (dest / "skills" / "demo" / "__pycache__").exists()


def test_second_run_is_unchanged(plugins, capsys) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello\n")
    sync(source, dest, "--skill", "demo", "--apply")
    capsys.readouterr()

    sync(source, dest)

    out = capsys.readouterr().out
    assert "UNCHANGED 1" in out
    assert not [line for line in out.splitlines() if line.startswith(("ADDED", "CHANGED"))]


def test_apply_removes_file_gone_from_source(plugins) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello\n")
    sync(source, dest, "--skill", "demo", "--apply")
    (dest / "skills" / "demo" / "STALE.md").write_text("old", encoding="utf-8")

    sync(source, dest, "--apply")

    assert not (dest / "skills" / "demo" / "STALE.md").exists()


def test_residue_exits_one(plugins, capsys) -> None:
    source, dest = plugins
    make_skill(source, "demo", "Contact EdWire support\n")

    code = sync(source, dest, "--skill", "demo")

    assert code == 1
    assert "RESIDUE skills/demo/SKILL.md:1 EdWire" in capsys.readouterr().out


def test_unknown_skill_exits_two(plugins) -> None:
    source, dest = plugins

    assert sync(source, dest, "--skill", "missing") == 2


def test_non_plugin_source_exits_two(plugins, tmp_path) -> None:
    _, dest = plugins

    assert sync(tmp_path / "nowhere", dest) == 2


def test_apply_with_residue_writes_nothing(plugins) -> None:
    source, dest = plugins
    make_skill(source, "clean", "fine\n")
    make_skill(source, "dirty", "Contact EdWire support\n")

    code = sync(source, dest, "--skill", "clean", "--skill", "dirty", "--apply")

    assert code == 1
    assert not (dest / "skills" / "clean").exists()
    assert not (dest / "skills" / "dirty").exists()


@pytest.mark.parametrize("name", ["..", ".", "a/b", "../x"])
def test_path_like_name_exits_two_and_deletes_nothing(plugins, name) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello\n")
    sync(source, dest, "--skill", "demo", "--apply")
    manifest = dest / ".claude-plugin" / "plugin.json"

    code = sync(source, dest, "--skill", name, "--apply")

    assert code == 2
    assert manifest.exists()


def test_skill_removed_upstream_is_removed_without_blocking_others(plugins, capsys) -> None:
    source, dest = plugins
    make_skill(source, "keep", "hello\n")
    make_skill(source, "gone", "bye\n")
    sync(source, dest, "--skill", "keep", "--skill", "gone", "--apply")
    shutil.rmtree(source / "skills" / "gone")
    capsys.readouterr()

    code = sync(source, dest, "--apply")

    assert code == 0
    assert "REMOVED skills/gone/SKILL.md" in capsys.readouterr().out
    assert not (dest / "skills" / "gone" / "SKILL.md").exists()
    assert (dest / "skills" / "keep" / "SKILL.md").exists()


def test_binary_file_is_copied_unchanged(plugins) -> None:
    source, dest = plugins
    make_skill(source, "demo", "hello\n")
    blob = bytes([0xFF, 0xFE, 0x00, 0x80])
    (source / "skills" / "demo" / "logo.bin").write_bytes(blob)

    sync(source, dest, "--skill", "demo", "--apply")

    assert (dest / "skills" / "demo" / "logo.bin").read_bytes() == blob


def test_crlf_content_round_trips_byte_for_byte(plugins) -> None:
    source, dest = plugins
    make_skill(source, "demo", "placeholder\n")
    (source / "skills" / "demo" / "SKILL.md").write_bytes(b"a\r\nb\r\n")

    sync(source, dest, "--skill", "demo", "--apply")

    assert (dest / "skills" / "demo" / "SKILL.md").read_bytes() == b"a\r\nb\r\n"
