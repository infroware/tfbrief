#!/usr/bin/env python3
"""Tests for TfBrief."""

import io
import json
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from tfbrief import review as pr


def plan_with(change, address="aws_thing.example"):
    return {
        "format_version": "1.2",
        "terraform_version": "1.17.2",
        "resource_changes": [
            {
                "address": address,
                "mode": "managed",
                "type": "aws_thing",
                "name": "example",
                "change": change,
            }
        ],
    }


def render_str(plan):
    buf = io.StringIO()
    with redirect_stdout(buf):
        pr.render(plan)
    return buf.getvalue()


def render_markdown_str(plan):
    buf = io.StringIO()
    with redirect_stdout(buf):
        pr.render_markdown(plan)
    return buf.getvalue()


def summary_table_block(out: str, plan: dict) -> str:
    header = pr.plan_report_header(plan)
    block = out.split(header, 1)[-1]
    if "ATTRIBUTE DIFFS" in block:
        block = block.split("ATTRIBUTE DIFFS", 1)[0]
    return block


class TestUnionSensitiveMask(unittest.TestCase):
    def test_before_side_redacted_when_only_after_mask_marks(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"tags": {"owner": "live-secret-value"}},
                "after": {"tags": {"owner": "rotated-value"}},
                "before_sensitive": {"other_field": True},
                "after_sensitive": {"tags": True},
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("live-secret-value", out)
        self.assertNotIn("rotated-value", out)
        self.assertGreaterEqual(out.count(pr.HIDDEN_VALUE), 2)

    def test_nested_after_mask_redacts_both_sides(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"config": {"nested": {"key": "old-nested-secret"}}},
                "after": {"config": {"nested": {"key": "new-nested-secret"}}},
                "before_sensitive": False,
                "after_sensitive": {"config": {"nested": {"key": True}}},
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("old-nested-secret", out)
        self.assertNotIn("new-nested-secret", out)

    def test_before_mask_alone_still_redacts_both_sides(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"token_value": "old-token"},
                "after": {"token_value": "new-token"},
                "before_sensitive": {"token_value": True},
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("old-token", out)
        self.assertNotIn("new-token", out)

    def test_name_heuristic_still_applies(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"db_password_hint": "hunter2"},
                "after": {"db_password_hint": "hunter3"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("hunter2", out)
        self.assertNotIn("hunter3", out)


class TestUnknownAndActions(unittest.TestCase):
    def test_unknown_still_shown_when_not_sensitive(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"name": "x"},
                "after": {"name": "x"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": {"name": True},
            }
        )
        self.assertIn("(known after apply)", render_str(plan))

    def test_noop_and_read_skipped_forget_listed(self):
        plan = {
            "resource_changes": [
                {
                    "address": "a.one",
                    "mode": "managed",
                    "type": "t",
                    "name": "one",
                    "change": {
                        "actions": ["no-op"],
                        "before": {},
                        "after": {},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "a.two",
                    "mode": "data",
                    "type": "t",
                    "name": "two",
                    "change": {
                        "actions": ["read"],
                        "before": None,
                        "after": {},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "a.three",
                    "mode": "managed",
                    "type": "t",
                    "name": "three",
                    "change": {
                        "actions": ["forget"],
                        "before": {},
                        "after": None,
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
            ]
        }
        out = render_str(plan)
        self.assertNotIn("a.one", out)
        self.assertNotIn("a.two", out)
        self.assertIn("a.three", out)
        self.assertIn("STOP MANAGING", out)


class TestOutputCaps(unittest.TestCase):
    def test_terminal_tables_have_full_horizontal_grid(self):
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"name": "x"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="a.b",
        )
        lines = render_str(plan).splitlines()
        table_rows = [index for index, line in enumerate(lines) if line.startswith("|")]

        self.assertTrue(table_rows)
        for index in table_rows:
            self.assertTrue(lines[index - 1].startswith("+"))
            self.assertTrue(lines[index + 1].startswith("+"))
        self.assertEqual({len(line) for line in lines if line.startswith("+")}, {90})

    def test_summary_and_resource_table_share_content_width(self):
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"name": "x"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="a.b",
        )
        out = render_str(plan)
        out = re.sub(r"\x1b\[[0-9;]*m", "", out)
        block = summary_table_block(out, plan)
        table_lines = [line for line in block.splitlines() if line.startswith("|")]
        self.assertEqual({pr.display_width(line) for line in table_lines}, {pr.TABLE_OUTER_WIDTH})

    def test_long_resource_table_stays_within_ci_width(self):
        address = "google_compute_instance." + "very_long_resource_name_" * 8
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"name": "x"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address=address,
        )
        out = render_str(plan)
        out = re.sub(r"\x1b\[[0-9;]*m", "", out)
        table = summary_table_block(out, plan)

        self.assertLessEqual(max(map(len, table.splitlines())), pr.PANEL_WIDTH + 2)
        self.assertIn("...", table)

    def test_resource_cap_notice_and_full_counts(self):
        changes = [
            {
                "address": f"aws_s3_bucket.b[{i}]",
                "mode": "managed",
                "type": "aws_s3_bucket",
                "name": "b",
                "change": {
                    "actions": ["create"],
                    "before": None,
                    "after": {"bucket": "b"},
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                },
            }
            for i in range(150)
        ]
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr.render({"resource_changes": changes}, pr.RenderContext())
        out = buf.getvalue()
        self.assertIn("150", out)
        self.assertIn("cap", out.lower())
        self.assertIn(str(pr.MAX_RESOURCES_SHOWN), out)
        table = summary_table_block(out, {"resource_changes": changes})
        listed = sum(1 for line in table.splitlines() if "aws_s3_bucket.b[" in line)
        self.assertEqual(listed, pr.MAX_RESOURCES_SHOWN)

    def test_field_cap_notice(self):
        after = {f"attr_{i:03d}": i for i in range(80)}
        before = {f"attr_{i:03d}": 0 for i in range(80)}
        plan = plan_with(
            {
                "actions": ["update"],
                "before": before,
                "after": after,
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        shown = sum(1 for line in out.splitlines() if "attr_" in line and "|" in line)
        self.assertEqual(shown, pr.MAX_FIELDS_SHOWN)
        self.assertIn("more attribute(s) not shown", out)

    def test_counts_unaffected_by_cap(self):
        changes = [
            {
                "address": f"t.r[{i}]",
                "mode": "managed",
                "type": "t",
                "name": "r",
                "change": {
                    "actions": ["delete"],
                    "before": {"id": str(i)},
                    "after": None,
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                },
            }
            for i in range(120)
        ]
        out = render_str({"resource_changes": changes})
        overview = summary_table_block(out, {"resource_changes": changes})
        self.assertIn("120", overview)


class TestApplyGateDetection(unittest.TestCase):
    def test_state_only_forget_requires_apply(self):
        self.assertTrue(pr.plan_has_changes(plan_with({"actions": ["forget"]})))

    def test_noop_and_read_only_do_not_require_apply(self):
        plan = {
            "resource_changes": [
                {"change": {"actions": ["no-op"]}},
                {"change": {"actions": ["read"]}},
            ]
        }
        self.assertFalse(pr.plan_has_changes(plan))

    def test_output_change_requires_apply(self):
        self.assertTrue(
            pr.plan_has_changes(
                {"resource_changes": [], "output_changes": {"endpoint": {"actions": ["update"]}}}
            )
        )


class TestStdoutEncoding(unittest.TestCase):
    """Protect the Unicode panel output from legacy Windows console encodings."""

    def run_cli(self, encoding):
        import os
        import subprocess

        env = dict(os.environ, PYTHONIOENCODING=encoding)
        env["PYTHONPATH"] = str(_SRC) + os.pathsep + env.get("PYTHONPATH", "")
        plan = json.dumps(
            plan_with(
                {
                    "actions": ["create"],
                    "before": None,
                    "after": {"x": 1},
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                }
            )
        )
        return subprocess.run(
            [sys.executable, "-m", "tfbrief"],
            input=plan.encode("utf-8"),
            capture_output=True,
            env=env,
            cwd=_ROOT,
        )

    def test_cp1252_stdout_does_not_crash(self):
        proc = self.run_cli("cp1252")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        out = proc.stdout.decode("utf-8", "replace")
        plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
        self.assertIn("TfBrief", plain)
        self.assertIn("Terraform", plain)
        self.assertIn("ACTION", plain)

    def test_utf8_output_is_identical_across_console_encodings(self):
        self.assertEqual(self.run_cli("cp1252").stdout, self.run_cli("utf-8").stdout)


class TestMarkdownOutput(unittest.TestCase):
    def test_markdown_output_is_capped_by_utf8_byte_size(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"description": "old"},
                "after": {"description": "🔐" * pr.MAX_MARKDOWN_BYTES},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_markdown_str(plan)
        self.assertLessEqual(len(out.encode("utf-8")), pr.MAX_MARKDOWN_BYTES)
        self.assertIn("Summary truncated to fit the comment size limit", out)

    def test_markdown_context_does_not_append_past_size_cap(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"description": "old"},
                "after": {"description": "🔐" * pr.MAX_MARKDOWN_BYTES},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        ctx = pr.RenderContext()
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr.render_markdown(plan, ctx)
        out = buf.getvalue()
        self.assertTrue(ctx.markdown_truncated)
        self.assertLessEqual(len(out.encode("utf-8")), pr.MAX_MARKDOWN_BYTES)
        self.assertTrue(out.endswith(pr.MARKDOWN_TRUNCATION_NOTE))

    def test_markdown_reports_capped_output_details(self):
        plan = {
            "resource_changes": [],
            "output_changes": {
                f"out_{index}": {
                    "actions": ["update"],
                    "before": index,
                    "after": index + 1,
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                }
                for index in range(pr.MAX_RESOURCES_SHOWN + 2)
            },
        }
        ctx = pr.RenderContext()
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr.render_markdown(plan, ctx)
        out = buf.getvalue()
        self.assertTrue(ctx.output_list_capped)
        self.assertIn("Outputs capped at **50** of **52** changes", out)
        self.assertIn("Output list cap", out)

    def test_markdown_has_summary_tables(self):
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"x": 1},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="aws_s3_bucket.example",
        )
        out = render_markdown_str(plan)
        self.assertIn("**TfBrief**", out)
        self.assertIn('align="center"', out)
        self.assertIn("Terraform", out)
        self.assertIn("🟢 **CREATE**", out)
        self.assertIn("### Resource actions", out)
        self.assertIn("aws_s3_bucket.example", out)
        self.assertNotIn("\u256d", out)

    def test_markdown_escapes_html_in_attribute_cells(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"note": "<b>old</b> & \"x\""},
                "after": {"note": "<script>alert(1)</script>"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_markdown_str(plan)
        self.assertIn("&lt;b&gt;old&lt;/b&gt;", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)
        self.assertNotIn("<script>alert(1)</script>", out)

    def test_markdown_redacts_secrets(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"api_token": "old-secret"},
                "after": {"api_token": "new-secret"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_markdown_str(plan)
        self.assertNotIn("old-secret", out)
        self.assertNotIn("new-secret", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_markdown_redacts_nested_db_master_password(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"connection": {"db_master_password": "leak-old"}},
                "after": {"connection": {"db_master_password": "leak-new"}},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_markdown_str(plan)
        self.assertNotIn("leak-old", out)
        self.assertNotIn("leak-new", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_extra_redact_patterns_env(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"labels": {"cost_center_id": "visible"}},
                "after": {"labels": {"cost_center_id": "abc-123"}},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        prior = os.environ.get("TFBRIEF_REDACT_PATTERNS")
        try:
            os.environ["TFBRIEF_REDACT_PATTERNS"] = "cost_center_id"
            pr._extra_redact_patterns.cache_clear()
            out = render_markdown_str(plan)
        finally:
            pr._extra_redact_patterns.cache_clear()
            if prior is None:
                os.environ.pop("TFBRIEF_REDACT_PATTERNS", None)
            else:
                os.environ["TFBRIEF_REDACT_PATTERNS"] = prior
        self.assertNotIn("abc-123", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_markdown_redacts_client_secret_by_attribute_name(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"settings": {"client_secret": "leak-a"}},
                "after": {"settings": {"client_secret": "leak-b"}},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_markdown_str(plan)
        self.assertNotIn("leak-a", out)
        self.assertNotIn("leak-b", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_main_format_markdown_flag(self):
        stdin, sys.stdin = sys.stdin, io.StringIO(
            json.dumps(
                plan_with(
                    {
                        "actions": ["create"],
                        "before": None,
                        "after": {"x": 1},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    }
                )
            )
        )
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pr.main(["--format", "markdown"])
            self.assertEqual(rc, 0)
            self.assertIn("**TfBrief**", buf.getvalue())
        finally:
            sys.stdin = stdin

    def test_has_changes_and_markdown_is_rejected(self):
        self.assertIsNone(pr.parse_args(["--has-changes", "--format", "markdown"]))

    def test_markdown_output_only_plan(self):
        plan = {
            "resource_changes": [],
            "output_changes": {"endpoint": {"actions": ["update"]}},
        }
        out = render_markdown_str(plan)
        self.assertIn("**Output changes:** 1", out)
        self.assertIn("Output values changed", out)
        self.assertNotIn("already up to date", out)
        self.assertNotIn("### Resource actions", out)

    def test_terminal_output_only_plan(self):
        plan = {
            "resource_changes": [],
            "output_changes": {"endpoint": {"actions": ["update"]}},
        }
        out = render_str(plan)
        self.assertIn("Output values changed", out)
        self.assertIn("OUTPUT CHANGES", out)
        self.assertNotIn("already up to date", out)


class TestMain(unittest.TestCase):
    def test_invalid_json_returns_1(self):
        stdin, sys.stdin = sys.stdin, io.StringIO("not json")
        try:
            self.assertEqual(pr.main([]), 1)
        finally:
            sys.stdin = stdin

    def test_valid_json_returns_0(self):
        stdin, sys.stdin = sys.stdin, io.StringIO(
            json.dumps(
                plan_with(
                    {
                        "actions": ["create"],
                        "before": None,
                        "after": {"x": 1},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    }
                )
            )
        )
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pr.main([])
            self.assertEqual(rc, 0)
        finally:
            sys.stdin = stdin


if __name__ == "__main__":
    unittest.main()


class TestSecretRedactionGaps(unittest.TestCase):
    def test_secret_resource_value_redacted_without_mask(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"content_type": "text/plain", "value": "LEAK_OLD_SECRET"},
                "after": {"content_type": "application/json", "value": "LEAK_NEW_SECRET"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="azurerm_key_vault_secret.db_connection",
        )
        plan["resource_changes"][0]["type"] = "azurerm_key_vault_secret"
        out = render_str(plan)
        self.assertNotIn("LEAK_OLD_SECRET", out)
        self.assertNotIn("LEAK_NEW_SECRET", out)
        self.assertIn(pr.HIDDEN_VALUE, out)
        self.assertIn("text/plain", out)
        self.assertIn("application/json", out)

    def test_common_secret_field_names(self):
        fields = {
            "kubeconfig": "LEAK_KUBE",
            "shared_key": "LEAK_SHARED",
            "primary_key": "LEAK_PRIMARY",
            "user_data": "LEAK_USERDATA",
            "custom_data": "LEAK_CUSTOM",
        }
        for name, value in fields.items():
            with self.subTest(name=name):
                plan = plan_with(
                    {
                        "actions": ["update"],
                        "before": {name: "old"},
                        "after": {name: value},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    }
                )
                out = render_str(plan)
                self.assertNotIn(value, out)
                self.assertIn(pr.HIDDEN_VALUE, out)

    def test_value_content_patterns_redact_both_sides(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"connection": "Server=tcp:old;Password=LEAK_OLD;"},
                "after": {"connection": "Server=tcp:new;Password=LEAK_NEW;"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("LEAK_OLD", out)
        self.assertNotIn("LEAK_NEW", out)
        self.assertNotIn("Password=", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_pem_and_akia_value_redaction(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"blob": "-----BEGIN RSA PRIVATE KEY-----\nLEAK_PEM"},
                "after": {"blob": "AKIAIOSFODNN7EXAMPLE"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("LEAK_PEM", out)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_false_positive_paths_are_not_redacted(self):
        cases = {
            "enable_encryption": "AES256",
            "authorized_networks": "10.0.0.0/8",
            "authentication_type": "IAM",
            "certificate_arn": "arn:aws:acm:x",
            "client_id": "00000000-1111",
            "jwt_algorithm": "RS256",
            "nonce_enabled": False,
            "salt_length": 16,
            "service_account_email": "foo@proj.iam.gserviceaccount.com",
            "oauth_scopes": "cloud-platform",
        }
        after = dict(cases)
        before = {key: "old" for key in cases}
        plan = plan_with(
            {
                "actions": ["update"],
                "before": before,
                "after": after,
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn(pr.HIDDEN_VALUE, out)
        self.assertIn("AES256", out)
        self.assertIn("10.0.0.0/8", out)
        self.assertIn("IAM", out)
        self.assertIn("arn:aws:acm:x", out)
        self.assertIn("00000000-1111", out)
        self.assertIn("RS256", out)
        md = render_markdown_str(plan)
        self.assertIn("foo@proj.iam.gserviceaccount.com", md)
        self.assertIn("foo@proj.iam.gserviceac", out)
        self.assertIn("cloud-platform", out)

    def test_invalid_redact_patterns_warn_and_are_ignored(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"note": "visible"},
                "after": {"note": "still-visible"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        prior = os.environ.get("TFBRIEF_REDACT_PATTERNS")
        stderr = io.StringIO()
        try:
            os.environ["TFBRIEF_REDACT_PATTERNS"] = "("
            pr._extra_redact_patterns.cache_clear()
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                saved, sys.stderr = sys.stderr, stderr
                try:
                    pr.render(plan)
                finally:
                    sys.stderr = saved
        finally:
            pr._extra_redact_patterns.cache_clear()
            if prior is None:
                os.environ.pop("TFBRIEF_REDACT_PATTERNS", None)
            else:
                os.environ["TFBRIEF_REDACT_PATTERNS"] = prior
        self.assertIn("still-visible", stdout.getvalue())
        self.assertIn("ignoring invalid TFBRIEF_REDACT_PATTERNS", stderr.getvalue())


class TestSecretRedactionBypasses(unittest.TestCase):
    """Regression tests for the redaction bypasses found by the security scan.

    All secret values here are synthetic (short, LEAK_-marked) so they do
    not match real secret-scanner rules in CI.
    """

    def test_connection_string_under_generic_name_is_redacted(self):
        for fmt in ("text", "markdown"):
            with self.subTest(fmt=fmt):
                plan = plan_with(
                    {
                        "actions": ["update"],
                        "before": {
                            "config": "postgres://dbuser:LEAK_OLD@db.internal:5432/app"
                        },
                        "after": {
                            "config": "postgres://dbuser:LEAK_NEW@db.internal:5432/app"
                        },
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    }
                )
                out = (
                    render_str(plan)
                    if fmt == "text"
                    else render_markdown_str(plan)
                )
                self.assertNotIn("LEAK_OLD", out)
                self.assertNotIn("LEAK_NEW", out)
                self.assertIn(pr.HIDDEN_VALUE, out)

    def test_jwt_and_github_token_under_generic_names_are_redacted(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {
                    "jwt": "eyJh.eyJh.LEAK_OLD",
                    "note": "ghp_LEAKTOKENLEAKTOKEN12",
                },
                "after": {
                    "jwt": "eyJh.eyJh.LEAK_NEW",
                    "note": "ghp_LEAKTOKENLEAKTOKEN34",
                },
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        for out in (render_str(plan), render_markdown_str(plan)):
            self.assertNotIn("LEAK_OLD", out)
            self.assertNotIn("LEAK_NEW", out)
            self.assertNotIn("LEAKTOKENLEAKTOKEN", out)
            self.assertIn(pr.HIDDEN_VALUE, out)

    def test_bare_pass_segment_is_redacted(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"db": {"pass": "LEAK_OLD"}},
                "after": {"db": {"pass": "LEAK_NEW"}},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn("LEAK_OLD", out)
        self.assertNotIn("LEAK_NEW", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_check_failure_message_is_redacted(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"x": "1"},
                "after": {"x": "2"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        plan["check_results"] = [
            {
                "status": "fail",
                "address": "check.demo",
                "failure_message": (
                    "expected postgres://dbuser:LEAK_PASS@db.internal:5432/app"
                ),
            }
        ]
        out = render_str(plan)
        self.assertNotIn("LEAK_PASS", out)
        self.assertIn(pr.HIDDEN_VALUE, out)

    def test_exact_name_segments_do_not_over_redact(self):
        # pass_count / pass_rate / auth_type / auth_method / creds_file
        # are harmless values and must stay visible; only a segment that
        # is exactly pass, creds or auth is treated as secret.
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {
                    "pass_count": 1,
                    "pass_rate": 0.5,
                    "auth_type": "oauth2",
                    "auth_method": "bearer",
                    "creds_file": "/etc/app/creds.json",
                },
                "after": {
                    "pass_count": 2,
                    "pass_rate": 0.9,
                    "auth_type": "saml",
                    "auth_method": "basic",
                    "creds_file": "/etc/app/creds2.json",
                },
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertNotIn(pr.HIDDEN_VALUE, out)
        self.assertIn("oauth2", out)
        self.assertIn("saml", out)
        self.assertIn("/etc/app/creds.json", out)

    def test_plain_url_without_credentials_is_not_redacted(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"endpoint": "https://example.com/api"},
                "after": {"endpoint": "https://example.com/api/v2"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertIn("https://example.com/api", out)
        self.assertNotIn(pr.HIDDEN_VALUE, out)

    def test_oversized_plan_is_rejected_cleanly(self):
        prior = pr.MAX_PLAN_BYTES
        pr.MAX_PLAN_BYTES = 10
        try:
            with self.assertRaises(ValueError):
                pr._read_limited_text(io.StringIO("x" * 11))
        finally:
            pr.MAX_PLAN_BYTES = prior

    def test_deeply_nested_plan_returns_1_without_traceback(self):
        payload = "[" * 2000 + "]" * 2000
        stdin, sys.stdin = sys.stdin, io.StringIO(payload)
        err = io.StringIO()
        saved_err, sys.stderr = sys.stderr, err
        try:
            with redirect_stdout(io.StringIO()):
                rc = pr.main([])
        finally:
            sys.stderr = saved_err
            sys.stdin = stdin
        self.assertEqual(rc, 1)
        self.assertIn("Invalid plan JSON", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class TestFlattenAndUnknownPaths(unittest.TestCase):
    def test_list_elements_are_flattened(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"spec": {"containers": [{"image": "ghcr.io/demo/api:1.2.0"}]}},
                "after": {"spec": {"containers": [{"image": "ghcr.io/demo/api:1.3.0"}]}},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        out = render_str(plan)
        self.assertIn("spec.containers.0.ima", out)
        self.assertIn("ghcr.io/demo/api:1.2.0", out)
        self.assertIn("ghcr.io/demo/api:1.3.0", out)
        md = render_markdown_str(plan)
        self.assertIn("spec.containers.0.image", md)

    def test_diff_aware_truncation_keeps_the_change(self):
        prefix = "same-prefix-" * 8
        old = prefix + "OLD-UNIQUE-TAIL"
        new = prefix + "NEW-UNIQUE-TAIL"
        shown_old = pr.shorten(old, 25, new)
        shown_new = pr.shorten(new, 25, old)
        self.assertLessEqual(len(shown_old), 25)
        self.assertLessEqual(len(shown_new), 25)
        self.assertIn("OLD-UNIQUE", shown_old)
        self.assertIn("NEW-UNIQUE", shown_new)
        self.assertTrue(shown_old.startswith("…") or shown_old.startswith("..."))

    def test_after_unknown_only_paths_are_shown(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"name": "a"},
                "after": {"name": "a"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": {"id": True, "arn": True},
            }
        )
        out = render_str(plan)
        self.assertIn("(known after apply)", out)
        self.assertIn("id", out)
        self.assertIn("arn", out)
        self.assertNotIn("No known field-level differences", out)

    def test_whole_after_unknown_true_with_empty_after(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"x": 1},
                "after": {},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": True,
            }
        )
        out = render_str(plan)
        self.assertIn("(known after apply)", out)


class TestMalformedPlan(unittest.TestCase):
    def run_main(self, payload):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        stdin, sys.stdin = sys.stdin, io.StringIO(raw)
        try:
            buf = io.StringIO()
            err = io.StringIO()
            saved_err, sys.stderr = sys.stderr, err
            try:
                with redirect_stdout(buf):
                    rc = pr.main([])
            finally:
                sys.stderr = saved_err
            return rc, buf.getvalue(), err.getvalue()
        finally:
            sys.stdin = stdin

    def test_non_object_json_returns_1(self):
        for payload in ([], "nope", 3):
            with self.subTest(payload=payload):
                rc, _out, err = self.run_main(payload)
                self.assertEqual(rc, 1)
                self.assertIn("Invalid plan JSON", err)

    def test_missing_change_is_skipped(self):
        rc, out, err = self.run_main({"resource_changes": [{"address": "a.b"}]})
        self.assertEqual(rc, 0, err)
        self.assertIn(pr.NO_CHANGE_MESSAGE, out)

    def test_resource_changes_null_returns_0(self):
        rc, out, err = self.run_main({"resource_changes": None})
        self.assertEqual(rc, 0, err)
        self.assertIn(pr.NO_CHANGE_MESSAGE, out)

    def test_output_changes_list_returns_0(self):
        rc, out, err = self.run_main({"resource_changes": [], "output_changes": []})
        self.assertEqual(rc, 0, err)
        self.assertIn(pr.NO_CHANGE_MESSAGE, out)

    def test_empty_stdin_returns_1(self):
        rc, _out, err = self.run_main("")
        self.assertEqual(rc, 1)
        self.assertIn("Invalid plan JSON", err)

    def test_invalid_utf8_file_returns_clean_error(self):
        import tempfile

        with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as handle:
            handle.write(b"{\xff}")
            path = handle.name
        err = io.StringIO()
        saved_err, sys.stderr = sys.stderr, err
        try:
            with redirect_stdout(io.StringIO()):
                rc = pr.main([path])
        finally:
            sys.stderr = saved_err
            os.unlink(path)
        self.assertEqual(rc, 1)
        self.assertIn("Invalid plan encoding", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class TestMarkdownAddressEscaping(unittest.TestCase):
    def test_html_in_address_and_path_is_escaped(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"<img>": "1"},
                "after": {"<img>": "2"},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="aws_thing.x[<img src=x onerror=alert(1)>]",
        )
        out = render_markdown_str(plan)
        self.assertNotIn("<img src=x onerror=alert(1)>", out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", out)
        self.assertIn("&lt;img&gt;", out)


class TestCreateDeleteOutputRendering(unittest.TestCase):
    def test_create_and_delete_skip_attribute_tables(self):
        plan = {
            "resource_changes": [
                {
                    "address": "aws_thing.new",
                    "mode": "managed",
                    "type": "aws_thing",
                    "name": "new",
                    "change": {
                        "actions": ["create"],
                        "before": None,
                        "after": {"name": "created-resource"},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "aws_thing.old",
                    "mode": "managed",
                    "type": "aws_thing",
                    "name": "old",
                    "change": {
                        "actions": ["delete"],
                        "before": {"name": "removed-resource"},
                        "after": None,
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
            ]
        }
        out = render_str(plan)
        self.assertIn("aws_thing.new", out)
        self.assertIn("aws_thing.old", out)
        self.assertNotIn("created-resource", out)
        self.assertNotIn("removed-resource", out)
        self.assertNotIn("ATTRIBUTE DIFFS", out)
        md = render_markdown_str(plan)
        self.assertIn("aws_thing.new", md)
        self.assertIn("aws_thing.old", md)
        self.assertNotIn("created-resource", md)
        self.assertNotIn("removed-resource", md)
        self.assertNotIn("### Attribute changes", md)

    def test_output_values_are_shown_and_redacted(self):
        plan = {
            "resource_changes": [],
            "output_changes": {
                "application_gateway_public_ip": {
                    "actions": ["update"],
                    "before": "20.10.1.5",
                    "after": "20.10.1.8",
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                },
                "db_password": {
                    "actions": ["update"],
                    "before": "old-pass",
                    "after": "new-pass",
                    "before_sensitive": True,
                    "after_sensitive": True,
                    "after_unknown": False,
                },
            },
        }
        out = render_str(plan)
        self.assertIn("20.10.1.5", out)
        self.assertIn("20.10.1.8", out)
        self.assertIn("application_gateway_public_ip", out)
        self.assertIn("db_password", out)
        self.assertNotIn("old-pass", out)
        self.assertNotIn("new-pass", out)
        self.assertIn(pr.HIDDEN_VALUE, out)
        md = render_markdown_str(plan)
        self.assertIn("### Output changes", md)
        self.assertIn("20.10.1.8", md)
        self.assertNotIn("new-pass", md)

    def test_forget_shows_before_values(self):
        plan = plan_with(
            {
                "actions": ["forget"],
                "before": {"name": "nic-legacy-imported"},
                "after": None,
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="azurerm_network_interface.orphan",
        )
        plan["resource_changes"][0]["type"] = "azurerm_network_interface"
        out = render_str(plan)
        self.assertIn("nic-legacy-imported", out)


class TestAttributeDiffCaps(unittest.TestCase):
    def test_attribute_diffs_honor_resource_cap(self):
        changes = [
            {
                "address": f"t.r[{i}]",
                "mode": "managed",
                "type": "t",
                "name": "r",
                "change": {
                    "actions": ["update"],
                    "before": {"n": i},
                    "after": {"n": i + 1},
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                },
            }
            for i in range(60)
        ]
        out = render_str({"resource_changes": changes})
        diffs = out.split("ATTRIBUTE DIFFS", 1)[1]
        headings = sum(1 for line in diffs.splitlines() if "UPDATE" in line and "t.r[" in line)
        self.assertEqual(headings, pr.MAX_RESOURCES_SHOWN)
        self.assertIn("Attribute diffs cap", out)
        md = render_markdown_str({"resource_changes": changes})
        self.assertIn("Attribute diffs cap", md)
        md_headings = sum(1 for line in md.splitlines() if line.startswith("#### "))
        self.assertEqual(md_headings, pr.MAX_RESOURCES_SHOWN)


class TestCliUx(unittest.TestCase):
    def test_help_exits_0_and_prints_usage(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = pr.main(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("Usage: tfbrief", buf.getvalue())
        self.assertIn("--version", buf.getvalue())
        self.assertIn("--include-actions", buf.getvalue())
        self.assertIn("--match", buf.getvalue())

    def test_version_exits_0(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = pr.main(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn("tfbrief", buf.getvalue())
        from tfbrief import __version__
        self.assertIn(__version__, buf.getvalue())

    def test_file_argument_reads_plan(self):
        import tempfile

        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"x": 1},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            },
            address="aws_s3_bucket.example",
        )
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
            json.dump(plan, handle)
            path = handle.name
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pr.main([path])
            self.assertEqual(rc, 0)
            self.assertIn("aws_s3_bucket.example", buf.getvalue())
        finally:
            os.unlink(path)

    def test_missing_file_returns_1(self):
        err = io.StringIO()
        saved, sys.stderr = sys.stderr, err
        try:
            rc = pr.main(["/tmp/tfbrief-does-not-exist.json"])
        finally:
            sys.stderr = saved
        self.assertEqual(rc, 1)
        self.assertIn("Cannot read plan file", err.getvalue())

    def test_no_color_flag_and_env(self):
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"x": 1},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        payload = json.dumps(plan)
        stdin, sys.stdin = sys.stdin, io.StringIO(payload)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pr.main(["--no-color"])
            self.assertEqual(rc, 0)
            self.assertNotIn("\033[", buf.getvalue())
        finally:
            sys.stdin = stdin

        prior = os.environ.get("NO_COLOR")
        try:
            os.environ["NO_COLOR"] = "1"
            out = render_str(plan)
        finally:
            if prior is None:
                os.environ.pop("NO_COLOR", None)
            else:
                os.environ["NO_COLOR"] = prior
        self.assertNotIn("\033[", out)


class TestModuleGrouping(unittest.TestCase):
    def test_module_path_root_and_nested(self):
        self.assertEqual(pr.module_path("aws_s3_bucket.example"), "(root)")
        self.assertEqual(
            pr.module_path("module.vpc.module.app.aws_lb.main"),
            "module.vpc.module.app",
        )

    def test_resource_table_shows_module_header(self):
        plan = {
            "resource_changes": [
                {
                    "address": "module.net.aws_vpc.this",
                    "mode": "managed",
                    "type": "aws_vpc",
                    "name": "this",
                    "change": {
                        "actions": ["create"],
                        "before": None,
                        "after": {"cidr": "10.0.0.0/16"},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                }
            ]
        }
        out = render_str(plan)
        self.assertIn("module.net.aws_vpc.this", out)


class TestNoChangesOutput(unittest.TestCase):
    def test_no_change_text_has_a_green_frame_without_tables(self):
        out = re.sub(r"\x1b\[[0-9;]*m", "", render_str({"resource_changes": []}))
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("╔"))
        self.assertTrue(lines[1].startswith("║"))
        self.assertIn(pr.NO_CHANGE_MESSAGE, lines[1])
        self.assertTrue(lines[1].endswith("║"))
        self.assertTrue(lines[2].startswith("╚"))
        self.assertNotIn("|", out)

    def test_no_change_text_frame_uses_green_ansi(self):
        previous_color_state = pr._color_disabled
        previous_no_color = os.environ.pop("NO_COLOR", None)
        pr._color_disabled = False
        try:
            out = render_str({"resource_changes": []})
        finally:
            pr._color_disabled = previous_color_state
            if previous_no_color is not None:
                os.environ["NO_COLOR"] = previous_no_color
        self.assertIn("\x1b[1;32m╔", out)
        self.assertIn("\x1b[1;32m║", out)
        self.assertIn("\x1b[1;32m╚", out)

    def test_no_change_markdown_is_one_line_without_tables(self):
        out = render_markdown_str({"resource_changes": [], "output_changes": {}})
        self.assertEqual(out.splitlines(), [pr.NO_CHANGE_MESSAGE])
        self.assertNotIn("|", out)


class TestDestructiveOrdering(unittest.TestCase):
    def test_delete_listed_before_create(self):
        plan = {
            "resource_changes": [
                {
                    "address": "aws_s3_bucket.new",
                    "mode": "managed",
                    "type": "aws_s3_bucket",
                    "name": "new",
                    "change": {
                        "actions": ["create"],
                        "before": None,
                        "after": {"bucket": "x"},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "aws_s3_bucket.old",
                    "mode": "managed",
                    "type": "aws_s3_bucket",
                    "name": "old",
                    "change": {
                        "actions": ["delete"],
                        "before": {"bucket": "y"},
                        "after": None,
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
            ]
        }
        previous_color_state = pr._color_disabled
        previous_no_color = os.environ.pop("NO_COLOR", None)
        pr._color_disabled = False
        try:
            out = render_str(plan)
        finally:
            pr._color_disabled = previous_color_state
            if previous_no_color is not None:
                os.environ["NO_COLOR"] = previous_no_color
        self.assertIn("\u26a0", out)
        self.assertIn("\u2014 REVIEW BEFORE APPLY", out)
        self.assertNotIn("â", out)
        clean = re.sub(r"\x1b\[[0-9;]*m", "", out)
        warning = clean.splitlines()
        frame_start = next(i for i, line in enumerate(warning) if line.startswith("\u2554"))
        self.assertEqual(warning[frame_start + 1][0], "\u2551")
        self.assertIn("\U0001f525", warning[frame_start + 1])
        self.assertTrue(warning[frame_start + 2].startswith("\u255a"))
        self.assertIn("\x1b[1;31m\u2554", out)
        delete_pos = out.index("aws_s3_bucket.old")
        create_pos = out.index("aws_s3_bucket.new")
        self.assertLess(delete_pos, create_pos)
        md = render_markdown_str(plan)
        self.assertIn("\u26a0 **1 destructive change(s)**", md)
        self.assertIn("\u2014 review before apply", md)
        self.assertNotIn("â", md)


class TestPlanMetadataAndChecks(unittest.TestCase):
    def test_terraform_version_and_checks_in_text(self):
        plan = plan_with(
            {
                "actions": ["update"],
                "before": {"n": 1},
                "after": {"n": 2},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        plan["check_results"] = [
            {"status": "pass", "address": "check.health"},
            {"status": "fail", "address": "check.quota", "failure_message": "over limit"},
        ]
        out = render_str(plan)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
        self.assertIn(pr.plan_report_header(plan), plain)
        self.assertIn("CHECK RESULTS", plain)
        self.assertIn("check.quota", out)

    def test_checks_render_in_markdown(self):
        plan = plan_with(
            {
                "actions": ["create"],
                "before": None,
                "after": {"x": 1},
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        )
        plan["check_results"] = [{"status": "pass", "address": "check.ok"}]
        md = render_markdown_str(plan)
        self.assertIn("Check results", md)
        self.assertIn("check.ok", md)


class TestDisplayFilters(unittest.TestCase):
    def test_include_actions_filters_table_only(self):
        plan = {
            "resource_changes": [
                {
                    "address": "aws_a.one",
                    "mode": "managed",
                    "type": "aws_a",
                    "name": "one",
                    "change": {
                        "actions": ["create"],
                        "before": None,
                        "after": {"x": 1},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "aws_b.two",
                    "mode": "managed",
                    "type": "aws_b",
                    "name": "two",
                    "change": {
                        "actions": ["delete"],
                        "before": {"x": 1},
                        "after": None,
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
            ]
        }
        ctx = pr.RenderContext(include_actions=frozenset({"delete"}))
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr.render(plan, ctx)
        out = buf.getvalue()
        self.assertIn("aws_b.two", out)
        self.assertNotIn("aws_a.one", out)
        self.assertTrue(pr.plan_has_changes(plan))

    def test_match_filter_via_cli(self):
        plan = {
            "resource_changes": [
                {
                    "address": "aws_s3_bucket.keep",
                    "mode": "managed",
                    "type": "aws_s3_bucket",
                    "name": "keep",
                    "change": {
                        "actions": ["update"],
                        "before": {"x": 1},
                        "after": {"x": 2},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
                {
                    "address": "aws_instance.drop",
                    "mode": "managed",
                    "type": "aws_instance",
                    "name": "drop",
                    "change": {
                        "actions": ["update"],
                        "before": {"y": 1},
                        "after": {"y": 2},
                        "before_sensitive": False,
                        "after_sensitive": False,
                        "after_unknown": False,
                    },
                },
            ]
        }
        payload = json.dumps(plan)
        stdin, sys.stdin = sys.stdin, io.StringIO(payload)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = pr.main(["--match", r"s3_bucket"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("aws_s3_bucket.keep", out)
            self.assertNotIn("aws_instance.drop", out)
        finally:
            sys.stdin = stdin


class TestRenderFooters(unittest.TestCase):
    def test_footer_mentions_caps_when_truncated(self):
        changes = [
            {
                "address": f"t.r[{i}]",
                "mode": "managed",
                "type": "t",
                "name": "r",
                "change": {
                    "actions": ["update"],
                    "before": {"n": i},
                    "after": {"n": i + 1},
                    "before_sensitive": False,
                    "after_sensitive": False,
                    "after_unknown": False,
                },
            }
            for i in range(55)
        ]
        buf = io.StringIO()
        with redirect_stdout(buf):
            pr.render({"resource_changes": changes}, pr.RenderContext())
        out = buf.getvalue()
        self.assertIn("SUMMARY FOOTER", out)
        self.assertIn("cap", out.lower())
