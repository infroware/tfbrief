# TfBrief

[![PyPI version](https://img.shields.io/pypi/v/tfbrief.svg?logo=pypi&logoColor=white&label=PyPI&cacheSeconds=300)](https://pypi.org/project/tfbrief/)
[![Python](https://img.shields.io/pypi/pyversions/tfbrief.svg?logo=python&logoColor=white&cacheSeconds=300)](https://pypi.org/project/tfbrief/)

**TfBrief** turns [`terraform show -json`](https://developer.hashicorp.com/terraform/cli/commands/show) plan output into **readable CI logs**: a summary panel, per-resource actions, and attribute-level diffs. Use it in **Terraform**, **GitHub Actions**, and other **DevOps / IaC** pipelines when raw JSON is too noisy for reviewers.

- **Terraform plan review** without scrolling megabytes of JSON
- **CI/CD** friendly — stdlib only, `pip install tfbrief`, one pipe on stdout
- Optional **`--has-changes`** boolean for conditional `terraform apply`

**Install from PyPI:** [pypi.org/project/tfbrief](https://pypi.org/project/tfbrief/)

<!-- tfbrief-demo:start -->
<details open>
<summary><strong>Example output</strong> (fixture <a href="fixtures/minimal-plan.json"><code>minimal-plan.json</code></a>)</summary>

<div style="width:100%;overflow-x:auto">
  <img src="docs/demo.svg" alt="TfBrief terminal output: summary, resource actions, and attribute diffs" style="display:block;width:auto;max-width:none;height:auto;background:#000000;border-radius:6px"/>
</div>

</details>
<!-- tfbrief-demo:end -->

## Why TfBrief?

Hashicorp’s JSON plan is complete but awkward in **pull request checks** and **pipeline logs**. TfBrief is a small Python CLI focused on **infrastructure-as-code** workflows: operators see what will **create, update, or delete** before apply, without a JSON viewer or custom jq scripts.

Typical fit: **Terraform** modules in **GitHub Actions**, **GitLab CI**, or any job that already runs `terraform plan -out=tfplan`.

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
```

That prints the summary panel, resource table, and attribute diffs (see example above).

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

**Try on GitHub before a PyPI release:** copy [docs/examples/pr-plan-summary.yml](docs/examples/pr-plan-summary.yml) into another repo’s `.github/workflows/`, set `TFBRIEF_GIT_REF` to the TfBrief branch you pushed, open a PR or run `workflow_dispatch`, then check the job **Summary** and the PR comment.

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

```yaml
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install -q tfbrief && terraform show -json tfplan | tfbrief
```

Post a Markdown plan summary on pull requests (pseudo-steps — wire to your PR comment action):

```yaml
- name: Plan summary (Markdown)
  run: |
    terraform show -json tfplan | tfbrief --format markdown > plan-summary.md
- name: Comment on PR
  uses: actions/github-script@v7
  with:
    script: |
      const fs = require('fs');
      const body = fs.readFileSync('plan-summary.md', 'utf8');
      github.rest.issues.createComment({
        owner: context.repo.owner,
        repo: context.repo.repo,
        issue_number: context.issue.number,
        body,
      });
```

Or append to the job summary:

```yaml
- run: |
    echo '## Terraform plan' >> $GITHUB_STEP_SUMMARY
    terraform show -json tfplan | tfbrief --format markdown >> $GITHUB_STEP_SUMMARY
```

Add `--has-changes` in a separate step only when a later step should run `terraform apply` conditionally.

## Security

Redaction is **best-effort**. Treat CI logs as sensitive.

## License

MIT — see [LICENSE](LICENSE).