"""Shared pytest fixtures for the dotnet-analysis-setup skill's scripts.

The entry-point scripts have hyphenated names, so they cannot be imported with a plain
import statement; load_script() loads them by file path instead. The skill's scripts/
directory is put on sys.path so `from _analysis_common import ...` inside the scripts
resolves.
"""

import sys
from collections.abc import Callable
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def load_script(name: str) -> ModuleType:
    """Load one of the skill's hyphen-named entry-point scripts as a module."""
    module_name = name.replace("-", "_")
    if module_name in sys.modules:
        return sys.modules[module_name]

    spec = spec_from_file_location(module_name, SCRIPTS_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {name}.py from {SCRIPTS_DIR}")
    module = module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def scan_module() -> ModuleType:
    """The scan-analysis.py script, loaded as a module."""
    return load_script("scan-analysis")


@pytest.fixture
def apply_module() -> ModuleType:
    """The apply-analysis.py script, loaded as a module."""
    return load_script("apply-analysis")


@pytest.fixture
def scan_comments_module() -> ModuleType:
    """The scan-comments.py script, loaded as a module."""
    return load_script("scan-comments")


@pytest.fixture
def verify_module() -> ModuleType:
    """The verify-analysis.py script, loaded as a module."""
    return load_script("verify-analysis")


CSPROJ_TEMPLATE = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>{tfm}</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
{extra_properties}  </PropertyGroup>
{extra_items}</Project>
"""


def make_csproj(
    path: Path,
    *,
    tfm: str = "net8.0",
    extra_properties: str = "",
    extra_items: str = "",
) -> Path:
    """Write a minimal SDK-style csproj at path and return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        CSPROJ_TEMPLATE.format(
            tfm=tfm, extra_properties=extra_properties, extra_items=extra_items
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def make_service(tmp_path: Path) -> Callable[..., Path]:
    """Factory building synthetic service trees shaped like the diracspace-platform backend."""

    def _make_service(
        name: str = "DiracSpace.Services.Fake",
        *,
        flat: bool = False,
        solution_ext: str = ".slnx",
        project_names: tuple[str, ...] = ("DiracSpace.Services.Fake.Api",),
        editorconfig: str | None = None,
        directory_build_props: str | None = None,
        functions_project: bool = False,
        legacy_project: bool = False,
        stale_vs_solution: bool = False,
    ) -> Path:
        service_root = tmp_path / name
        config_root = service_root if flat else service_root / "src"
        config_root.mkdir(parents=True, exist_ok=True)
        (config_root / f"{name}{solution_ext}").write_text(
            "", encoding="utf-8"
        )

        for project_name in project_names:
            make_csproj(config_root / project_name / f"{project_name}.csproj")

        if functions_project:
            make_csproj(
                config_root / "Fake.Jobs" / "Fake.Jobs.csproj",
                extra_properties="    <AzureFunctionsVersion>v4</AzureFunctionsVersion>\n",
                extra_items=(
                    "  <ItemGroup>\n"
                    '    <PackageReference Include="Microsoft.Azure.Functions.Worker" Version="1.0.0" />\n'
                    "  </ItemGroup>\n"
                ),
            )

        if legacy_project:
            make_csproj(
                service_root / "legacy" / "Old.Api" / "Old.Api.csproj", tfm="net5.0"
            )

        if stale_vs_solution:
            stale = config_root / ".vs" / "Stale.slnx"
            stale.parent.mkdir(parents=True, exist_ok=True)
            stale.write_text("", encoding="utf-8")

        if editorconfig is not None:
            (config_root / ".editorconfig").write_text(editorconfig, encoding="utf-8")

        if directory_build_props is not None:
            (config_root / "Directory.Build.props").write_text(
                directory_build_props, encoding="utf-8"
            )

        return service_root

    return _make_service
