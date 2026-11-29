# Contributing to TfBrief

## Setup

```bash
git clone https://github.com/infroware/tfbrief.git
cd tfbrief
pip install -e .
```

Requires Python 3.10+.

## Tests

```bash
python -m pytest
```

## README demo image

After changing terminal output formatting, refresh the SVG used in the README:

```bash
python scripts/refresh_readme_demo.py
```

## Releases

Releases are published to PyPI from GitHub Actions when a `v*.*.*` tag is pushed (trusted publishing). Do not upload wheels manually unless you are maintaining the release pipeline.