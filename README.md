<h1 align="center"><img src="https://raw.githubusercontent.com/infroware/tfbrief/main/docs/assets/tfbrief-icon.svg" width="56" height="56" alt="TfBrief icon" align="center">&nbsp; TfBrief</h1>

[![PyPI version](https://img.shields.io/badge/PyPI-0.1.12-3775A9?logo=pypi&logoColor=white&pkg_version=0.1.12)](https://pypi.org/project/tfbrief/)
[![Python](https://img.shields.io/pypi/pyversions/tfbrief.svg?logo=python&logoColor=white&pkg_version=0.1.12)](https://pypi.org/project/tfbrief/)

**TfBrief** is a **dependency-free** Python package that formats [`terraform show -json`](https://developer.hashicorp.com/terraform/cli/commands/show) into **human-readable CI logs** and **Markdown for pull-request reviews**: summary panels, resource actions, and attribute diffs—no jq scripts and no third-party runtime deps (stdlib only).

- **Terraform / OpenTofu plan formatter** for pipelines and **PR comments**
- **`--format markdown`** for `GITHUB_STEP_SUMMARY` and issue comments
- **`pip install tfbrief`** — one pipe on stdout; optional **`--has-changes`** apply gate

**Canonical docs:** this README on [GitHub `main`](https://github.com/infroware/tfbrief/blob/main/README.md). [PyPI](https://pypi.org/project/tfbrief/) copies it on each **release** (push a `v*.*.*` tag after merging doc changes).

**Install from PyPI:** [pypi.org/project/tfbrief](https://pypi.org/project/tfbrief/)

<!-- tfbrief-demo:start -->
### Example: CI terminal output

This is the real output of the CI demo command, using one sample of each resource action from [`ci-demo-plan.json`](fixtures/ci-demo-plan.json). CI refreshes this preview and transcript from the formatter's actual ANSI output on pushes to `main` or `master`; the CLI output is unchanged.

```bash
python -m tfbrief < fixtures/ci-demo-plan.json
```

![Colorized TfBrief CI output](https://raw.githubusercontent.com/infroware/tfbrief/main/docs/demo.svg)

<details>
<summary>View or copy the plain-text transcript</summary>

```text
                                TfBrief 📋 Terraform 1.9.0
+-------------------+-------+------------------------------------------------------------+
| ACTION            | COUNT | RESOURCE / OUTPUT                                          |
+-------------------+-------+------------------------------------------------------------+
| 🟣 REPLACE        | 1     | azurerm_linux_virtual_machine.app                          |
+-------------------+-------+------------------------------------------------------------+
| 🔴 DELETE         | 1     | azurerm_public_ip.legacy                                   |
+-------------------+-------+------------------------------------------------------------+
| 🟡 UPDATE         | 1     | azurerm_storage_account.legacy                             |
+-------------------+-------+------------------------------------------------------------+
| 🟢 CREATE         | 1     | azurerm_resource_group.core                                |
+-------------------+-------+------------------------------------------------------------+
| 🔵 STOP MANAGING  | 1     | azurerm_network_interface.orphan                           |
+-------------------+-------+------------------------------------------------------------+
| 📤 OUTPUT CHANGES | 1     | application_gateway_public_ip                              |
+-------------------+-------+------------------------------------------------------------+
🔵  Stop managing removes Terraform tracking. The resource stays in place.
╔════════════════════════════════════════════════════════════════════════════════════════╗
║         ⚠️  2 DESTRUCTIVE CHANGES (REPLACE / DELETE) — REVIEW BEFORE APPLY  🔥         ║
╚════════════════════════════════════════════════════════════════════════════════════════╝


ATTRIBUTE DIFFS
🟣 REPLACE  azurerm_linux_virtual_machine  azurerm_linux_virtual_machine.app
+--------------------------+------------------------------+------------------------------+
| ATTRIBUTE                | BEFORE                       | AFTER                        |
+--------------------------+------------------------------+------------------------------+
| id                       | (not set)                    | (known after apply)          |
+--------------------------+------------------------------+------------------------------+
| size                     | "Standard_D2s_v3"            | "Standard_D4s_v3"            |
+--------------------------+------------------------------+------------------------------+
| zone                     | "1"                          | "2"                          |
+--------------------------+------------------------------+------------------------------+

🟡 UPDATE  azurerm_storage_account  azurerm_storage_account.legacy
+--------------------------+------------------------------+------------------------------+
| ATTRIBUTE                | BEFORE                       | AFTER                        |
+--------------------------+------------------------------+------------------------------+
| account_replication_type | "LRS"                        | "GRS"                        |
+--------------------------+------------------------------+------------------------------+
| tags.env                 | "dev"                        | "staging"                    |
+--------------------------+------------------------------+------------------------------+

🔵 STOP MANAGING  azurerm_network_interface  azurerm_network_interface.orphan
+--------------------------+------------------------------+------------------------------+
| ATTRIBUTE                | BEFORE                       | AFTER                        |
+--------------------------+------------------------------+------------------------------+
| name                     | "nic-legacy-imported"        | (not set)                    |
+--------------------------+------------------------------+------------------------------+


OUTPUT CHANGES
📤  OUTPUT  application_gateway_public_ip
+--------------------------+------------------------------+------------------------------+
| ATTRIBUTE                | BEFORE                       | AFTER                        |
+--------------------------+------------------------------+------------------------------+
| application_gateway_pub… | "20.10.1.5"                  | "20.10.1.8"                  |
+--------------------------+------------------------------+------------------------------+
```

</details>
<!-- tfbrief-demo:end -->

## Why TfBrief?

HashiCorp’s JSON plan is complete but awkward in **pull request checks** and **pipeline logs**. TfBrief is a small Python CLI focused on **infrastructure-as-code** workflows: operators see what will **create, update, or delete** before apply, without a JSON viewer or custom jq scripts.

Typical fit: **Terraform** modules in **GitHub Actions**, **GitLab CI**, or any job that already runs `terraform plan -out=tfplan`.

### OpenTofu

[OpenTofu](https://opentofu.org/) uses the same JSON plan shape as Terraform. Pipe **`tofu show -json tfplan`** into TfBrief the same way as `terraform show -json`.

## Install

```bash
pip install tfbrief
```

Requires Python 3.10+. The `tfbrief` command is on your PATH after install.

**Contributors** (editable install from a clone):

```bash
pip install -e .
```

## Usage

After `terraform plan -out=tfplan`, pipe the JSON plan into TfBrief:

```bash
terraform show -json tfplan | tfbrief
tfbrief plan.json
```

That prints a plan summary with per-action counts and resources, followed by attribute diffs for creates, updates, replacements, deletes, and outputs (see example above).

`tfbrief --help` and `tfbrief --version` are available. Set `NO_COLOR=1` or pass `--no-color` to disable ANSI colors.

### Markdown (pull request summaries)

For PR comments or `GITHUB_STEP_SUMMARY`, emit Markdown instead of ANSI terminal output:

```bash
terraform show -json tfplan | tfbrief --format markdown
```

Short form: `--format=markdown` or `--format md`.

**Saving Markdown to a file on Windows:** In [Windows PowerShell 5.1](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_redirection), `>` / `>>` use Unicode (often UTF-16 LE), not the process stdout encoding — `PYTHONIOENCODING` alone does not fix that. Prefer one of:

```powershell
Get-Content plan.json | python -m tfbrief --format markdown | Out-File -Encoding utf8 plan-summary.md
```

```bash
# Git Bash or WSL
terraform show -json tfplan | tfbrief --format markdown > plan-summary.md
```

See [about_Character_Encoding](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_character_encoding). Linux runners (`GITHUB_STEP_SUMMARY`, `>>`) use UTF-8 by default.

**Markdown in another repo:** copy [docs/examples/pr-plan-summary.yml](docs/examples/pr-plan-summary.yml) into `.github/workflows/`. The default install is **`pip install tfbrief`** from PyPI; optional env vars install from a Git ref for prerelease testing.

### Optional: `--has-changes` (apply gate)

Same JSON input, different output — **no** formatted report. Stdout is only `true` or `false` so scripts can skip apply when the plan is empty:

```bash
terraform show -json tfplan | tfbrief --has-changes
# true
```

Plans with only `no-op` / `read` actions (and no output changes) print `false`. Resource or output changes print `true`. Invalid JSON prints an error to stderr and exits `1`.

Typical pattern — log for humans, gate for apply:

```bash
terraform plan -out=tfplan
terraform show -json tfplan | tfbrief
if [ "$(terraform show -json tfplan | tfbrief --has-changes)" = "true" ]; then
  terraform apply tfplan
fi
```

You do **not** need `--has-changes` if you only want readable CI logs or apply manually.

### GitHub Actions

**Composite action** (no hand-rolled `pip install`):

```yaml
- run: terraform plan -out=tfplan
- run: terraform show -json tfplan > plan.json

- uses: infroware/tfbrief/.github/actions/tfbrief@v0.1.12
  with:
    plan-path: plan.json

- uses: infroware/tfbrief/.github/actions/tfbrief@v0.1.12
  with:
    plan-path: plan.json
    format: markdown
    append-summary: "true"

- id: gate
  uses: infroware/tfbrief/.github/actions/tfbrief@v0.1.12
  with:
    plan-path: plan.json
    has-changes: "true"

- if: steps.gate.outputs.has-changes == 'true'
  run: terraform apply tfplan
```

Pin the `@v0.1.12` ref to a release tag. The action defaults to `package: tfbrief==0.1.12`. Override `package` only if you need a different PyPI version or a git ref.

**Shell one-liner:**

```yaml
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install -q tfbrief && terraform show -json tfplan | tfbrief
```

Post a Markdown plan summary on pull requests: use [docs/examples/pr-plan-summary.yml](docs/examples/pr-plan-summary.yml). It appends to `GITHUB_STEP_SUMMARY`, **updates one PR comment** (marker `<!-- tfbrief-plan-summary:v1 -->`), skips comments on **fork PRs** (read-only token), and tolerates comment permission errors.

## Security

TfBrief redacts values when:

- Terraform marks them in `before_sensitive` / `after_sensitive`, or
- The attribute path looks secret-like (`password`, `token`, `api_key`, `client_secret`, `db_master_password`, `kubeconfig`, `user_data`, `shared_key`, nested segments, and similar), or
- The resource type is a known secret kind (`azurerm_key_vault_secret`, `kubernetes_secret`, `aws_secretsmanager_secret_version`, `tls_private_key`, `random_password`, and similar) and the field is a payload attribute such as `value` or `data`, or
- The value itself looks like a secret: `Password=` connection strings, a PEM private key, an AWS access-key id, a GitHub/GitLab/Slack/Stripe token, a JWT, or a URI with embedded credentials such as `postgres://user:pass@host`.

Check-result failure messages are redacted the same way, so a policy
check that echoes a value cannot leak it into CI logs.

Set **`TFBRIEF_REDACT_PATTERNS`** to a comma-separated list of extra regexes (attribute path or segment) for custom names, e.g. `internal_id,^.+\.vault\.`. Invalid entries are ignored and a warning is printed to stderr.

Redaction is **best-effort** (naming heuristics miss custom fields). Treat all CI and PR output as sensitive; use Terraform `sensitive = true` on values that must not appear in logs.

Plans larger than 100 MB are rejected, and excessively nested plans fail
with a clean error instead of a crash. See [`SECURITY.md`](SECURITY.md)
for vulnerability reporting, supply-chain notes, and the CI security scans
(Bandit, Semgrep, pip-audit, Gitleaks, CodeQL).

## License

MIT — see [LICENSE](LICENSE).
