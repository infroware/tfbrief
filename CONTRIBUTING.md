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

**Keep GitHub and PyPI in sync**

1. Merge doc or feature changes to `main`.
2. Run `python scripts/set_version.py X.Y.Z` (updates `pyproject.toml`, `__init__.py`, and README badge cache keys).
3. Commit, push `main`, wait for CI green.
4. Tag `vX.Y.Z` on that commit and push the tag — PyPI long description comes from `README.md` in the tagged tree.

GitHub always shows `main`; PyPI lags until the next tag. Avoid editing PyPI’s project page by hand.