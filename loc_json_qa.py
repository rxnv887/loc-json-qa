#!/usr/bin/env python3
"""loc-json-qa: Lightweight CLI for game & app JSON localization QA and patch diffing.

Zero external dependencies (Python 3.9+ standard library only).

Subcommands:
  qa    Check a translated JSON file against its source JSON (missing/extra keys,
        empty or untranslated strings, broken placeholders/tags, UI length overflow).
  diff  Compare an old and new source JSON across game patches (with optional current
        translation lookup and difflib fuzzy matching for keyless string arrays).
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PLACEHOLDER_PATTERNS = [
    re.compile(r"\{[^{}\s]+(?::[^{}\s]+)?\}"),          # {0}, {name}, {count:d}
    re.compile(r"%(?:\([^)]+\))?[-+#0 ]*\d*(?:\.\d+)?[diouxXeEfFgGcrs%]"),  # %s, %d, %.1f
    re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:=[^>\s]+)?\s*/?>"),            # <color=#fff>, </b>
    re.compile(r"\n"),                                  # explicit line breaks
]

SKIP_UNTRANSLATED_RE = re.compile(r"^[\d\s\W_vV.%+-]+$")


@dataclass
class QAIssue:
    severity: str  # "ERROR" | "WARN"
    code: str
    path: str
    message: str
    source: str = ""
    target: str = ""


@dataclass
class DiffEntry:
    kind: str  # "ADDED" | "MODIFIED" | "REMOVED"
    path: str
    old_source: str = ""
    new_source: str = ""
    current_translation: str = ""


def load_json(path: Path) -> Any:
    """Load JSON using utf-8-sig so files with UTF-8 BOM work cleanly."""
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as exc:
        print(
            f"Error: invalid JSON in {path} (line {exc.lineno}, column {exc.colno}): {exc.msg}",
            file=sys.stderr,
        )
        sys.exit(2)


def flatten_strings(data: Any, prefix: str = "") -> dict[str, str]:
    """Flatten nested dicts/lists into path -> string value."""
    result: dict[str, str] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            child_path = f"{prefix}.{key}" if prefix else str(key)
            result.update(flatten_strings(value, child_path))
    elif isinstance(data, list):
        for idx, value in enumerate(data):
            child_path = f"{prefix}[{idx}]"
            result.update(flatten_strings(value, child_path))
    elif isinstance(data, str):
        result[prefix] = data
    return result


def collect_diff_nodes(data: Any, prefix: str = "") -> dict[str, str | list[str]]:
    """Collect string values and keyless string arrays for patch diffing."""
    nodes: dict[str, str | list[str]] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            child_path = f"{prefix}.{key}" if prefix else str(key)
            nodes.update(collect_diff_nodes(value, child_path))
    elif isinstance(data, list):
        if all(isinstance(item, str) for item in data):
            nodes[prefix] = list(data)
        else:
            for idx, value in enumerate(data):
                child_path = f"{prefix}[{idx}]"
                nodes.update(collect_diff_nodes(value, child_path))
    elif isinstance(data, str):
        nodes[prefix] = data
    return nodes


def extract_tokens(text: str) -> Counter[str]:
    """Extract format placeholders, markup tags, and line breaks as a multiset."""
    tokens: Counter[str] = Counter()
    for pattern in PLACEHOLDER_PATTERNS:
        for match in pattern.findall(text):
            if match == "%%":
                continue
            tokens[match] += 1
    return tokens


def run_qa(
    source_data: Any,
    target_data: Any,
    max_ratio: float = 1.8,
    min_len: int = 8,
    check_newlines: bool = True,
) -> list[QAIssue]:
    """Compare source and target localization JSON and return QA issues."""
    src_map = flatten_strings(source_data)
    tgt_map = flatten_strings(target_data)
    issues: list[QAIssue] = []

    for path, src_val in src_map.items():
        if path not in tgt_map:
            issues.append(
                QAIssue(
                    severity="ERROR",
                    code="missing_key",
                    path=path,
                    message="Key is present in source but missing in target.",
                    source=src_val,
                )
            )
            continue

        tgt_val = tgt_map[path]

        if src_val.strip() and not tgt_val.strip():
            issues.append(
                QAIssue(
                    severity="ERROR",
                    code="empty_translation",
                    path=path,
                    message="Target translation is empty.",
                    source=src_val,
                    target=tgt_val,
                )
            )
            continue

        if (
            src_val.strip()
            and tgt_val.strip() == src_val.strip()
            and len(src_val.strip()) >= 4
            and not SKIP_UNTRANSLATED_RE.match(src_val.strip())
        ):
            issues.append(
                QAIssue(
                    severity="WARN",
                    code="untranslated",
                    path=path,
                    message="Target string is identical to source.",
                    source=src_val,
                    target=tgt_val,
                )
            )

        src_tokens = extract_tokens(src_val)
        tgt_tokens = extract_tokens(tgt_val)
        if not check_newlines:
            src_tokens.pop("\n", None)
            tgt_tokens.pop("\n", None)

        if src_tokens != tgt_tokens:
            missing = list((src_tokens - tgt_tokens).elements())
            added = list((tgt_tokens - src_tokens).elements())
            parts: list[str] = []
            if missing:
                parts.append(f"missing {missing}")
            if added:
                parts.append(f"unexpected {added}")
            issues.append(
                QAIssue(
                    severity="ERROR",
                    code="placeholder_mismatch",
                    path=path,
                    message=f"Placeholder/tag mismatch: {', '.join(parts)}.",
                    source=src_val,
                    target=tgt_val,
                )
            )

        if len(src_val) >= min_len and max_ratio > 0:
            ratio = len(tgt_val) / len(src_val)
            if ratio > max_ratio:
                issues.append(
                    QAIssue(
                        severity="WARN",
                        code="length_expansion",
                        path=path,
                        message=(
                            f"Target is {ratio:.2f}x longer than source "
                            f"({len(tgt_val)} vs {len(src_val)} chars; limit {max_ratio:.2f}x)."
                        ),
                        source=src_val,
                        target=tgt_val,
                    )
                )

    for path, tgt_val in tgt_map.items():
        if path not in src_map:
            issues.append(
                QAIssue(
                    severity="WARN",
                    code="extra_key",
                    path=path,
                    message="Key exists in target but not in source.",
                    target=tgt_val,
                )
            )

    return issues


def match_similar_lines(
    removed: list[str],
    added: list[str],
    similarity: float = 0.6,
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Pair modified lines inside keyless string arrays using difflib."""
    pairs: list[tuple[str, str]] = []
    rem_left = list(removed)
    add_left = list(added)

    for old_line in list(rem_left):
        best_match: str | None = None
        best_score = 0.0
        for new_line in add_left:
            score = difflib.SequenceMatcher(None, old_line, new_line).ratio()
            if score > best_score:
                best_match, best_score = new_line, score
        if best_match is not None and best_score >= similarity:
            pairs.append((old_line, best_match))
            rem_left.remove(old_line)
            add_left.remove(best_match)

    return pairs, rem_left, add_left


def run_diff(
    old_source: Any,
    new_source: Any,
    translation_data: Any | None = None,
    similarity: float = 0.6,
) -> list[DiffEntry]:
    """Compare old vs new source JSON and attach current translations when available."""
    old_nodes = collect_diff_nodes(old_source)
    new_nodes = collect_diff_nodes(new_source)
    tr_nodes = collect_diff_nodes(translation_data) if translation_data is not None else {}

    entries: list[DiffEntry] = []
    all_paths = list(new_nodes.keys()) + [p for p in old_nodes if p not in new_nodes]

    for path in all_paths:
        old_val = old_nodes.get(path)
        new_val = new_nodes.get(path)
        tr_val = tr_nodes.get(path)

        if isinstance(old_val, list) or isinstance(new_val, list):
            old_list = old_val if isinstance(old_val, list) else ([] if old_val is None else [old_val])
            new_list = new_val if isinstance(new_val, list) else ([] if new_val is None else [new_val])
            tr_list = tr_val if isinstance(tr_val, list) else []

            removed = [s for s in old_list if s not in new_list]
            added = [s for s in new_list if s not in old_list]
            pairs, rem_left, add_left = match_similar_lines(removed, added, similarity=similarity)

            def lookup_tr(src_line: str) -> str:
                if tr_list and src_line in old_list:
                    idx = old_list.index(src_line)
                    if idx < len(tr_list):
                        return tr_list[idx]
                return ""

            for old_line, new_line in pairs:
                entries.append(
                    DiffEntry(
                        kind="MODIFIED",
                        path=path,
                        old_source=old_line,
                        new_source=new_line,
                        current_translation=lookup_tr(old_line),
                    )
                )
            for new_line in add_left:
                entries.append(DiffEntry(kind="ADDED", path=path, new_source=new_line))
            for old_line in rem_left:
                entries.append(
                    DiffEntry(
                        kind="REMOVED",
                        path=path,
                        old_source=old_line,
                        current_translation=lookup_tr(old_line),
                    )
                )
            continue

        # Scalar string keys
        tr_str = tr_val if isinstance(tr_val, str) else ""
        if old_val is None and new_val is not None:
            entries.append(DiffEntry(kind="ADDED", path=path, new_source=new_val))
        elif new_val is None and old_val is not None:
            entries.append(
                DiffEntry(
                    kind="REMOVED",
                    path=path,
                    old_source=old_val,
                    current_translation=tr_str,
                )
            )
        elif old_val != new_val:
            entries.append(
                DiffEntry(
                    kind="MODIFIED",
                    path=path,
                    old_source=str(old_val),
                    new_source=str(new_val),
                    current_translation=tr_str,
                )
            )

    return entries


def _inline(text: str) -> str:
    return text.replace("\n", "\\n").replace("`", "'")


def format_qa_markdown(issues: list[QAIssue], source_name: str, target_name: str) -> str:
    errors = sum(1 for i in issues if i.severity == "ERROR")
    warns = sum(1 for i in issues if i.severity == "WARN")
    lines = [
        "# Localization QA Report",
        "",
        f"- **Source:** `{source_name}`",
        f"- **Target:** `{target_name}`",
        f"- **Summary:** {errors} error(s), {warns} warning(s)",
        "",
    ]
    if not issues:
        lines.append("No issues found.")
        return "\n".join(lines) + "\n"

    for issue in issues:
        lines.append(f"### [{issue.severity}] `{issue.code}` — `{issue.path}`")
        lines.append(f"- {issue.message}")
        if issue.source:
            lines.append(f"- **Source:** `{_inline(issue.source)}`")
        if issue.target:
            lines.append(f"- **Target:** `{_inline(issue.target)}`")
        lines.append("")

    return "\n".join(lines)


def write_qa_csv(issues: list[QAIssue], out_path: Path) -> None:
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["severity", "code", "path", "message", "source", "target"])
        for issue in issues:
            writer.writerow(
                [issue.severity, issue.code, issue.path, issue.message, issue.source, issue.target]
            )


def format_diff_markdown(entries: list[DiffEntry], old_name: str, new_name: str) -> str:
    added = sum(1 for e in entries if e.kind == "ADDED")
    modified = sum(1 for e in entries if e.kind == "MODIFIED")
    removed = sum(1 for e in entries if e.kind == "REMOVED")
    lines = [
        "# Localization Patch Diff Report",
        "",
        f"- **Old source:** `{old_name}`",
        f"- **New source:** `{new_name}`",
        f"- **Summary:** {added} added, {modified} modified, {removed} removed",
        "",
    ]
    if not entries:
        lines.append("No string changes detected.")
        return "\n".join(lines) + "\n"

    for entry in entries:
        lines.append(f"### [{entry.kind}] `{entry.path}`")
        if entry.old_source:
            lines.append(f"- **Old source:** `{_inline(entry.old_source)}`")
        if entry.new_source:
            lines.append(f"- **New source:** `{_inline(entry.new_source)}`")
        if entry.current_translation:
            lines.append(f"- **Current translation:** `{_inline(entry.current_translation)}`")
        lines.append("")

    return "\n".join(lines)


def write_diff_csv(entries: list[DiffEntry], out_path: Path) -> None:
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["kind", "path", "old_source", "new_source", "current_translation"])
        for entry in entries:
            writer.writerow(
                [entry.kind, entry.path, entry.old_source, entry.new_source, entry.current_translation]
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loc-json-qa",
        description="JSON localization QA and patch diff CLI tool for games and apps.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    qa_p = sub.add_parser("qa", help="Run LQA checks on a target JSON against a source JSON.")
    qa_p.add_argument("source", type=Path, help="Path to source JSON (e.g. en.json)")
    qa_p.add_argument("target", type=Path, help="Path to translated JSON (e.g. ru.json)")
    qa_p.add_argument(
        "--max-ratio",
        type=float,
        default=1.8,
        help="Warn if target/source length ratio exceeds this value (default: 1.8; 0 disables).",
    )
    qa_p.add_argument(
        "--min-len",
        type=int,
        default=8,
        help="Minimum source length in chars for length_expansion check (default: 8).",
    )
    qa_p.add_argument(
        "--ignore-newlines",
        action="store_true",
        help="Do not treat line-break count differences as placeholder errors.",
    )
    qa_p.add_argument(
        "--strict",
        action="store_true",
        help="Return exit code 1 on warnings as well as errors.",
    )
    qa_p.add_argument(
        "--out",
        type=Path,
        help="Optional output report path (.md, .txt, or .csv).",
    )

    diff_p = sub.add_parser("diff", help="Diff old and new source JSON across patches.")
    diff_p.add_argument("old_source", type=Path, help="Path to previous source JSON")
    diff_p.add_argument("new_source", type=Path, help="Path to updated source JSON")
    diff_p.add_argument(
        "-t",
        "--translation",
        type=Path,
        help="Optional current translation JSON to show alongside modified/removed strings.",
    )
    diff_p.add_argument(
        "--similarity",
        type=float,
        default=0.6,
        help="Fuzzy match threshold (0..1) for keyless string arrays (default: 0.6).",
    )
    diff_p.add_argument(
        "--out",
        type=Path,
        help="Optional output report path (.md, .txt, or .csv).",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "qa":
        source_data = load_json(args.source)
        target_data = load_json(args.target)
        issues = run_qa(
            source_data,
            target_data,
            max_ratio=args.max_ratio,
            min_len=args.min_len,
            check_newlines=not args.ignore_newlines,
        )
        errors = sum(1 for i in issues if i.severity == "ERROR")
        warns = sum(1 for i in issues if i.severity == "WARN")
        report_md = format_qa_markdown(issues, args.source.name, args.target.name)

        if args.out:
            if args.out.suffix.lower() == ".csv":
                write_qa_csv(issues, args.out)
            else:
                args.out.write_text(report_md, encoding="utf-8")
            print(f"QA complete: {errors} error(s), {warns} warning(s). Saved to {args.out}")
        else:
            print(report_md, end="")

        if errors > 0 or (args.strict and warns > 0):
            return 1
        return 0

    if args.command == "diff":
        old_data = load_json(args.old_source)
        new_data = load_json(args.new_source)
        tr_data = load_json(args.translation) if args.translation else None
        entries = run_diff(old_data, new_data, tr_data, similarity=args.similarity)

        added = sum(1 for e in entries if e.kind == "ADDED")
        modified = sum(1 for e in entries if e.kind == "MODIFIED")
        removed = sum(1 for e in entries if e.kind == "REMOVED")
        report_md = format_diff_markdown(entries, args.old_source.name, args.new_source.name)

        if args.out:
            if args.out.suffix.lower() == ".csv":
                write_diff_csv(entries, args.out)
            else:
                args.out.write_text(report_md, encoding="utf-8")
            print(
                f"Diff complete: {added} added, {modified} modified, {removed} removed. "
                f"Saved to {args.out}"
            )
        else:
            print(report_md, end="")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
