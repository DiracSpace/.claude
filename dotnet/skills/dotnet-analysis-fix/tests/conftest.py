"""Shared pytest fixtures for the dotnet-analysis-fix skill's scripts.

The scripts have hyphenated names, so they cannot be imported with a plain import
statement; load_script() loads them by file path instead.
"""

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
PLUGIN_SCRIPTS_DIR = SCRIPTS_DIR.parents[2] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS_DIR))  # shared csharp_source and csharp_comments modules


def load_script(name: str) -> ModuleType:
    """Load one of the skill's hyphen-named scripts as a module."""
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
def fix_ide0052_module() -> ModuleType:
    """The fix-ide0052.py script, loaded as a module. It deletes code on purpose,
    so its guards are unit-tested."""
    return load_script("fix-ide0052")


@pytest.fixture
def fix_ca1051_module() -> ModuleType:
    """The fix-ca1051.py script, loaded as a module."""
    return load_script("fix-ca1051")


@pytest.fixture
def fix_ca1507_module() -> ModuleType:
    """The fix-ca1507.py script, loaded as a module."""
    return load_script("fix-ca1507")


@pytest.fixture
def fix_ca1720_module() -> ModuleType:
    """The fix-ca1720.py script, loaded as a module. The replacement name is the
    operator's decision, so what is tested is the scope the rename covers and the
    sites it refuses."""
    return load_script("fix-ca1720")


@pytest.fixture
def fix_ca1725_module() -> ModuleType:
    """The fix-ca1725.py script, loaded as a module. It wraps the CLI, so the
    tested part is the collision check that keeps the fixer off bad sites."""
    return load_script("fix-ca1725")


@pytest.fixture
def fix_ca1859_module() -> ModuleType:
    """The fix-ca1859.py script, loaded as a module."""
    return load_script("fix-ca1859")


@pytest.fixture
def fix_ca2016_module() -> ModuleType:
    """The fix-ca2016.py script, loaded as a module."""
    return load_script("fix-ca2016")


@pytest.fixture
def fix_ca2201_module() -> ModuleType:
    """The fix-ca2201.py script, loaded as a module."""
    return load_script("fix-ca2201")


@pytest.fixture
def fix_syslib1045_module() -> ModuleType:
    """The fix-syslib1045.py script, loaded as a module. It wraps the CLI, so the
    tested part is the loop's progress detection and the dry-run candidate scan."""
    return load_script("fix-syslib1045")


@pytest.fixture
def fix_ca2007_module() -> ModuleType:
    """The fix-ca2007.py script, loaded as a module."""
    return load_script("fix-ca2007")


@pytest.fixture
def fix_cs1998_module() -> ModuleType:
    """The fix-cs1998.py script, loaded as a module. It rewrites method
    signatures and returns, so the tested part is the rewrite and its refusals."""
    return load_script("fix-cs1998")


@pytest.fixture
def fix_comments_module() -> ModuleType:
    """The fix-comments.py script, loaded as a module. It deletes comments on
    purpose, so its removal and blank-line tidying are unit-tested."""
    return load_script("fix-comments")
