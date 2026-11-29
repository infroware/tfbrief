#!/usr/bin/env python3
"""Set package version for release builds (used by CI from git tags)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT / "src" / "tfbrief" / "__init__.py"
PYPROJECT = ROOT / "pyproject.toml"
README = ROOT / "README.md"
ACTION_YML = ROOT / ".github" / "actions" / "tfbrief" / "action.yml"

_PYPI_BADGE = re.compile(
    r"\[!\[PyPI version\]\(https://img\.shields\.io/[^)]+\)\]\(https://pypi\.org/project/tfbrief/\)"
)
_PYTHON_BADGE = re.compile(
    r"\[!\[Python\]\(https://img\.shields\.io/pypi/pyversions/tfbrief\.svg[^)]*\)\]\(https://pypi\.org/project/tfbrief/\)"
)
_DEMO_PNG = re.compile(
    r"!\[[^\]]*\]\(https://raw\.githubusercontent\.com/infroware/tfbrief/refs/tags/v[^/]+/docs/demo\.png\)"
)
_DEMO_FIXTURE = re.compile(
    r"\[.minimal-plan\.json.\]\(https://github\.com/infroware/tfbrief/blob/v[^/]+/fixtures/minimal-plan\.json\)"
)
_ACTION_REF = re.compile(r"(infroware/tfbrief/\.github/actions/tfbrief@)v[\d.]+")
_PACKAGE_DEFAULT = re.compile(r'(default: tfbrief==)[\d.]+')
_PIN_LINE = re.compile(
    r"Pin the `@v[\d.]+` ref to a release tag\. The action defaults to `package: tfbrief==[\d.]+`\."
)


def read_pyproject_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', text, flags=re.M)
    if not match:
        raise ValueError("Could not read version from pyproject.toml")
    return match.group(1)


def _demo_png_markdown(version: str) -> str:
    alt = "TfBrief terminal output: summary, resource actions, and attribute diffs"
    url = f"https://raw.githubusercontent.com/infroware/tfbrief/refs/tags/v{version}/docs/demo.png"
    return f"![{alt}]({url})"


def pypi_badge_markdown(version: str) -> str:
    """Static shields badge: version is in the URL so GitHub camo cache tracks releases."""
    badge = (
        f"https://img.shields.io/badge/PyPI-{version}-3775A9"
        f"?logo=pypi&logoColor=white&pkg_version={version}"
    )
    return f"[![PyPI version]({badge})](https://pypi.org/project/tfbrief/)"


def python_badge_markdown(version: str) -> str:
    badge = (
        f"https://img.shields.io/pypi/pyversions/tfbrief.svg"
        f"?logo=python&logoColor=white&pkg_version={version}"
    )
    return f"[![Python]({badge})](https://pypi.org/project/tfbrief/)"


def apply_readme_version(readme: str, version: str) -> str:
    """Sync README pins (badges, demo URLs, action examples) to a release version."""
    readme, n_pypi = re.subn(_PYPI_BADGE, pypi_badge_markdown(version), readme, count=1)
    if n_pypi == 0:
        # Legacy dynamic /pypi/v/ badge → static label badge.
        legacy = re.compile(
            r"\[!\[PyPI version\]\(https://img\.shields\.io/pypi/v/tfbrief\.svg[^)]*\)\]\(https://pypi\.org/project/tfbrief/\)"
        )
        readme, _ = re.subn(legacy, pypi_badge_markdown(version), readme, count=1)

    readme, _ = re.subn(_PYTHON_BADGE, python_badge_markdown(version), readme, count=1)
    readme, _ = re.subn(_DEMO_PNG, _demo_png_markdown(version), readme)
    readme, _ = re.subn(
        _DEMO_FIXTURE,
        f"[`minimal-plan.json`](https://github.com/infroware/tfbrief/blob/v{version}/fixtures/minimal-plan.json)",
        readme,
    )
    readme, _ = re.subn(
        r'<img src="https://raw\.githubusercontent\.com/infroware/tfbrief/refs/tags/v[^/]+/docs/demo\.(svg|png)"[^>]*/>',
        _demo_png_markdown(version),
        readme,
    )
    readme, _ = re.subn(_ACTION_REF, lambda m: f"{m.group(1)}v{version}", readme)
    readme, _ = re.subn(
        _PIN_LINE,
        f"Pin the `@v{version}` ref to a release tag. The action defaults to `package: tfbrief=={version}`.",
        readme,
        count=1,
    )
    return readme


def apply_action_default(version: str) -> None:
    if not ACTION_YML.is_file():
        return
    text = ACTION_YML.read_text(encoding="utf-8")
    text, n = re.subn(_PACKAGE_DEFAULT, lambda m: f"{m.group(1)}{version}", text, count=1)
    if n == 1:
        ACTION_YML.write_text(text, encoding="utf-8", newline="\n")


def assert_readme_version_synced(readme: str, version: str) -> None:
    """Raise AssertionError when README badge cache keys drift from pyproject."""
    expected = f"pkg_version={version}"
    if expected not in readme:
        raise AssertionError(
            f"README missing {expected!r}. Run: python scripts/set_version.py {version}"
        )
    if f"tfbrief@v{version}" not in readme:
        raise AssertionError(f"README action refs not pinned to v{version}")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: set_version.py <version>", file=sys.stderr)
        return 1
    version = sys.argv[1].lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+([a-zA-Z0-9.-]*)?", version):
        print(f"Invalid version: {version!r}", file=sys.stderr)
        return 1

    init_text = INIT.read_text(encoding="utf-8")
    init_text, n = re.subn(
        r'^__version__ = ".*"$',
        f'__version__ = "{version}"',
        init_text,
        count=1,
        flags=re.M,
    )
    if n != 1:
        print("Could not update __version__ in __init__.py", file=sys.stderr)
        return 1
    INIT.write_text(init_text, encoding="utf-8", newline="\n")

    proj = PYPROJECT.read_text(encoding="utf-8")
    proj, n = re.subn(
        r'^version = ".*"$',
        f'version = "{version}"',
        proj,
        count=1,
        flags=re.M,
    )
    if n != 1:
        print("Could not update version in pyproject.toml", file=sys.stderr)
        return 1
    PYPROJECT.write_text(proj, encoding="utf-8", newline="\n")

    if README.is_file():
        readme = README.read_text(encoding="utf-8")
        readme = apply_readme_version(readme, version)
        README.write_text(readme, encoding="utf-8", newline="\n")

    apply_action_default(version)
    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())