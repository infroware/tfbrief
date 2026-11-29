#!/usr/bin/env python3

import sys
import unittest
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from set_version import apply_readme_version, pypi_badge_markdown  # noqa: E402


class TestSetVersion(unittest.TestCase):
    def test_static_pypi_badge_contains_version(self):
        md = pypi_badge_markdown("1.2.3")
        self.assertIn("PyPI-1.2.3", md)
        self.assertIn("pkg_version=1.2.3", md)

    def test_apply_upgrades_legacy_dynamic_badge(self):
        readme = """# Test

[![PyPI version](https://img.shields.io/pypi/v/tfbrief.svg?logo=pypi&logoColor=white&label=PyPI&cacheSeconds=300&pkg_version=0.0.1)](https://pypi.org/project/tfbrief/)

- uses: infroware/tfbrief/.github/actions/tfbrief@v0.0.1
"""
        out = apply_readme_version(readme, "0.2.0")
        self.assertIn("PyPI-0.2.0", out)
        self.assertIn("pkg_version=0.2.0", out)
        self.assertIn("tfbrief@v0.2.0", out)
        self.assertNotIn("pypi/v/tfbrief", out)


if __name__ == "__main__":
    unittest.main()