#!/usr/bin/env python3
"""Review terraform show -json plans or report whether their actions need apply."""

from __future__ import annotations

import html
import json
import os
import re
import sys
from functools import lru_cache
from typing import Any, Iterable

STYLES = {
    "replace": ("\U0001f7e3", "35", "REPLACE"),
    "delete": ("\U0001f534", "31", "DELETE"),
    "update": ("\U0001f7e1", "33", "UPDATE"),
    "create": ("\U0001f7e2", "32", "CREATE"),
    "forget": ("\U0001f535", "36", "STOP MANAGING"),
    "other": ("\u26aa", "37", "OTHER"),
}

HIDDEN_VALUE = "[REDACTED]"
SECRET_NAME = re.compile(
    r"secret|password|passwd|pwd|token|private.?key|credential|credentials|"
    r"api.?key|access.?key|auth(?:_?key)?|bearer|client.?secret|"
    r"connection.?string|encryption.?key|signing.?key|session.?key|ssh.?key|"
    r"passphrase|private.?data|service.?account|oauth|master.?key|db.?pass|"
    r"encryption|signing|hmac|salt|nonce|jwt|certificate|cert.?pem",
    re.IGNORECASE,
)
SEGMENT_SECRET = re.compile(
    r"(^|_)"
    r"(master_?pass(word)?|db_?pass(word)?|admin_?pass(word)?|root_?pass(word)?|"
    r"api_?token|auth_?token|refresh_?token|access_?token|id_?token|"
    r"secret_?key|signing_?secret|private_?key|client_?id)"
    r"(_|$)",
    re.IGNORECASE,
)
_MISSING = object()

# Keep CI log output readable without horizontal scrolling in Azure DevOps and
# GitHub Actions. Resource and diff tables use this same compact width budget.
PANEL_WIDTH = 96
BAR_WIDTH = 30
MAX_RESOURCES_SHOWN = 50
MAX_FIELDS_SHOWN = 40


def plain(value: Any) -> str:
    text = str(value)
    return "".join(char if char.isprintable() else "?" for char in text)


def flatten(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict) and value:
        for key, nested in value.items():
            child = f"{path}.{key}" if path else str(key)
            yield from flatten(nested, child)
    else:
        yield path or "(value)", value


def marked(mask: Any, path: str) -> bool:
    node = mask
    if node is True:
        return True
    for part in path.split("."):
        if node is True:
            return True
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit():
            index = int(part)
            node = node[index] if index < len(node) else None
        else:
            return False

    def contains_true(value: Any) -> bool:
        if value is True:
            return True
        if isinstance(value, dict):
            return any(contains_true(child) for child in value.values())
        if isinstance(value, list):
            return any(contains_true(child) for child in value)
        return False

    return contains_true(node)


def union_masks(left: Any, right: Any) -> Any:
    """Combine before/after masks so a newly sensitive value hides both sides."""
    if left is True or right is True:
        return True
    if isinstance(left, dict) or isinstance(right, dict):
        left_map = left if isinstance(left, dict) else {}
        right_map = right if isinstance(right, dict) else {}
        return {
            key: union_masks(left_map.get(key), right_map.get(key))
            for key in left_map.keys() | right_map.keys()
        }
    if isinstance(left, list) or isinstance(right, list):
        left_list = left if isinstance(left, list) else []
        right_list = right if isinstance(right, list) else []
        return [
            union_masks(
                left_list[index] if index < len(left_list) else None,
                right_list[index] if index < len(right_list) else None,
            )
            for index in range(max(len(left_list), len(right_list)))
        ]
    return False


@lru_cache(maxsize=1)
def _extra_redact_patterns() -> tuple[re.Pattern[str], ...]:
    patterns: list[re.Pattern[str]] = []
    raw = os.environ.get("TFBRIEF_REDACT_PATTERNS", "")
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            patterns.append(re.compile(part, re.IGNORECASE))
        except re.error:
            continue
    return tuple(patterns)


def path_looks_secret(path: str) -> bool:
    if SECRET_NAME.search(path):
        return True
    for pattern in _extra_redact_patterns():
        if pattern.search(path):
            return True
    for segment in path.split("."):
        if SECRET_NAME.search(segment) or SEGMENT_SECRET.search(segment):
            return True
        for pattern in _extra_redact_patterns():
            if pattern.search(segment):
                return True
    return False


def display_value(
    value: Any,
    path: str,
    sensitive_mask: Any,
    unknown_mask: Any | None = None,
) -> str:
    if marked(sensitive_mask, path) or path_looks_secret(path):
        return HIDDEN_VALUE
    if unknown_mask is not None and marked(unknown_mask, path):
        return "(known after apply)"
    if value is _MISSING:
        return "(not set)"
    return plain(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def shorten(value: str, width: int) -> str:
    value = value.replace("|", "¦")
    return value if len(value) <= width else value[: width - 1] + "…"


def compact(value: str, width: int) -> str:
    value = value.replace("|", "¦")
    if len(value) <= width:
        return value
    marker = "..."
    remaining = width - len(marker)
    left = (remaining + 1) // 2
    right = remaining - left
    return value[:left] + marker + (value[-right:] if right else "")


def changed_fields(change: dict[str, Any]) -> Iterable[tuple[str, str, str]]:
    before = dict(flatten(change.get("before"))) if change.get("before") is not None else {}
    after = dict(flatten(change.get("after"))) if change.get("after") is not None else {}
    sensitive_mask = union_masks(
        change.get("before_sensitive", False), change.get("after_sensitive", False)
    )
    after_unknown = change.get("after_unknown") or {}
    for path in sorted(set(before) | set(after)):
        old = before.get(path, _MISSING)
        new = after.get(path, _MISSING)
        if old != new or marked(after_unknown, path):
            yield (
                path,
                display_value(old, path, sensitive_mask),
                display_value(new, path, sensitive_mask, after_unknown),
            )


def color(value: str, shade: str) -> str:
    return f"\033[1;{shade}m{value}\033[0m"


def panel_border(left: str, right: str, width: int) -> str:
    horizontal = "\u2500"
    return color(left + horizontal * width + right, "36")


def panel_line(value: str, visible_width: int, width: int) -> None:
    vertical = "\u2502"
    edge = color(vertical, "36")
    padding = " " * (width - visible_width - 2)
    print(f"{edge} {value}{padding} {edge}")


def panel_line_centered(plain: str, width: int, shade: str = "36") -> None:
    text_width = len(plain)
    left = (width - text_width) // 2
    value = (" " * left) + color(plain, shade)
    panel_line(value, left + text_width, width)


def classify_action(actions: list[str]) -> str:
    if "create" in actions and "delete" in actions:
        return "replace"
    if len(actions) == 1 and actions[0] in STYLES:
        return actions[0]
    return "other"


def group_resources(plan: dict[str, Any]) -> dict[str, list[tuple[str, str, dict[str, Any]]]]:
    groups: dict[str, list[tuple[str, str, dict[str, Any]]]] = {action: [] for action in STYLES}
    for resource in plan.get("resource_changes", []):
        actions = resource["change"]["actions"]
        if actions in ([], ["no-op"], ["read"]):
            continue
        action = classify_action(actions)
        address = plain(resource["address"])
        if action == "other":
            address += " (" + ", ".join(map(plain, actions)) + ")"
        groups[action].append((address, plain(resource.get("type", "unknown")), resource["change"]))
    return groups


def plan_has_changes(plan: dict[str, Any]) -> bool:
    """Return true for resource or output actions that require a Terraform apply."""
    for resource in plan.get("resource_changes", []):
        actions = resource.get("change", {}).get("actions", [])
        if any(action not in {"no-op", "read"} for action in actions):
            return True
    for change in plan.get("output_changes", {}).values():
        actions = change.get("actions", [])
        if any(action != "no-op" for action in actions):
            return True
    return False


def summary_panel_width(plan: dict[str, Any], groups: dict[str, list]) -> int:
    total = sum(map(len, groups.values()))
    output_changes = sum(
        change.get("actions") not in (None, [], ["no-op"])
        for change in plan.get("output_changes", {}).values()
    )
    row_widths = []
    for action, (_icon, _shade, _label) in STYLES.items():
        if action == "other" and not groups[action]:
            continue
        percentage = (len(groups[action]) / total * 100) if total else 0
        count_width = max(4, len(str(len(groups[action]))))
        row_widths.append(
            2 + 2 + 16 + 1 + count_width + 1 + len(f"{percentage:>5.1f}%")
        )
    if output_changes:
        row_widths.append(2 + 2 + 16 + 1 + max(4, len(str(output_changes))))
    content_width = max([BAR_WIDTH, len("TFBRIEF"), *row_widths])
    return min(PANEL_WIDTH, content_width + 2)


def resource_table_width(groups: dict[str, list]) -> int:
    action_width = max(len("ACTION"), *(len(style[2]) for style in STYLES.values()))
    addresses = [
        address
        for resources in groups.values()
        for address, _, _ in resources[:MAX_RESOURCES_SHOWN]
    ]
    longest = max((len(address) for address in addresses), default=0)
    resource_width = max(len("RESOURCE ADDRESS"), longest)
    resource_width = min(resource_width, PANEL_WIDTH + 2 - action_width - 7)
    return action_width + resource_width + 7


def render_summary(
    plan: dict[str, Any], groups: dict[str, list], panel_width: int
) -> int:
    print(panel_border("\u256d", "\u256e", panel_width))
    panel_line_centered("TFBRIEF", panel_width)
    print(panel_border("\u251c", "\u2524", panel_width))
    total = sum(map(len, groups.values()))
    if total:
        palette = {
            "replace": "45",
            "delete": "41",
            "update": "43",
            "create": "42",
            "forget": "44",
            "other": "47",
        }
        active = [action for action in STYLES if groups[action]]
        exact = {action: len(groups[action]) * BAR_WIDTH / total for action in active}
        segments = {action: int(exact[action]) for action in active}
        remaining = BAR_WIDTH - sum(segments.values())
        for action in sorted(active, key=lambda item: exact[item] - segments[item], reverse=True)[:remaining]:
            segments[action] += 1
        strip = []
        for action in active:
            strip.append(color(" " * segments[action], palette[action]))
        panel_line("".join(strip), BAR_WIDTH, panel_width)
    print(panel_border("\u251c", "\u2524", panel_width))
    for action, (icon, shade, label) in STYLES.items():
        if action != "other" or groups[action]:
            percentage = (len(groups[action]) / total * 100) if total else 0
            value = f"{icon}  {color(label.ljust(16), shade)} {len(groups[action]):>4} {percentage:>5.1f}%"
            visible_width = (
                2 + 2 + 16 + 1 + max(4, len(str(len(groups[action]))))
                + 1 + len(f"{percentage:>5.1f}%")
            )
            panel_line(value, visible_width, panel_width)
    output_changes = sum(
        change.get("actions") not in (None, [], ["no-op"])
        for change in plan.get("output_changes", {}).values()
    )
    if output_changes:
        output_label = color("OUTPUT CHANGES".ljust(16), "36")
        visible_width = 2 + 2 + 16 + 1 + max(4, len(str(output_changes)))
        panel_line(f"\U0001f4e4  {output_label} {output_changes:>4}", visible_width, panel_width)
    print(panel_border("\u2570", "\u256f", panel_width))
    return total


def render_resource_table(groups: dict[str, list], table_width: int) -> None:
    action_width = max(len("ACTION"), *(len(style[2]) for style in STYLES.values()))
    resource_width = table_width - action_width - 7
    table_border = "+" + "-" * (action_width + 2) + "+" + "-" * (resource_width + 2) + "+"
    print(color("RESOURCE ACTIONS", "36"))
    print(table_border)
    print(f"| {'ACTION'.ljust(action_width)} | {'RESOURCE ADDRESS'.ljust(resource_width)} |")
    print(table_border)
    shown = 0
    total = sum(map(len, groups.values()))
    for action, resources in groups.items():
        _, shade, label = STYLES[action]
        for address, _, _ in resources:
            if shown >= MAX_RESOURCES_SHOWN:
                break
            action_cell = color(label.ljust(action_width), shade)
            print(f"| {action_cell} | {compact(address, resource_width).ljust(resource_width)} |")
            print(table_border)
            shown += 1
        if shown >= MAX_RESOURCES_SHOWN:
            break
    if total > shown:
        print(
            f"Resource list cap: showing {shown} of {total}; "
            f"{total - shown} more resource(s) not shown."
        )


def render_attribute_diffs(groups: dict[str, list]) -> None:
    if not (groups["update"] or groups["replace"]):
        return
    print()
    print(color("ATTRIBUTE DIFFS  (updates and replacements only)", "36"))
    attribute_width, old_width, new_width = 22, 25, 25
    table_border = (
        "+" + "-" * (attribute_width + 2)
        + "+" + "-" * (old_width + 2)
        + "+" + "-" * (new_width + 2) + "+"
    )
    for action in ("replace", "update"):
        resources = groups[action]
        icon, shade, label = STYLES[action]
        for address, resource_type, change in resources:
            heading = f"{icon} {label}  {resource_type}  {address}"
            print(compact(heading, PANEL_WIDTH))
            fields = list(changed_fields(change))
            if not fields:
                print("   No known field-level differences.")
                continue
            print(table_border)
            print(
                f"| {color('ATTRIBUTE'.ljust(attribute_width), '36')} "
                f"| {color('BEFORE'.ljust(old_width), '36')} "
                f"| {color('AFTER'.ljust(new_width), '36')} |"
            )
            print(table_border)
            for path, old, new in fields[:MAX_FIELDS_SHOWN]:
                print(
                    f"| {shorten(path, attribute_width).ljust(attribute_width)} "
                    f"| {color(shorten(old, old_width).ljust(old_width), '31')} "
                    f"| {color(shorten(new, new_width).ljust(new_width), '32')} |"
                )
                print(table_border)
            if len(fields) > MAX_FIELDS_SHOWN:
                print(f"   {len(fields) - MAX_FIELDS_SHOWN} more attribute(s) not shown.")
            print()


def render(plan: dict[str, Any]) -> None:
    groups = group_resources(plan)
    summary_width = summary_panel_width(plan, groups)
    table_width = resource_table_width(groups)
    aligned_width = min(PANEL_WIDTH + 2, max(summary_width + 2, table_width))
    total = render_summary(plan, groups, aligned_width - 2)
    if groups["forget"]:
        print("\U0001f535  Stop managing removes Terraform tracking. The resource stays in place.")
    if not total:
        output_changes = sum(
            change.get("actions") not in (None, [], ["no-op"])
            for change in plan.get("output_changes", {}).values()
        )
        if output_changes:
            print("No resource changes. Output values changed.")
        else:
            print("No resource changes. The infrastructure is already up to date.")
        return
    print()
    render_resource_table(groups, aligned_width)
    render_attribute_diffs(groups)


def md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def md_html_text(value: str) -> str:
    """Escape table cell text for safe use inside HTML tags in GitHub Markdown."""
    return html.escape(md_cell(value), quote=False)


def md_action_label(action: str) -> str:
    icon, _, label = STYLES[action]
    return f"{icon} **{label}**"


def markdown_distribution_bar(groups: dict[str, list], total: int) -> str:
    """Emoji strip matching the terminal summary bar (GitHub-safe, no ANSI)."""
    if not total:
        return ""
    active = [action for action in STYLES if groups[action]]
    exact = {action: len(groups[action]) * BAR_WIDTH / total for action in active}
    segments = {action: int(exact[action]) for action in active}
    remaining = BAR_WIDTH - sum(segments.values())
    for action in sorted(active, key=lambda item: exact[item] - segments[item], reverse=True)[
        :remaining
    ]:
        segments[action] += 1
    return "".join(STYLES[action][0] * segments[action] for action in active)


def render_markdown(plan: dict[str, Any]) -> None:
    """Render plan summary as Markdown (for PR comments and job summaries)."""
    groups = group_resources(plan)
    total = sum(map(len, groups.values()))
    output_changes = sum(
        change.get("actions") not in (None, [], ["no-op"])
        for change in plan.get("output_changes", {}).values()
    )

    print("## TfBrief plan summary")
    print()
    if total:
        bar = markdown_distribution_bar(groups, total)
        if bar:
            print(bar)
            print()
        print(f"**Resource changes:** {total}")
        print()
        print("| Action | Count | Share |")
        print("| --- | ---: | ---: |")
        for action, (_, _, _label) in STYLES.items():
            if action == "other" and not groups[action]:
                continue
            count = len(groups[action])
            share = (count / total * 100) if total else 0
            print(f"| {md_action_label(action)} | {count} | {share:.1f}% |")
        print()
    if output_changes:
        print(f"📤 **Output changes:** {output_changes}")
        print()
    if groups["forget"]:
        print(
            "> 🔵 **Note:** Stop managing removes Terraform tracking only; "
            "the resource stays in the cloud."
        )
        print()
    if not total:
        if output_changes:
            print(
                "No resource changes. **Output values changed** — "
                "review outputs in the Terraform plan before apply."
            )
        else:
            print("No resource changes. The infrastructure is already up to date.")
        return

    print("### Resource actions")
    print()
    print("| Action | Resource address |")
    print("| --- | --- |")
    shown = 0
    for action, resources in groups.items():
        for address, _, _ in resources:
            if shown >= MAX_RESOURCES_SHOWN:
                break
            print(f"| {md_action_label(action)} | {md_cell(address)} |")
            shown += 1
        if shown >= MAX_RESOURCES_SHOWN:
            break
    if total > shown:
        print()
        print(
            f"*Resource list cap: showing {shown} of {total}; "
            f"{total - shown} more resource(s) not shown.*"
        )
    print()

    if not (groups["update"] or groups["replace"]):
        return

    print("### Attribute changes")
    print()
    for action in ("replace", "update"):
        resources = groups[action]
        _, _, label = STYLES[action]
        icon = STYLES[action][0]
        for address, resource_type, change in resources:
            fields = list(changed_fields(change))
            print(
                f"#### {icon} {label} — `{md_cell(resource_type)}` — `{md_cell(address)}`"
            )
            print()
            if not fields:
                print("_No known field-level differences._")
                print()
                continue
            print("| Attribute | 🔴 Before | 🟢 After |")
            print("| --- | --- | --- |")
            for path, old, new in fields[:MAX_FIELDS_SHOWN]:
                print(
                    f"| {md_cell(path)} | <del>{md_html_text(old)}</del> "
                    f"| <strong>{md_html_text(new)}</strong> |"
                )
            if len(fields) > MAX_FIELDS_SHOWN:
                print()
                print(f"*{len(fields) - MAX_FIELDS_SHOWN} more attribute(s) not shown.*")
            print()


def parse_args(argv: list[str]) -> tuple[str, bool] | None:
    """Return (output_format, has_changes) or None on invalid input."""
    output_format = "text"
    has_changes = False
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--has-changes":
            has_changes = True
            index += 1
            continue
        if token in ("--format", "-f"):
            index += 1
            if index >= len(argv):
                return None
            output_format = argv[index].lower()
            index += 1
            continue
        if token.startswith("--format="):
            output_format = token.split("=", 1)[1].lower()
            index += 1
            continue
        return None
    if has_changes and output_format != "text":
        return None
    if output_format not in ("text", "markdown", "md"):
        return None
    if output_format == "md":
        output_format = "markdown"
    return output_format, has_changes


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:] if argv is None else argv
    parsed = parse_args(args)
    if parsed is None:
        print(
            "Usage: tfbrief [--has-changes] [--format text|markdown]",
            file=sys.stderr,
        )
        print(
            "       python -m tfbrief [--has-changes] [--format text|markdown]",
            file=sys.stderr,
        )
        return 2
    output_format, has_changes = parsed
    try:
        plan = json.load(sys.stdin)
    except json.JSONDecodeError as error:
        print(f"Invalid plan JSON: {error}", file=sys.stderr)
        return 1
    if has_changes:
        print(str(plan_has_changes(plan)).lower())
        return 0
    if output_format == "markdown":
        render_markdown(plan)
    else:
        render(plan)
    return 0


def cli() -> None:
    raise SystemExit(main())
