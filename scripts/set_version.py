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

# Bust GitHub camo / shields CDN caches after each release (same URL otherwise sticks for hours).
_SHIELDS_PKG_VERSION = re.compile(
    r"(https://img\.shields\.io/pypi/[^)]+?)(?:&pkg_version=[^&)\s]+)?(\)|])",
)
_DEMO_PNG = re.compile(
    r"!\[[^\]]*\]\(https://raw\.githubusercontent\.com/infroware/tfbrief/refs/tags/v[^/]+/docs/demo\.png\)",
)
_DEMO_FIXTURE = re.compile(
    r"\[.minimal-plan\.json.\]\(https://github\.com/infroware/tfbrief/blob/v[^/]+/fixtures/minimal-plan\.json\)",
)


def _demo_png_markdown(version: str) -> str:
    alt = "TfBrief terminal output: summary, resource actions, and attribute diffs"
    url = f"https://raw.githubusercontent.com/infroware/tfbrief/refs/tags/v{version}/docs/demo.png"
    return f"![{alt}]({url})"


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
        readme, n = re.subn(
            _SHIELDS_PKG_VERSION,
            rf"\1&pkg_version={version}\2",
            readme,
        )
        readme, _ = re.subn(_DEMO_PNG, _demo_png_markdown(version), readme)
        readme, _ = re.subn(
            _DEMO_FIXTURE,
            f"[`minimal-plan.json`](https://github.com/infroware/tfbrief/blob/v{version}/fixtures/minimal-plan.json)",
            readme,
        )
        # Legacy HTML demo block → markdown PNG (PyPI does not show SVG inside <details>).
        readme, _ = re.subn(
            r'<img src="https://raw\.githubusercontent\.com/infroware/tfbrief/refs/tags/v[^/]+/docs/demo\.(svg|png)"[^>]*/>',
            _demo_png_markdown(version),
            readme,
        )
        README.write_text(readme, encoding="utf-8", newline="\n")

    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())