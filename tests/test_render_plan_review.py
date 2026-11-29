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
        summary_border = out.splitlines()[0]
        action_border = out.split("RESOURCE ACTIONS\n", 1)[1].splitlines()[0]

        self.assertEqual(len(summary_border), len(action_border))
        self.assertLess(len(summary_border), pr.PANEL_WIDTH)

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
        table = out.split("RESOURCE ACTIONS\n", 1)[1].split("ATTRIBUTE DIFFS", 1)[0]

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
        out = render_str({"resource_changes": changes})
        self.assertIn("150", out)
        self.assertIn("cap", out)
        self.assertIn(str(pr.MAX_RESOURCES_SHOWN), out)
        listed = sum(1 for line in out.splitlines() if "aws_s3_bucket.b[" in line)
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
        self.assertIn("120", out.split("RESOURCE ACTIONS")[0])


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
        out = proc.stdout.decode("utf-8")
        self.assertIn("\u256d", out)

    def test_utf8_output_is_identical_across_console_encodings(self):
        self.assertEqual(self.run_cli("cp1252").stdout, self.run_cli("utf-8").stdout)


class TestMarkdownOutput(unittest.TestCase):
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
        self.assertIn("## TfBrief plan summary", out)
        self.assertIn("🟢 **CREATE**", out)
        self.assertIn("🟢🟢", out)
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
            self.assertIn("## TfBrief plan summary", buf.getvalue())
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
