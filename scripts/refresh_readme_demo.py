#!/usr/bin/env python3
"""Embed TfBrief demo output in README.md between CI-managed markers."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
README = ROOT / "README.md"
PYPROJECT = ROOT / "pyproject.toml"
FIXTURE = ROOT / "fixtures" / "ci-demo-plan.json"
START = "<!-- tfbrief-demo:start -->"
END = "<!-- tfbrief-demo:end -->"
CSI_STRIP = re.compile(r"\x1b\[[0-9;]*m")


def render_demo() -> str:
    env = os.environ.copy()
    env.pop("NO_COLOR", None)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-m", "tfbrief"],
        input=FIXTURE.read_bytes(),
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.decode("utf-8", errors="replace"))
    return proc.stdout.decode("utf-8")


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "")


def build_block(demo: str) -> str:
    fixture = "fixtures/ci-demo-plan.json"
    transcript = CSI_STRIP.sub("", normalize_newlines(demo)).rstrip()
    return f"""{START}
### Example: CI terminal output

Sample plan: [`ci-demo-plan.json`]({fixture}) (one sample of each resource action).

```bash
python -m tfbrief < fixtures/ci-demo-plan.json
```

```text
{transcript}
```
{END}"""


def _apply_readme_version(readme: str, version: str) -> str:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    from set_version import apply_readme_version

    return apply_readme_version(readme, version)


def package_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', text, flags=re.M)
    if not match:
        raise SystemExit("Could not read version from pyproject.toml")
    return match.group(1)


def main() -> int:
    demo = normalize_newlines(render_demo())
    block = build_block(demo)
    readme = README.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
    if not pattern.search(readme):
        print("README is missing tfbrief-demo markers.", file=sys.stderr)
        return 1
    version = package_version()
    readme = pattern.sub(block, readme, count=1)
    readme = _apply_readme_version(readme, version)
    README.write_text(readme, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())