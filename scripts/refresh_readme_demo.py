#!/usr/bin/env python3
"""Embed TfBrief demo output in README.md between CI-managed markers."""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
README = ROOT / "README.md"
PYPROJECT = ROOT / "pyproject.toml"
FIXTURE = ROOT / "fixtures" / "ci-demo-plan.json"
DEMO_SVG = ROOT / "docs" / "demo.svg"
DEMO_PNG = ROOT / "docs" / "demo.png"
GITHUB_REPO = "infroware/tfbrief"
START = "<!-- tfbrief-demo:start -->"
END = "<!-- tfbrief-demo:end -->"
CSI = re.compile(r"\x1b\[([0-9;]*)m")
CSI_STRIP = re.compile(r"\x1b\[[0-9;]*m")

# Bold foreground 31–37 / background 41–47 — tuned for black terminal (CI log).
DEMO_BG = "#000000"
DEMO_FG = "#f0f6fc"
FONT_SIZE = 12
LINE_HEIGHT = 15.6
CHAR_WIDTH = 7.05
PAD = 12
FG = {
    "31": "#ff7b72",
    "32": "#3fb950",
    "33": "#ffa657",
    "34": "#79c0ff",
    "35": "#d2a8ff",
    "36": "#56d4dd",
    "37": "#f0f6fc",
}
BG = {
    "41": "#da3633",
    "42": "#238636",
    "43": "#9e6a03",
    "44": "#1f6feb",
    "45": "#8957e5",
    "46": "#39d353",
    "47": "#8b949e",
}


@dataclass
class StyleState:
    fg: str
    bg: str | None
    bold: bool


@dataclass
class Run:
    text: str
    fg: str
    bg: str | None
    bold: bool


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


def apply_sgr(code: str, state: StyleState) -> None:
    if not code or code == "0":
        state.fg = DEMO_FG
        state.bg = None
        state.bold = False
        return
    for part in code.split(";"):
        if not part:
            continue
        if part == "0":
            state.fg = DEMO_FG
            state.bg = None
            state.bold = False
        elif part == "1":
            state.bold = True
        elif part in FG:
            state.fg = FG[part]
        elif part in BG:
            state.bg = BG[part]


def ansi_runs(text: str) -> list[Run]:
    state = StyleState(DEMO_FG, None, False)
    runs: list[Run] = []
    buffer = ""

    def flush() -> None:
        nonlocal buffer
        if not buffer:
            return
        runs.append(Run(buffer, state.fg, state.bg, state.bold))
        buffer = ""

    for index, chunk in enumerate(CSI.split(text)):
        if index % 2 == 1:
            flush()
            apply_sgr(chunk, state)
        else:
            buffer += chunk
    flush()
    return runs


def merge_runs(runs: list[Run]) -> list[Run]:
    merged: list[Run] = []
    for run in runs:
        if not run.text:
            continue
        if merged and (
            merged[-1].fg == run.fg
            and merged[-1].bg == run.bg
            and merged[-1].bold == run.bold
        ):
            merged[-1].text += run.text
        else:
            merged.append(Run(run.text, run.fg, run.bg, run.bold))
    return merged


def display_cols(text: str) -> int:
    """Approximate terminal columns (wide emoji count as 2)."""
    cols = 0
    for char in CSI_STRIP.sub("", text):
        code = ord(char)
        if code > 0xFFFF or 0x1F300 <= code <= 0x1FAFF:
            cols += 2
        else:
            cols += 1
    return cols


def run_advance(text: str) -> float:
    return display_cols(text) * CHAR_WIDTH


def ansi_to_svg(demo_ansi: str) -> tuple[str, int, int]:
    lines = demo_ansi.rstrip("\n").split("\n")
    max_cols = max((display_cols(line) for line in lines), default=0)
    width = int(max_cols * CHAR_WIDTH + PAD * 2)
    height = int(len(lines) * LINE_HEIGHT + PAD * 2)

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" preserveAspectRatio="xMinYMin meet" role="img" '
        f'aria-label="TfBrief example output">',
        f'<rect width="100%" height="100%" fill="{DEMO_BG}"/>',
    ]

    for line_index, line in enumerate(lines):
        y = PAD + (line_index + 1) * LINE_HEIGHT - 3
        x = PAD
        runs = merge_runs(ansi_runs(line))
        if not runs and line == "":
            continue

        line_open = (
            f'<text y="{y}" font-family="ui-monospace,Menlo,Consolas,monospace" '
            f'font-size="{FONT_SIZE}">'
        )
        tspans: list[str] = []
        for run in runs:
            if run.bg:
                bar_w = run_advance(run.text)
                bar_y = y - FONT_SIZE + 2
                parts.append(
                    f'<rect x="{x:.2f}" y="{bar_y:.2f}" width="{bar_w:.2f}" '
                    f'height="{FONT_SIZE + 2}" fill="{run.bg}"/>'
                )
            weight = ' font-weight="600"' if run.bold else ""
            tspans.append(
                f'<tspan x="{x:.2f}" fill="{run.fg}"{weight}>'
                f"{html.escape(run.text)}</tspan>"
            )
            x += run_advance(run.text)
        if tspans:
            parts.append(line_open + "".join(tspans) + "</text>")

    parts.append("</svg>")
    return "\n".join(parts), width, height


def package_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', text, flags=re.M)
    if not match:
        raise SystemExit("Could not read version from pyproject.toml")
    return match.group(1)


def demo_image_url(version: str, ext: str) -> str:
    """Absolute URL; PyPI allows PNG from GitHub raw, not inline SVG HTML."""
    return (
        f"https://raw.githubusercontent.com/{GITHUB_REPO}/refs/tags/v{version}/docs/demo.{ext}"
    )


def write_png_from_svg() -> None:
    """PNG via PyMuPDF first so CI and dev machines produce the same bytes."""

    def png_via_pymupdf() -> bool:
        for importer in ("pymupdf", "fitz"):
            try:
                fitz = __import__(importer)
                doc = fitz.open(stream=DEMO_SVG.read_bytes(), filetype="svg")
                pix = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2))
                DEMO_PNG.write_bytes(pix.tobytes("png"))
                return True
            except (ImportError, OSError):
                continue
        return False

    if png_via_pymupdf():
        return

    attempts = [
        ["rsvg-convert", "-o", str(DEMO_PNG), str(DEMO_SVG)],
        ["magick", "convert", str(DEMO_SVG), str(DEMO_PNG)],
    ]
    for cmd in attempts:
        try:
            subprocess.run(cmd, check=True, capture_output=True)
            return
        except (FileNotFoundError, subprocess.CalledProcessError):
            continue
    try:
        import cairosvg  # type: ignore[import-untyped]

        DEMO_PNG.write_bytes(cairosvg.svg2png(bytestring=DEMO_SVG.read_bytes()))
    except (ImportError, OSError) as error:
        raise SystemExit(
            "pip install pymupdf (preferred), or install rsvg-convert / ImageMagick / cairosvg"
        ) from error


def build_block(version: str, demo: str) -> str:
    fixture = f"https://github.com/{GITHUB_REPO}/blob/v{version}/fixtures/ci-demo-plan.json"
    transcript = CSI_STRIP.sub("", normalize_newlines(demo)).rstrip()
    return f"""{START}
### Example: CI terminal output

This is the real output of the CI demo command, using one sample of each resource action from [`ci-demo-plan.json`]({fixture}):

```bash
python -m tfbrief < fixtures/ci-demo-plan.json
```

```text
{transcript}
```
{END}"""


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "")


def _apply_readme_version(readme: str, version: str) -> str:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    from set_version import apply_readme_version

    return apply_readme_version(readme, version)


def main() -> int:
    demo = normalize_newlines(render_demo())
    block = build_block(package_version(), demo)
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
