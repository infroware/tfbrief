#!/usr/bin/env python3
"""Review terraform show -json plans or report whether their actions need apply."""

from __future__ import annotations

import html
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterable, NamedTuple

ACTION_ORDER = ("replace", "delete", "update", "create", "forget", "other")
DESTRUCTIVE_ACTIONS = frozenset({"replace", "delete"})

STYLES = {
    "replace": ("\U0001f7e3", "35", "REPLACE"),
    "delete": ("\U0001f534", "31", "DELETE"),
    "update": ("\U0001f7e1", "33", "UPDATE"),
    "create": ("\U0001f7e2", "32", "CREATE"),
    "forget": ("\U0001f535", "36", "STOP MANAGING"),
    "other": ("\u26aa", "37", "OTHER"),
}

HIDDEN_VALUE = "[REDACTED]"
# Path heuristics: prefer segment-anchored or key-like patterns so names such
# as authorized_networks or enable_encryption are not treated as secrets.
SECRET_NAME = re.compile(
    r"secret|password|passwd|pwd|token|private.?key|credential|credentials|"
    r"api.?key|access.?key|client.?secret|bearer.?token|"
    r"connection.?string|encryption.?key|signing.?key|session.?key|ssh.?key|"
    r"passphrase|private.?data|master.?key|db.?pass|cert.?pem",
    re.IGNORECASE,
)
SEGMENT_SECRET = re.compile(
    r"(^|_)"
    r"(master_?pass(word)?|db_?pass(word)?|admin_?pass(word)?|root_?pass(word)?|"
    r"api_?token|auth_?token|refresh_?token|access_?token|id_?token|"
    r"secret_?key|signing_?secret|private_?key|client.?secret|"
    r"shared_?key|primary_?key|secondary_?key|kube_?config|"
    r"user_data|custom_data)"
    r"(_|$)",
    re.IGNORECASE,
)
SECRET_RESOURCE_TYPE = re.compile(
    r"(?:^|_)secret(?:_v\d+)?$|"
    r"(?:^|_)secret_version$|"
    r"tls_private_key$|"
    r"random_password$|"
    r"iam_access_key$|"
    r"(?:application|service_principal)_password$",
    re.IGNORECASE,
)
SECRET_PAYLOAD_SEGMENT = re.compile(
    r"^(value|data|data_raw|binary_data|secret_string|secret_binary|"
    r"result|plaintext|content|secret)$",
    re.IGNORECASE,
)
SECRET_VALUE = re.compile(
    r"Password\s*=|"
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----|"
    r"(?:^|[^A-Za-z0-9])AKIA[0-9A-Z]{16}(?:[^A-Za-z0-9]|$)",
    re.IGNORECASE,
)
_MISSING = object()

# Keep CI log output readable without horizontal scrolling in Azure DevOps and
# GitHub Actions. Resource and diff tables use this same compact width budget.
PANEL_WIDTH = 96
BAR_WIDTH = 30
MAX_RESOURCES_SHOWN = 50
MAX_FIELDS_SHOWN = 40
MAX_MARKDOWN_BYTES = 50_000
MARKDOWN_TRUNCATION_NOTE = "\n\n*Summary truncated to fit the comment size limit.*\n"

USAGE = (
    "Usage: tfbrief [options] [plan.json]\n"
    "       python -m tfbrief [options] [plan.json]\n"
    "\n"
    "  --has-changes              Print true or false (apply gate); not combined with --format\n"
    "  --format, -f FORMAT        text (default), markdown, or md\n"
    "  --include-actions LIST     Comma-separated filter: replace,delete,update,create,forget,other\n"
    "  --match PATTERN            Show only resource addresses matching regex (display only)\n"
    "  --no-color                 Disable ANSI colors (also honors NO_COLOR)\n"
    "  --version, -V              Print the TfBrief version and exit\n"
    "  --help, -h                 Show this help\n"
    "\n"
    "  plan.json                  Optional path to terraform show -json (default: stdin).\n"
    "                             Filters do not affect --has-changes."
)


def parse_action_filter(raw: str) -> frozenset[str] | None:
    actions = frozenset(part.strip().lower() for part in raw.split(",") if part.strip())
    unknown = actions - frozenset(ACTION_ORDER)
    if unknown:
        print(
            f"Unknown --include-actions: {', '.join(sorted(unknown))}",
            file=sys.stderr,
        )
        return None
    return actions


def parse_address_match(raw: str) -> re.Pattern[str] | None:
    try:
        return re.compile(raw, re.IGNORECASE)
    except re.error as error:
        print(f"Invalid --match pattern: {error}", file=sys.stderr)
        return None

_color_disabled = False


class Options(NamedTuple):
    output_format: str = "text"
    has_changes: bool = False
    plan_path: str | None = None
    show_help: bool = False
    show_version: bool = False
    no_color: bool = False
    include_actions: frozenset[str] | None = None
    address_match: re.Pattern[str] | None = None


@dataclass
class RenderContext:
    include_actions: frozenset[str] | None = None
    address_pattern: re.Pattern[str] | None = None
    redaction_count: int = 0
    resources_list_capped: bool = field(default=False)
    attribute_diffs_capped: bool = field(default=False)
    output_list_capped: bool = field(default=False)
    markdown_truncated: bool = field(default=False)

    @classmethod
    def from_options(cls, options: Options) -> RenderContext:
        return cls(
            include_actions=options.include_actions,
            address_pattern=options.address_match,
        )


_active_render: RenderContext | None = None


def module_path(address: str) -> str:
    """Terraform module prefix from a resource address (root if unmodule)."""
    segments = address.split(".")
    modules: list[str] = []
    index = 0
    while index < len(segments):
        if segments[index] == "module" and index + 1 < len(segments):
            modules.append(f"module.{segments[index + 1]}")
            index += 2
        else:
            break
    return ".".join(modules) if modules else "(root)"


def disable_color() -> None:
    global _color_disabled
    _color_disabled = True


def use_color() -> bool:
    return not _color_disabled and "NO_COLOR" not in os.environ


def plain(value: Any) -> str:
    text = str(value)
    return "".join(char if char.isprintable() else "?" for char in text)


def flatten(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict) and value:
        for key, nested in value.items():
            child = f"{path}.{key}" if path else str(key)
            yield from flatten(nested, child)
    elif isinstance(value, list) and value:
        for index, nested in enumerate(value):
            child = f"{path}.{index}" if path else str(index)
            yield from flatten(nested, child)
    else:
        yield path or "(value)", value


def flatten_mask_paths(mask: Any, path: str = "") -> Iterable[str]:
    """Yield dotted paths marked true in a Terraform sensitive/unknown mask."""
    if mask is True:
        if path:
            yield path
        return
    if isinstance(mask, dict):
        for key, nested in mask.items():
            child = f"{path}.{key}" if path else str(key)
            yield from flatten_mask_paths(nested, child)
    elif isinstance(mask, list):
        for index, nested in enumerate(mask):
            child = f"{path}.{index}" if path else str(index)
            yield from flatten_mask_paths(nested, child)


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
            print(
                f"tfbrief: ignoring invalid TFBRIEF_REDACT_PATTERNS entry {part!r}",
                file=sys.stderr,
            )
    return tuple(patterns)


def path_looks_secret(path: str, resource_type: str = "") -> bool:
    if resource_type and SECRET_RESOURCE_TYPE.search(resource_type):
        if any(SECRET_PAYLOAD_SEGMENT.match(segment) for segment in path.split(".")):
            return True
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


def value_looks_secret(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return SECRET_VALUE.search(value) is not None


def display_value(
    value: Any,
    path: str,
    sensitive_mask: Any,
    unknown_mask: Any | None = None,
    resource_type: str = "",
    redact: bool = False,
) -> str:
    if (
        redact
        or marked(sensitive_mask, path)
        or path_looks_secret(path, resource_type)
    ):
        if _active_render is not None:
            _active_render.redaction_count += 1
        return HIDDEN_VALUE
    if unknown_mask is not None and marked(unknown_mask, path):
        return "(known after apply)"
    if value is _MISSING:
        return "(not set)"
    if value_looks_secret(value):
        if _active_render is not None:
            _active_render.redaction_count += 1
        return HIDDEN_VALUE
    return plain(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def shorten(value: str, width: int, counterpart: str | None = None) -> str:
    value = value.replace("|", "¦")
    if width <= 1:
        return "…"[: max(width, 0)]
    if len(value) <= width:
        return value
    ellipsis = "…"
    if counterpart is not None:
        other = counterpart.replace("|", "¦")
        index = 0
        limit = min(len(value), len(other))
        while index < limit and value[index] == other[index]:
            index += 1
        if index > max(4, (width - 1) // 2):
            context = min(8, max(4, width // 4))
            start = max(0, index - context)
            prefix = ellipsis if start else ""
            available = width - len(prefix)
            chunk = value[start:]
            if len(chunk) <= available:
                return prefix + chunk
            return prefix + chunk[: available - 1] + ellipsis
    return value[: width - 1] + ellipsis


def compact(value: str, width: int) -> str:
    value = value.replace("|", "¦")
    if len(value) <= width:
        return value
    marker = "..."
    remaining = width - len(marker)
    left = (remaining + 1) // 2
    right = remaining - left
    return value[:left] + marker + (value[-right:] if right else "")


def changed_fields(
    change: dict[str, Any],
    resource_type: str = "",
) -> Iterable[tuple[str, str, str]]:
    before = dict(flatten(change.get("before"))) if change.get("before") is not None else {}
    after = dict(flatten(change.get("after"))) if change.get("after") is not None else {}
    sensitive_mask = union_masks(
        change.get("before_sensitive", False), change.get("after_sensitive", False)
    )
    after_unknown = change.get("after_unknown") or {}
    unknown_paths: set[str] = set()
    if after_unknown is True:
        unknown_paths = set(after) if after else {"(after)"}
    elif after_unknown:
        unknown_paths = set(flatten_mask_paths(after_unknown))
    for path in sorted(set(before) | set(after) | unknown_paths):
        old = before.get(path, _MISSING)
        new = after.get(path, _MISSING)
        if old != new or marked(after_unknown, path) or path in unknown_paths:
            redact = (
                path_looks_secret(path, resource_type)
                or marked(sensitive_mask, path)
                or value_looks_secret(old)
                or value_looks_secret(new)
            )
            yield (
                path,
                display_value(
                    old, path, sensitive_mask, resource_type=resource_type, redact=redact
                ),
                display_value(
                    new,
                    path,
                    sensitive_mask,
                    after_unknown,
                    resource_type=resource_type,
                    redact=redact,
                ),
            )


def color(value: str, shade: str) -> str:
    if not use_color():
        return value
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


def resource_changes_list(plan: dict[str, Any]) -> list[Any]:
    resources = plan.get("resource_changes") or []
    return resources if isinstance(resources, list) else []


def output_changes_map(plan: dict[str, Any]) -> dict[str, Any]:
    outputs = plan.get("output_changes", {})
    return outputs if isinstance(outputs, dict) else {}


def output_change_count(plan: dict[str, Any]) -> int:
    return sum(
        1
        for change in output_changes_map(plan).values()
        if isinstance(change, dict) and change.get("actions") not in (None, [], ["no-op"])
    )


def iter_changed_outputs(plan: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    for name, change in output_changes_map(plan).items():
        if not isinstance(change, dict):
            continue
        if change.get("actions") not in (None, [], ["no-op"]):
            yield str(name), change


def filter_groups(
    groups: dict[str, list[tuple[str, str, dict[str, Any]]]],
    ctx: RenderContext | None,
) -> dict[str, list[tuple[str, str, dict[str, Any]]]]:
    if ctx is None or (ctx.include_actions is None and ctx.address_pattern is None):
        return groups
    filtered: dict[str, list[tuple[str, str, dict[str, Any]]]] = {
        action: [] for action in STYLES
    }
    for action in ACTION_ORDER:
        if ctx.include_actions is not None and action not in ctx.include_actions:
            continue
        for address, resource_type, change in groups.get(action, []):
            if ctx.address_pattern is not None and not ctx.address_pattern.search(address):
                continue
            filtered[action].append((address, resource_type, change))
    return filtered


def group_resources(plan: dict[str, Any]) -> dict[str, list[tuple[str, str, dict[str, Any]]]]:
    groups: dict[str, list[tuple[str, str, dict[str, Any]]]] = {action: [] for action in STYLES}
    for resource in resource_changes_list(plan):
        if not isinstance(resource, dict):
            continue
        change = resource.get("change")
        if not isinstance(change, dict):
            continue
        actions = change.get("actions")
        if not isinstance(actions, list):
            continue
        if actions in ([], ["no-op"], ["read"]):
            continue
        action = classify_action([plain(item) if not isinstance(item, str) else item for item in actions])
        address = plain(resource.get("address", "unknown"))
        if action == "other":
            address += " (" + ", ".join(map(plain, actions)) + ")"
        groups[action].append(
            (address, plain(resource.get("type", "unknown")), change)
        )
    return groups


def iter_changed_resources(
    groups: dict[str, list[tuple[str, str, dict[str, Any]]]],
) -> Iterable[tuple[str, str, str, dict[str, Any]]]:
    for action in ACTION_ORDER:
        for address, resource_type, change in groups.get(action, []):
            yield action, address, resource_type, change


def destructive_change_count(groups: dict[str, list]) -> int:
    return sum(len(groups.get(action, [])) for action in DESTRUCTIVE_ACTIONS)


def render_destructive_banner(groups: dict[str, list]) -> None:
    count = destructive_change_count(groups)
    if not count:
        return
    message = f"\u26a0  {count} destructive change(s) (replace/delete) â€” review before apply"
    print(color(message, "31"))


def render_plan_metadata(plan: dict[str, Any]) -> None:
    version = plan.get("terraform_version")
    if isinstance(version, str) and version.strip():
        print(color(f"Terraform {version.strip()}", "36"))


def render_check_results(plan: dict[str, Any]) -> None:
    results = plan.get("check_results")
    if not isinstance(results, list) or not results:
        return
    print()
    print(color("CHECK RESULTS", "36"))
    for item in results:
        if not isinstance(item, dict):
            continue
        status = plain(item.get("status", "unknown"))
        address = plain(item.get("address") or item.get("name", "check"))
        shade = "32" if status.lower() == "pass" else "31"
        print(color(f"  {status.upper():6}  {address}", shade))
        message = item.get("failure_message") or item.get("error")
        if message:
            print(f"         {compact(plain(message), PANEL_WIDTH - 9)}")


def render_markdown_checks(plan: dict[str, Any]) -> None:
    results = plan.get("check_results")
    if not isinstance(results, list) or not results:
        return
    print("### Check results")
    print()
    print("| Status | Check |")
    print("| --- | --- |")
    for item in results:
        if not isinstance(item, dict):
            continue
        status = md_html_text(plain(item.get("status", "unknown")))
        address = md_html_text(plain(item.get("address") or item.get("name", "check")))
        print(f"| **{status}** | {address} |")
    print()


def render_render_footers(ctx: RenderContext, groups: dict[str, list], plan: dict[str, Any]) -> None:
    lines: list[str] = []
    total_resources = sum(map(len, groups.values()))
    if ctx.resources_list_capped and total_resources > MAX_RESOURCES_SHOWN:
        lines.append(
            f"Resource list: showed {MAX_RESOURCES_SHOWN} of {total_resources} "
            f"({total_resources - MAX_RESOURCES_SHOWN} hidden by cap)."
        )
    if ctx.attribute_diffs_capped and total_resources > MAX_RESOURCES_SHOWN:
        lines.append(
            f"Attribute diffs: capped at {MAX_RESOURCES_SHOWN} resources "
            f"({total_resources - MAX_RESOURCES_SHOWN} not expanded)."
        )
    if ctx.output_list_capped:
        total = output_change_count(plan)
        if total > MAX_RESOURCES_SHOWN:
            lines.append(
                f"Outputs: showed {MAX_RESOURCES_SHOWN} of {total} "
                f"({total - MAX_RESOURCES_SHOWN} hidden by cap)."
            )
    if ctx.redaction_count:
        lines.append(f"Redaction: {ctx.redaction_count} value(s) hidden as [REDACTED].")
    if ctx.markdown_truncated:
        lines.append("Markdown output was truncated for PR size limits.")
    if not lines:
        return
    print()
    print(color("SUMMARY FOOTER", "36"))
    for line in lines:
        print(f"  {line}")


def render_markdown_footers(ctx: RenderContext, groups: dict[str, list], plan: dict[str, Any]) -> None:
    lines: list[str] = []
    total_resources = sum(map(len, groups.values()))
    if ctx.resources_list_capped and total_resources > MAX_RESOURCES_SHOWN:
        lines.append(
            f"Resource list: showed **{MAX_RESOURCES_SHOWN}** of **{total_resources}**."
        )
    if ctx.attribute_diffs_capped and total_resources > MAX_RESOURCES_SHOWN:
        lines.append(f"Attribute diffs capped at **{MAX_RESOURCES_SHOWN}** resources.")
    if ctx.redaction_count:
        lines.append(f"**{ctx.redaction_count}** value(s) redacted.")
    if ctx.markdown_truncated:
        lines.append("Output truncated for GitHub comment size.")
    if not lines:
        return
    print()
    print("---")
    print()
    for line in lines:
        print(f"*{line}*")


def plan_has_changes(plan: dict[str, Any]) -> bool:
    """Return true for resource or output actions that require a Terraform apply."""
    if not isinstance(plan, dict):
        return False
    for resource in resource_changes_list(plan):
        if not isinstance(resource, dict):
            continue
        change = resource.get("change")
        if not isinstance(change, dict):
            continue
        actions = change.get("actions", [])
        if isinstance(actions, list) and any(action not in {"no-op", "read"} for action in actions):
            return True
    for change in output_changes_map(plan).values():
        if not isinstance(change, dict):
            continue
        actions = change.get("actions", [])
        if isinstance(actions, list) and any(action != "no-op" for action in actions):
            return True
    return False


def summary_panel_width(plan: dict[str, Any], groups: dict[str, list]) -> int:
    total = sum(map(len, groups.values()))
    output_changes = output_change_count(plan)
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
        for _action, address, _resource_type, _change in iter_changed_resources(groups)
    ][:MAX_RESOURCES_SHOWN]
    module_labels = [f"Module: {module_path(address)}" for address in addresses]
    longest = max(
        (*[len(address) for address in addresses], *(len(label) for label in module_labels)),
        default=0,
    )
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
    output_changes = output_change_count(plan)
    if output_changes:
        output_label = color("OUTPUT CHANGES".ljust(16), "36")
        visible_width = 2 + 2 + 16 + 1 + max(4, len(str(output_changes)))
        panel_line(f"\U0001f4e4  {output_label} {output_changes:>4}", visible_width, panel_width)
    print(panel_border("\u2570", "\u256f", panel_width))
    return total


def render_resource_table(
    groups: dict[str, list],
    table_width: int,
    ctx: RenderContext | None = None,
) -> None:
    action_width = max(len("ACTION"), *(len(style[2]) for style in STYLES.values()))
    resource_width = table_width - action_width - 7
    table_border = "+" + "-" * (action_width + 2) + "+" + "-" * (resource_width + 2) + "+"
    print(color("RESOURCE ACTIONS", "36"))
    print(table_border)
    print(f"| {'ACTION'.ljust(action_width)} | {'RESOURCE ADDRESS'.ljust(resource_width)} |")
    print(table_border)
    shown = 0
    total = sum(map(len, groups.values()))
    current_module: str | None = None
    for action, address, _resource_type, _change in iter_changed_resources(groups):
        if shown >= MAX_RESOURCES_SHOWN:
            break
        module = module_path(address)
        if module != current_module:
            module_cell = compact(f"Module: {module}", resource_width).ljust(resource_width)
            print(
                color(
                    f"| {' ' * action_width} | {module_cell} |",
                    "36",
                )
            )
            print(table_border)
            current_module = module
        _, shade, label = STYLES[action]
        action_cell = color(label.ljust(action_width), shade)
        print(f"| {action_cell} | {compact(address, resource_width).ljust(resource_width)} |")
        print(table_border)
        shown += 1
    if total > shown:
        if ctx is not None:
            ctx.resources_list_capped = True
        print(
            f"Resource list cap: showing {shown} of {total}; "
            f"{total - shown} more resource(s) not shown."
        )


def _diff_table_border(attribute_width: int, old_width: int, new_width: int) -> str:
    return (
        "+" + "-" * (attribute_width + 2)
        + "+" + "-" * (old_width + 2)
        + "+" + "-" * (new_width + 2) + "+"
    )


def render_field_table(fields: list[tuple[str, str, str]]) -> None:
    attribute_width, old_width, new_width = 22, 25, 25
    table_border = _diff_table_border(attribute_width, old_width, new_width)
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
            f"| {color(shorten(old, old_width, new).ljust(old_width), '31')} "
            f"| {color(shorten(new, new_width, old).ljust(new_width), '32')} |"
        )
        print(table_border)
    if len(fields) > MAX_FIELDS_SHOWN:
        print(f"   {len(fields) - MAX_FIELDS_SHOWN} more attribute(s) not shown.")


def render_attribute_diffs(
    groups: dict[str, list],
    *,
    start_index: int = 0,
    limit: int = MAX_RESOURCES_SHOWN,
) -> int:
    resources = list(iter_changed_resources(groups))
    if not resources:
        return 0
    print()
    print(color("ATTRIBUTE DIFFS", "36"))
    shown = 0
    for action, address, resource_type, change in resources[start_index:start_index + limit]:
        icon, _shade, label = STYLES[action]
        heading = f"{icon} {label}  {resource_type}  {address}"
        print(compact(heading, PANEL_WIDTH))
        fields = list(changed_fields(change, resource_type))
        if not fields:
            print("   No known field-level differences.")
        else:
            render_field_table(fields)
        print()
        shown += 1
    return shown


def render_output_diffs(plan: dict[str, Any], ctx: RenderContext | None = None) -> None:
    outputs = list(iter_changed_outputs(plan))
    if not outputs:
        return
    print()
    print(color("OUTPUT CHANGES", "36"))
    shown = 0
    total = len(outputs)
    for name, change in outputs:
        if shown >= MAX_RESOURCES_SHOWN:
            break
        print(compact(f"\U0001f4e4  OUTPUT  {name}", PANEL_WIDTH))
        fields = list(changed_fields(change, resource_type=""))
        # If the output is a scalar, flatten used "(value)" — show the output name instead.
        fields = [
            (name if path == "(value)" else path, old, new) for path, old, new in fields
        ]
        if not fields:
            unknown = change.get("after_unknown")
            if unknown is True or unknown:
                print("   (known after apply)")
            else:
                print("   No known field-level differences.")
        else:
            render_field_table(fields)
        print()
        shown += 1
    if total > shown:
        if ctx is not None:
            ctx.output_list_capped = True
        print(
            f"Output list cap: showing {shown} of {total}; "
            f"{total - shown} more output(s) not shown."
        )


def render(plan: dict[str, Any], ctx: RenderContext | None = None) -> None:
    global _active_render
    previous = _active_render
    _active_render = ctx
    try:
        groups = filter_groups(group_resources(plan), ctx)
        summary_width = summary_panel_width(plan, groups)
        table_width = resource_table_width(groups)
        aligned_width = min(PANEL_WIDTH + 2, max(summary_width + 2, table_width))
        render_plan_metadata(plan)
        render_check_results(plan)
        total = render_summary(plan, groups, aligned_width - 2)
        if groups["forget"]:
            print("\U0001f535  Stop managing removes Terraform tracking. The resource stays in place.")
        output_changes = output_change_count(plan)
        if not total:
            if output_changes:
                print("No resource changes. Output values changed.")
                render_output_diffs(plan, ctx)
            else:
                print("No resource changes. The infrastructure is already up to date.")
            if ctx is not None:
                render_render_footers(ctx, groups, plan)
            return
        render_destructive_banner(groups)
        print()
        render_resource_table(groups, aligned_width, ctx)
        render_attribute_diffs(groups, limit=MAX_RESOURCES_SHOWN)
        resource_total = sum(map(len, groups.values()))
        if resource_total > MAX_RESOURCES_SHOWN:
            if ctx is not None:
                ctx.attribute_diffs_capped = True
            hidden = resource_total - MAX_RESOURCES_SHOWN
            print(
                f"Attribute diffs cap: showing field diffs for {MAX_RESOURCES_SHOWN} of "
                f"{resource_total} resources; {hidden} more resource(s) not shown."
            )
        render_output_diffs(plan, ctx)
        if ctx is not None:
            render_render_footers(ctx, groups, plan)
    finally:
        _active_render = previous


def md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def md_html_text(value: str) -> str:
    """Escape table cell text for safe use inside HTML tags in GitHub Markdown."""
    return html.escape(md_cell(value), quote=False)


def md_code(value: str) -> str:
    """Safe inline code span for resource types and addresses."""
    text = md_html_text(value).replace("`", "'")
    return f"`{text}`"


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


def render_markdown_field_table(fields: list[tuple[str, str, str]]) -> None:
    print("| Attribute | 🔴 Before | 🟢 After |")
    print("| --- | --- | --- |")
    for path, old, new in fields[:MAX_FIELDS_SHOWN]:
        print(
            f"| {md_html_text(path)} | <del>{md_html_text(old)}</del> "
            f"| <strong>{md_html_text(new)}</strong> |"
        )
    if len(fields) > MAX_FIELDS_SHOWN:
        print()
        print(f"*{len(fields) - MAX_FIELDS_SHOWN} more attribute(s) not shown.*")


def render_markdown_output_diffs(plan: dict[str, Any]) -> None:
    outputs = list(iter_changed_outputs(plan))
    if not outputs:
        return
    print("### Output changes")
    print()
    shown = 0
    total = len(outputs)
    for name, change in outputs:
        if shown >= MAX_RESOURCES_SHOWN:
            break
        print(f"#### 📤 OUTPUT — {md_code(name)}")
        print()
        fields = list(changed_fields(change, resource_type=""))
        fields = [
            (name if path == "(value)" else path, old, new) for path, old, new in fields
        ]
        if not fields:
            unknown = change.get("after_unknown")
            if unknown is True or unknown:
                print("_(known after apply)_")
            else:
                print("_No known field-level differences._")
        else:
            render_markdown_field_table(fields)
        print()
        shown += 1
    if total > shown:
        print(
            f"*Output list cap: showing {shown} of {total}; "
            f"{total - shown} more output(s) not shown.*"
        )
        print()


def _render_markdown(plan: dict[str, Any], ctx: RenderContext | None = None) -> None:
    """Render the complete Markdown summary before applying the output-size cap."""
    groups = filter_groups(group_resources(plan), ctx)
    total = sum(map(len, groups.values()))
    output_changes = output_change_count(plan)
    version = plan.get("terraform_version")
    if isinstance(version, str) and version.strip():
        print(f"*Terraform {md_html_text(version.strip())}*")
        print()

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
    render_markdown_checks(plan)
    if not total:
        if output_changes:
            print(
                "No resource changes. **Output values changed** — "
                "review outputs in the Terraform plan before apply."
            )
            print()
            render_markdown_output_diffs(plan)
        else:
            print("No resource changes. The infrastructure is already up to date.")
        if ctx is not None:
            render_markdown_footers(ctx, groups, plan)
        return

    destructive = destructive_change_count(groups)
    if destructive:
        print(f"âš  **{destructive} destructive change(s)** (replace/delete) â€” review before apply.")
        print()

    print("### Resource actions")
    print()
    print("| Action | Resource address |")
    print("| --- | --- |")
    shown = 0
    current_module: str | None = None
    for action, address, _resource_type, _change in iter_changed_resources(groups):
        if shown >= MAX_RESOURCES_SHOWN:
            break
        module = module_path(address)
        if module != current_module:
            print(f"| | **Module `{md_cell(module)}`** |")
            current_module = module
        print(f"| {md_action_label(action)} | {md_html_text(address)} |")
        shown += 1
    if total > shown:
        if ctx is not None:
            ctx.resources_list_capped = True
        print()
        print(
            f"*Resource list cap: showing {shown} of {total}; "
            f"{total - shown} more resource(s) not shown.*"
        )
    print()

    print("### Attribute changes")
    print()
    shown = 0
    current_module = None
    for action, address, resource_type, change in iter_changed_resources(groups):
        if shown >= MAX_RESOURCES_SHOWN:
            break
        module = module_path(address)
        if module != current_module:
            print(f"##### Module `{md_cell(module)}`")
            print()
            current_module = module
        icon, _, label = STYLES[action]
        fields = list(changed_fields(change, resource_type))
        print(
            f"#### {icon} {label} — {md_code(resource_type)} — {md_code(address)}"
        )
        print()
        if not fields:
            print("_No known field-level differences._")
            print()
        else:
            render_markdown_field_table(fields)
            print()
        shown += 1
    if total > shown:
        if ctx is not None:
            ctx.attribute_diffs_capped = True
        print(
            f"*Attribute diffs cap: showing field diffs for {shown} of {total} "
            f"resources; {total - shown} more resource(s) not shown.*"
        )
        print()

    render_markdown_output_diffs(plan)
    if ctx is not None:
        render_markdown_footers(ctx, groups, plan)


def render_markdown(plan: dict[str, Any], ctx: RenderContext | None = None) -> None:
    """Render a size-bounded Markdown summary for PR comments and job summaries."""
    global _active_render
    previous = _active_render
    _active_render = ctx
    try:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            _render_markdown(plan, ctx)
        rendered = buffer.getvalue()
        encoded = rendered.encode("utf-8")
        note = MARKDOWN_TRUNCATION_NOTE
        note_bytes = note.encode("utf-8")
        if len(encoded) <= MAX_MARKDOWN_BYTES:
            print(rendered, end="")
            return

        if ctx is not None:
            ctx.markdown_truncated = True
        budget = MAX_MARKDOWN_BYTES - len(note_bytes)
        prefix = encoded[:budget].decode("utf-8", errors="ignore")
        last_newline = prefix.rfind("\n")
        if last_newline >= 0:
            prefix = prefix[:last_newline]
        print(prefix + note, end="")
        if ctx is not None:
            render_markdown_footers(ctx, filter_groups(group_resources(plan), ctx), plan)
    finally:
        _active_render = previous


def parse_args(argv: list[str]) -> Options | None:
    """Return parsed options or None on invalid input."""
    if any(token in ("-h", "--help") for token in argv):
        return Options(show_help=True)
    if any(token in ("-V", "--version") for token in argv):
        return Options(show_version=True)

    output_format = "text"
    has_changes = False
    no_color = False
    plan_path: str | None = None
    include_actions: frozenset[str] | None = None
    address_match: re.Pattern[str] | None = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--has-changes":
            has_changes = True
            index += 1
            continue
        if token == "--no-color":
            no_color = True
            index += 1
            continue
        if token in ("--include-actions", "--actions"):
            index += 1
            if index >= len(argv):
                return None
            include_actions = parse_action_filter(argv[index])
            if include_actions is None:
                return None
            index += 1
            continue
        if token.startswith("--include-actions=") or token.startswith("--actions="):
            include_actions = parse_action_filter(token.split("=", 1)[1])
            if include_actions is None:
                return None
            index += 1
            continue
        if token == "--match":
            index += 1
            if index >= len(argv):
                return None
            address_match = parse_address_match(argv[index])
            if address_match is None:
                return None
            index += 1
            continue
        if token.startswith("--match="):
            address_match = parse_address_match(token.split("=", 1)[1])
            if address_match is None:
                return None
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
        if token == "-":
            if plan_path is not None:
                return None
            plan_path = "-"
            index += 1
            continue
        if token.startswith("-"):
            return None
        if plan_path is not None:
            return None
        plan_path = token
        index += 1
    if has_changes and output_format != "text":
        return None
    if output_format not in ("text", "markdown", "md"):
        return None
    if output_format == "md":
        output_format = "markdown"
    return Options(
        output_format=output_format,
        has_changes=has_changes,
        plan_path=plan_path,
        no_color=no_color,
        include_actions=include_actions,
        address_match=address_match,
    )


def package_version() -> str:
    from tfbrief import __version__

    return __version__


def load_plan(plan_path: str | None) -> dict[str, Any]:
    if plan_path and plan_path != "-":
        with open(plan_path, encoding="utf-8-sig") as handle:
            plan = json.load(handle)
    else:
        plan = json.load(sys.stdin)
    if not isinstance(plan, dict):
        raise TypeError("expected a JSON object")
    return plan


def main(argv: list[str] | None = None) -> int:
    global _color_disabled
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:] if argv is None else argv
    parsed = parse_args(args)
    if parsed is None:
        print(
            "Usage: tfbrief [--has-changes] [--format text|markdown] [plan.json]",
            file=sys.stderr,
        )
        print("       tfbrief --help", file=sys.stderr)
        return 2
    if parsed.show_help:
        print(USAGE)
        return 0
    if parsed.show_version:
        print(f"tfbrief {package_version()}")
        return 0
    if parsed.no_color:
        disable_color()
    output_format, has_changes = parsed.output_format, parsed.has_changes
    ctx = RenderContext.from_options(parsed)
    try:
        plan = load_plan(parsed.plan_path)
    except json.JSONDecodeError as error:
        print(f"Invalid plan JSON: {error}", file=sys.stderr)
        return 1
    except UnicodeError as error:
        print(f"Invalid plan encoding: {error}", file=sys.stderr)
        return 1
    except TypeError as error:
        print(f"Invalid plan JSON: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        target = parsed.plan_path or "stdin"
        print(f"Cannot read plan file: {target}: {error}", file=sys.stderr)
        return 1
    try:
        if has_changes:
            print(str(plan_has_changes(plan)).lower())
            return 0
        if output_format == "markdown":
            render_markdown(plan, ctx)
        else:
            render(plan, ctx)
        return 0
    except (TypeError, KeyError, AttributeError, ValueError, IndexError) as error:
        print(f"Invalid plan JSON: {error}", file=sys.stderr)
        return 1
    finally:
        if parsed.no_color:
            _color_disabled = False


def cli() -> None:
    raise SystemExit(main())
