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
python -m unittest discover -s tests -v
```

## README demo image

After changing terminal output formatting, refresh the SVG/PNG used in the README (PNG is what PyPI shows; SVG is kept for GitHub fidelity):

```bash
# Windows: pip install pymupdf  OR use WSL with librsvg2-bin
python scripts/refresh_readme_demo.py
git add README.md docs/demo.svg docs/demo.png
```

CI checks that these files match the generator (no auto-push to protected `main`).

## Releases

Releases are published to PyPI from GitHub Actions when a `v*.*.*` tag is pushed (trusted publishing). Do not upload wheels manually unless you are maintaining the release pipeline.

**Keep GitHub and PyPI in sync**

1. Merge doc or feature changes to `main`.
2. Run `python scripts/set_version.py X.Y.Z` (updates `pyproject.toml`, `__init__.py`, README badges/action pins, and composite-action default). The PyPI badge uses a **static** shields label (`PyPI-X.Y.Z`) so GitHub does not serve a stale cached image after release.
3. Commit, push `main`, wait for CI green.
4. Tag `vX.Y.Z` on that commit and push the tag — **Publish to PyPI** uploads to PyPI and creates/updates the matching **GitHub Release** (`Latest` points at the new tag).

PyPI long description comes from `README.md` in the tagged tree. GitHub **Releases** are not created for `workflow_dispatch`-only runs (use a tag push for a full release). If you published a Release in the UI first, the `release: published` event still builds PyPI but skips auto-creating a Release (it already exists).

GitHub always shows `main`; PyPI and the Releases page update when you push a version tag. Avoid editing PyPI’s project page by hand.