# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 0.1.x   | :white_check_mark: |

## Reporting a Vulnerability

TfBrief formats `terraform show -json` output, which can contain secrets.
If you find a vulnerability — especially a way for a secret to leak into
CI logs, `GITHUB_STEP_SUMMARY`, or a PR comment — please report it
privately instead of opening a public issue.

Email **support@infroware.com** with:

- a description of the issue and its impact,
- steps to reproduce (a minimal plan JSON is ideal — use fake values),
- the TfBrief version you tested.

We will acknowledge your report, work on a fix, and credit you in the
release notes if you would like that.

## What TfBrief Does (and Does Not) Guarantee

Redaction is **best-effort**. TfBrief redacts values when Terraform marks
them sensitive, when the attribute path looks secret-like, or when the
value itself matches a known secret shape (PEM keys, AWS access keys,
GitHub/GitLab/Slack/Stripe tokens, JWTs, URIs with embedded credentials,
and `Password=` connection strings).

It cannot know about secret names or formats it has never seen. Treat all
CI and PR output as sensitive, use Terraform `sensitive = true` on values
that must not appear in logs, and set `TFBRIEF_REDACT_PATTERNS` for
custom secret names in your environment.

## Supply Chain

- TfBrief has **no runtime dependencies** (Python standard library only).
- GitHub Actions in this repo are pinned to commit SHAs, not mutable tags.
- Releases to PyPI use trusted publishing (OIDC) and build-provenance
  attestation.
- Security scans (Bandit, Semgrep, pip-audit, Gitleaks, CodeQL) run on
  every push and pull request — see `.github/workflows/security.yml`
  and `.github/workflows/codeql.yml`.
