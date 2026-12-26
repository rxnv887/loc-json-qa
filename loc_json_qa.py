#!/usr/bin/env python3
"""loc-json-qa v1.3.1: Lightweight CLI for localization QA, patch diffing, MTPE linting, glossary extraction, and billing stats.

Zero external dependencies (Python 3.9+ standard library only).

Subcommands:
  qa        Check translated JSON, CSV, HTML, Markdown, TXT files (or whole directories) against
            their source: missing/extra keys, empty or untranslated strings, broken placeholders/tags,
            unbalanced markup, URL mismatches, glossary drift, and UI length expansion.
  diff      Compare old and new source JSON/CSV files across patches (with optional current
            translation lookup and difflib fuzzy matching for keyless JSON string arrays).
  lint      Scan RU .txt/.md/.html/.json/.csv drafts for 26 AI-generated clichés & EN calques,
            Latin/Cyrillic homoglyphs, repeated words, typography glitches, and unbalanced tags.
  glossary  Extract recurring capitalized/domain terms from JSON/CSV sources into a starter
            glossary table (.csv, .json, .md, or standalone interactive .html report).
  stats     Compute billable localization volume (strings, words, clean chars excluding tags &
            placeholders, length histogram) and instant quote estimates across files or folders.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import html as html_mod
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

__version__ = "1.3.1"

PLACEHOLDER_PATTERNS = [
    re.compile(r"\{[^{}\s]+(?::[^{}\s]+)?\}"),  # {0}, {name}, {count:d}
    re.compile(r"%(?:\([^)]+\))?[-+#0 ]*\d*(?:\.\d+)?[diouxXeEfFgGcrs%]"),  # %s, %d, %.1f
    re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s+[^<>]*|=[^>\s]+)?\s*/?>"),  # <color=#fff>, <a href="...">, </b>
    re.compile(r"\n"),  # explicit line breaks
]

SKIP_UNTRANSLATED_RE = re.compile(r"^[\d\s\W_vV.%+-]+$")
URL_RE = re.compile(r"https?://[^\s)\"'<>]+")
MD_LINK_RE = re.compile(r"\[[^\]]+\]\((https?://[^)\s]+)\)")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

# Common paired inline markup tags used in game UIs, Telegram HTML, and web localization.
PAIRED_TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9_-]*)(?:[^>]*)?>")
VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr", "area", "base", "col", "embed", "source"}
TRACKED_PAIRED_TAGS = {"color", "b", "i", "u", "s", "a", "strong", "em", "code", "span", "size"}

# Deterministic RU AI-slop, bureaucratic clichés, and EN-to-RU calques (code, label, regex).
AI_CLICHE_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("ai_cliche", "«в современном мире»", re.compile(r"\bв\s+современн\w+\s+мир\w*\b", re.I)),
    ("ai_cliche", "«в быстро меняющемся мире»", re.compile(r"\bв\s+быстро\s+меняющ\w+\s+мир\w*\b", re.I)),
    ("ai_cliche", "«в эпоху ... технологий»", re.compile(r"\bв\s+эпох\w+\s+\w+\s+технолог\w*\b", re.I)),
    ("ai_cliche", "«важно отметить»", re.compile(r"\bважно\s+(?:отметить|подчеркнуть|понимать)\b", re.I)),
    ("ai_cliche", "«следует отметить/подчеркнуть»", re.compile(r"\bследует\s+(?:отметить|подчеркнуть|учитывать)\b", re.I)),
    ("ai_cliche", "«не стоит забывать»", re.compile(r"\bне\s+стоит\s+забывать\b", re.I)),
    ("ai_cliche", "«давайте разберёмся»", re.compile(r"\bдавайте\s+(?:разбер[её]мся|рассмотрим|поговорим)\b", re.I)),
    ("ai_cliche", "«является ключевым / играет ключевую роль»", re.compile(r"\b(?:является\s+ключев\w+|играет\s+ключев\w+\s+роль)\b", re.I)),
    ("ai_cliche", "«погрузитесь в / окунитесь в»", re.compile(r"\b(?:погрузитесь|окунитесь)\s+в\b", re.I)),
    ("ai_cliche", "«откройте для себя»", re.compile(r"\bоткройте\s+для\s+себя\b", re.I)),
    ("ai_cliche", "«на сегодняшний день»", re.compile(r"\bна\s+сегодняшн\w+\s+день\b", re.I)),
    ("ai_cliche", "«на данный момент времени»", re.compile(r"\bна\s+данн\w+\s+момент\s+времени\b", re.I)),
    ("ai_cliche", "«подводя итог / в заключение»", re.compile(r"\b(?:подводя\s+итог\w*|в\s+заключение\s+(?:стоит|можно|хочется))\b", re.I)),
    ("ai_cliche", "«широкий спектр»", re.compile(r"\bширок\w+\s+спектр\w*\b", re.I)),
    ("ai_cliche", "«уникальная возможность»", re.compile(r"\bуникальн\w+\s+возможност\w*\b", re.I)),
    ("ai_cliche", "«индивидуальный подход»", re.compile(r"\bиндивидуальн\w+\s+подход\w*\b", re.I)),
    ("ai_cliche", "«не просто ..., а ...»", re.compile(r"\bэто\s+не\s+просто\s+[^.!?\n]{2,50},\s*а\b", re.I)),
    ("ai_cliche", "«вывести на новый уровень»", re.compile(r"\bвыв(?:ест|ед|од)\w*\s+[^.!?\n]{0,30}на\s+нов\w+\s+уровен\w*\b", re.I)),
    ("ai_cliche", "«бесшовный опыт / интеграция»", re.compile(r"\bбесшовн\w+\s+(?:опыт\w*|интеграц\w+|взаимодейств\w+)\b", re.I)),
    ("ai_cliche", "«незаменимый инструмент»", re.compile(r"\bнезаменим\w+\s+инструмент\w*\b", re.I)),
    ("ai_cliche", "«комплексное решение»", re.compile(r"\bкомплексн\w+\s+решен\w+\b", re.I)),
    ("ai_cliche", "«в конечном счёте / в конце дня»", re.compile(r"\b(?:в\s+конечн\w+\s+сч[её]те|в\s+конце\s+дня)\b", re.I)),
    ("ai_cliche", "«кардинально меняет / революционизирует»", re.compile(r"\b(?:кардинально\s+меняет|революционизиру\w+)\b", re.I)),
    ("ai_cliche", "«открывает новые горизонты / двери»", re.compile(r"\bоткр(?:ыва|о)\w*\s+(?:нов\w+\s+горизонт\w*|двер\w+\s+в)\b", re.I)),
    ("ai_cliche", "«осуществлять + существительное» (канцеляризм)", re.compile(r"\bосуществл\w+\s+(?:поддержк\w+|контрол\w+|проверк\w+|редактур\w+|перевод\w*|доставк\w+)\b", re.I)),
    ("ai_cliche", "«в рамках данного» (канцеляризм)", re.compile(r"\bв\s+рамках\s+данн\w+\b", re.I)),
]

DOUBLE_SPACE_RE = re.compile(r"[^\n ] {2,}[^\n ]")
SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+[,.;:!?](?:\s|$)")
REPEATED_WORD_RE = re.compile(r"\b([A-Za-zА-Яа-яЁё]+)\s+\1\b", re.I)
ALPHA_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+")
HAS_LATIN_RE = re.compile(r"[A-Za-z]")
HAS_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")

# Glossary term extraction patterns (multi-word Title Case, mid-sentence proper terms, uppercase acronyms).
MULTI_TITLE_TERM_RE = re.compile(r"\b([A-Z][a-z]{1,20}(?:\s+[A-Z][a-z]{1,20}){1,2})\b")
MID_SENTENCE_CAP_RE = re.compile(r"(?<=[a-z0-9,:;]\s)([A-Z][a-z]{2,20})\b")
ACRONYM_TERM_RE = re.compile(r"\b([A-Z]{2,6})\b")

GLOSSARY_STOPWORDS = {
    "The", "This", "That", "These", "Those", "There", "Here", "When", "Where", "What", "Which",
    "While", "With", "Without", "From", "Into", "Your", "You", "They", "Their", "Will", "Would",
    "Could", "Should", "Have", "Has", "Had", "Are", "Was", "Were", "Not", "And", "But", "For",
    "Click", "Press", "Select", "Open", "Close", "Save", "Load", "Back", "Next", "Yes", "No",
    "Use", "Another", "Take", "Check", "Find", "Get", "Make", "Show", "Hide", "Add", "Set",
    "Run", "Start", "Stop", "Keep", "Put", "Read", "Write", "Delete", "Enter", "Exit", "New",
    "Old", "All", "Some", "Each", "Every", "Any", "One", "Two", "Three", "First", "Last",
    "Only", "Just", "Still", "Even", "Also", "Then", "Now", "After", "Before", "Under", "Over",
    "OK", "ID", "EN", "RU", "US", "UK", "IT", "PC", "UI", "AI", "QA",
}

SUPPORTED_QA_EXTS = {".json", ".csv", ".html", ".htm", ".md", ".txt"}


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


@dataclass
class GlossaryCandidate:
    term: str
    count: int
    sample_keys: list[str]
    sample_source: str = ""
    sample_target: str = ""


@dataclass
class VolumeStats:
    files: int
    strings: int
    non_empty_strings: int
    words: int
    raw_chars: int
    clean_chars_with_spaces: int
    clean_chars_no_spaces: int
    placeholders_and_tags: int
    avg_clean_len: float
    max_clean_len: int
    buckets: dict[str, int]
    quote_amount: float | None = None
    quote_unit: str = ""
    currency: str = "RUB"


class _HTMLBlockExtractor(HTMLParser):
    """Extract visible text blocks and hrefs from HTML without external dependencies."""

    BLOCK_TAGS = {
        "h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "td", "th", "dt", "dd",
        "button", "label", "title", "figcaption", "blockquote", "summary",
    }
    SKIP_TAGS = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._current_tag: str | None = None
        self._buf: list[str] = []
        self._tag_counts: Counter[str] = Counter()
        self.blocks: dict[str, str] = {}

    def _flush(self) -> None:
        if self._current_tag is None:
            self._buf.clear()
            return
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            self._tag_counts[self._current_tag] += 1
            key = f"{self._current_tag}#{self._tag_counts[self._current_tag]}"
            self.blocks[key] = text
        self._buf.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t in self.BLOCK_TAGS:
            self._flush()
            self._current_tag = t
        elif t == "a":
            href = dict(attrs).get("href")
            if href and href.startswith(("http://", "https://")):
                self._buf.append(f" [{href}] ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t == self._current_tag:
            self._flush()
            self._current_tag = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._current_tag is not None:
            self._buf.append(data)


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


def _detect_csv_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        return ","


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)

    if not raw.strip():
        return [], []

    delim = _detect_csv_delimiter(raw[:4096])
    reader = csv.DictReader(raw.splitlines(), delimiter=delim)
    fieldnames = [h.strip() for h in (reader.fieldnames or []) if h is not None]
    rows: list[dict[str, str]] = []
    for row in reader:
        cleaned = {(k.strip() if k else ""): (v if v is not None else "") for k, v in row.items()}
        rows.append(cleaned)
    return fieldnames, rows


def _pick_column(headers: list[str], explicit: str | None, candidates: tuple[str, ...], fallback_idx: int) -> str:
    if explicit:
        if explicit not in headers:
            print(f"Error: column '{explicit}' not found. Available columns: {headers}", file=sys.stderr)
            sys.exit(2)
        return explicit
    lower_map = {h.lower(): h for h in headers}
    for cand in candidates:
        if cand in lower_map:
            return lower_map[cand]
    if 0 <= fallback_idx < len(headers):
        return headers[fallback_idx]
    print(f"Error: could not determine CSV column from headers: {headers}", file=sys.stderr)
    sys.exit(2)


def load_csv_map(path: Path, key_col: str | None = None, val_col: str | None = None) -> dict[str, str]:
    """Load a key -> value string mapping from a CSV localization table."""
    headers, rows = _read_csv_rows(path)
    if not headers:
        return {}
    k_col = _pick_column(headers, key_col, ("key", "id", "path", "string_id", "name"), 0)
    v_col = _pick_column(headers, val_col, ("value", "text", "string", "translation", "target", "ru", "en", "source"), 1)
    result: dict[str, str] = {}
    for idx, row in enumerate(rows, start=2):
        key = row.get(k_col, "").strip() or f"row:{idx}"
        result[key] = row.get(v_col, "")
    return result


def load_bilingual_csv(
    path: Path,
    key_col: str | None = None,
    src_col: str | None = None,
    tgt_col: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load source and target string maps from a single bilingual CSV table."""
    headers, rows = _read_csv_rows(path)
    if not headers:
        return {}, {}
    if len(headers) < 2:
        print(f"Error: bilingual CSV {path} must have at least 2 columns.", file=sys.stderr)
        sys.exit(2)

    if len(headers) == 2 and not key_col:
        s_col = _pick_column(headers, src_col, ("source", "en", "original", "english", "src"), 0)
        t_col = _pick_column(headers, tgt_col, ("target", "ru", "translation", "tgt"), 1)
        src_map: dict[str, str] = {}
        tgt_map: dict[str, str] = {}
        for idx, row in enumerate(rows, start=2):
            key = f"row:{idx}"
            src_map[key] = row.get(s_col, "")
            tgt_map[key] = row.get(t_col, "")
        return src_map, tgt_map

    k_col = _pick_column(headers, key_col, ("key", "id", "path", "string_id", "name"), 0)
    s_col = _pick_column(headers, src_col, ("source", "en", "original", "english", "src"), 1)
    t_col = _pick_column(headers, tgt_col, ("target", "ru", "translation", "tgt"), 2)
    src_map = {}
    tgt_map = {}
    for idx, row in enumerate(rows, start=2):
        key = row.get(k_col, "").strip() or f"row:{idx}"
        src_map[key] = row.get(s_col, "")
        tgt_map[key] = row.get(t_col, "")
    return src_map, tgt_map


def load_html_blocks(path: Path) -> dict[str, str]:
    """Extract visible text blocks from an HTML file keyed by tag#index."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)
    parser = _HTMLBlockExtractor()
    parser.feed(raw)
    parser.close()
    return parser.blocks


def load_markdown_blocks(path: Path) -> dict[str, str]:
    """Extract Markdown headings, list items, and paragraphs while skipping fenced code blocks."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)

    blocks: dict[str, str] = {}
    in_fence = False
    para_lines: list[str] = []
    block_idx = 0

    def flush_para() -> None:
        nonlocal block_idx
        if para_lines:
            block_idx += 1
            blocks[f"block#{block_idx}"] = " ".join(para_lines).strip()
            para_lines.clear()

    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush_para()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped:
            flush_para()
            continue
        if stripped.startswith("#") or re.match(r"^[-*+]\s+", stripped) or re.match(r"^\d+\.\s+", stripped):
            flush_para()
            block_idx += 1
            blocks[f"block#{block_idx}"] = stripped
            continue
        para_lines.append(stripped)
    flush_para()
    return blocks


def load_text_lines(path: Path) -> dict[str, str]:
    """Load non-empty lines from a plain text file keyed by line:N."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)
    return {f"line:{idx}": line for idx, line in enumerate(raw.splitlines(), start=1) if line.strip()}


def load_glossary(path: Path) -> dict[str, list[str]]:
    """Load a glossary from JSON ({term: target | [targets]}) or CSV (source,target with '|' variants)."""
    if path.suffix.lower() == ".json":
        raw = load_json(path)
        if not isinstance(raw, dict):
            print(f"Error: glossary JSON {path} must be an object.", file=sys.stderr)
            sys.exit(2)
        glossary: dict[str, list[str]] = {}
        for k, v in raw.items():
            term = str(k).strip()
            if not term:
                continue
            if isinstance(v, list):
                variants = [str(item).strip() for item in v if str(item).strip()]
            else:
                variants = [part.strip() for part in str(v).split("|") if part.strip()]
            if variants:
                glossary[term] = variants
        return glossary

    headers, rows = _read_csv_rows(path)
    if not headers:
        return {}
    s_col = _pick_column(headers, None, ("source", "en", "term", "original", "src"), 0)
    t_col = _pick_column(headers, None, ("target", "ru", "translation", "allowed", "tgt"), 1)
    glossary = {}
    for row in rows:
        term = row.get(s_col, "").strip()
        raw_t = row.get(t_col, "").strip()
        if not term or not raw_t:
            continue
        variants = [part.strip() for part in raw_t.split("|") if part.strip()]
        if variants:
            glossary[term] = variants
    return glossary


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


def extract_urls(text: str) -> Counter[str]:
    """Extract HTTP/HTTPS URLs to verify link preservation in HTML/Markdown/UI strings."""
    return Counter(URL_RE.findall(text))


def find_unbalanced_tags(text: str, allow_unclosed_tags: bool = False) -> list[str]:
    """Check whether tracked paired inline markup tags (<color>, <b>, <a>, etc.) are balanced.

    When allow_unclosed_tags is True (rich-text engine mode), unclosed tags that run
    to end-of-string are allowed, while unexpected/overlapping closing tags are still flagged.
    """
    stack: list[str] = []
    problems: list[str] = []
    for match in PAIRED_TAG_RE.finditer(text):
        full = match.group(0)
        is_close = bool(match.group(1))
        tag = match.group(2).lower()
        if tag in VOID_TAGS or full.endswith("/>") or tag not in TRACKED_PAIRED_TAGS:
            continue
        if not is_close:
            stack.append(tag)
        else:
            if stack and stack[-1] == tag:
                stack.pop()
            elif tag in stack:
                problems.append(f"overlapping closing </{tag}>")
                stack.remove(tag)
            else:
                problems.append(f"unexpected closing </{tag}>")
    if not allow_unclosed_tags:
        for unclosed in stack:
            problems.append(f"unclosed <{unclosed}>")
    return problems


def find_mixed_script_words(text: str) -> list[str]:
    """Detect words mixing Latin and Cyrillic letters (homoglyph / OCR / AI copy-paste bugs)."""
    cleaned = PAIRED_TAG_RE.sub(" ", text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)
    bad: list[str] = []
    for word in ALPHA_WORD_RE.findall(cleaned):
        if HAS_LATIN_RE.search(word) and HAS_CYRILLIC_RE.search(word):
            bad.append(word)
    return bad


def run_qa(
    source_data: Any,
    target_data: Any,
    max_ratio: float = 1.8,
    min_len: int = 8,
    check_newlines: bool = True,
    glossary: dict[str, list[str]] | None = None,
    check_urls: bool = True,
    allow_unclosed_tags: bool = False,
) -> list[QAIssue]:
    """Compare source and target localization mappings/JSON and return QA issues."""
    src_map = flatten_strings(source_data)
    tgt_map = flatten_strings(target_data)
    issues: list[QAIssue] = []

    compiled_glossary: list[tuple[str, re.Pattern[str], list[str]]] = []
    if glossary:
        for term, variants in glossary.items():
            pat = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.I)
            compiled_glossary.append((term, pat, variants))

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

        unbalanced = find_unbalanced_tags(tgt_val, allow_unclosed_tags=allow_unclosed_tags)
        if unbalanced:
            issues.append(
                QAIssue(
                    severity="ERROR",
                    code="unbalanced_tag",
                    path=path,
                    message=f"Unbalanced inline markup tag(s): {', '.join(unbalanced)}.",
                    source=src_val,
                    target=tgt_val,
                )
            )

        if check_urls:
            src_urls = extract_urls(src_val)
            tgt_urls = extract_urls(tgt_val)
            if src_urls != tgt_urls:
                missing_u = list((src_urls - tgt_urls).elements())
                added_u = list((tgt_urls - src_urls).elements())
                u_parts: list[str] = []
                if missing_u:
                    u_parts.append(f"missing {missing_u}")
                if added_u:
                    u_parts.append(f"unexpected {added_u}")
                issues.append(
                    QAIssue(
                        severity="ERROR",
                        code="url_mismatch",
                        path=path,
                        message=f"URL mismatch: {', '.join(u_parts)}.",
                        source=src_val,
                        target=tgt_val,
                    )
                )

        if compiled_glossary:
            tgt_lower = tgt_val.lower()
            for term, pat, variants in compiled_glossary:
                if pat.search(src_val):
                    if not any(v.lower() in tgt_lower for v in variants):
                        issues.append(
                            QAIssue(
                                severity="WARN",
                                code="glossary_mismatch",
                                path=path,
                                message=(
                                    f"Glossary term '{term}' found in source, "
                                    f"expected one of {variants} in target."
                                ),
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


def run_directory_qa(
    src_dir: Path,
    tgt_dir: Path,
    max_ratio: float = 1.8,
    min_len: int = 8,
    check_newlines: bool = True,
    glossary: dict[str, list[str]] | None = None,
    key_col: str | None = None,
    src_col: str | None = None,
    tgt_col: str | None = None,
    check_urls: bool = True,
    allow_unclosed_tags: bool = False,
) -> list[QAIssue]:
    """Batch-run QA across matching supported files in two directories."""
    issues: list[QAIssue] = []
    src_files = sorted(
        p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_QA_EXTS
    )
    for src_file in src_files:
        rel = src_file.relative_to(src_dir)
        tgt_file = tgt_dir / rel
        if not tgt_file.exists():
            issues.append(
                QAIssue(
                    severity="ERROR",
                    code="missing_file",
                    path=str(rel),
                    message="Source file has no matching target file in target directory.",
                )
            )
            continue
        s_data = _load_qa_file(src_file, key_col=key_col, val_col=src_col)
        t_data = _load_qa_file(tgt_file, key_col=key_col, val_col=tgt_col)
        file_issues = run_qa(
            s_data,
            t_data,
            max_ratio=max_ratio,
            min_len=min_len,
            check_newlines=check_newlines,
            glossary=glossary,
            check_urls=check_urls,
            allow_unclosed_tags=allow_unclosed_tags,
        )
        for item in file_issues:
            item.path = f"{rel}::{item.path}"
            issues.append(item)
    return issues


def run_lint(
    items: dict[str, str],
    check_ai: bool = True,
    check_typo: bool = True,
    check_tags: bool = True,
    check_homoglyphs: bool = True,
    allow_unclosed_tags: bool = False,
) -> list[QAIssue]:
    """Run RU MTPE / AI-slop, homoglyph, typography, and inline-tag checks on a map of strings."""
    issues: list[QAIssue] = []
    for path, text in items.items():
        if not text.strip():
            continue

        if check_ai:
            for code, label, pattern in AI_CLICHE_RULES:
                match = pattern.search(text)
                if match:
                    issues.append(
                        QAIssue(
                            severity="WARN",
                            code=code,
                            path=path,
                            message=f"AI/bureaucratic cliché detected ({label}): '{match.group(0)}'.",
                            target=text.strip(),
                        )
                    )

        if check_typo:
            if DOUBLE_SPACE_RE.search(text):
                issues.append(
                    QAIssue(
                        severity="WARN",
                        code="double_space",
                        path=path,
                        message="Multiple consecutive spaces detected.",
                        target=text.strip(),
                    )
                )
            sp_match = SPACE_BEFORE_PUNCT_RE.search(text)
            if sp_match:
                issues.append(
                    QAIssue(
                        severity="WARN",
                        code="space_before_punct",
                        path=path,
                        message=f"Stray space before punctuation: '{sp_match.group(0).strip()}'.",
                        target=text.strip(),
                    )
                )
            rep = REPEATED_WORD_RE.search(text)
            if rep:
                issues.append(
                    QAIssue(
                        severity="WARN",
                        code="repeated_word",
                        path=path,
                        message=f"Repeated consecutive word: '{rep.group(0)}'.",
                        target=text.strip(),
                    )
                )

        if check_homoglyphs:
            mixed = find_mixed_script_words(text)
            if mixed:
                issues.append(
                    QAIssue(
                        severity="ERROR",
                        code="mixed_script",
                        path=path,
                        message=f"Mixed Latin/Cyrillic homoglyph word(s): {', '.join(mixed[:5])}.",
                        target=text.strip(),
                    )
                )

        if check_tags:
            unbalanced = find_unbalanced_tags(text, allow_unclosed_tags=allow_unclosed_tags)
            if unbalanced:
                issues.append(
                    QAIssue(
                        severity="ERROR",
                        code="unbalanced_tag",
                        path=path,
                        message=f"Unbalanced inline markup tag(s): {', '.join(unbalanced)}.",
                        target=text.strip(),
                    )
                )

    return issues


def extract_glossary_candidates(
    source_data: Any,
    target_data: Any | None = None,
    min_count: int = 2,
    limit: int = 100,
) -> list[GlossaryCandidate]:
    """Extract recurring domain terms (Title Case phrases, proper nouns, acronyms) for glossary building."""
    src_map = flatten_strings(source_data)
    tgt_map = flatten_strings(target_data) if target_data is not None else {}

    counts: Counter[str] = Counter()
    term_keys: dict[str, list[str]] = defaultdict(list)

    for key, text in src_map.items():
        cleaned = PAIRED_TAG_RE.sub(" ", text)
        cleaned = URL_RE.sub(" ", cleaned)
        seen_in_key: set[str] = set()

        for pat in (MULTI_TITLE_TERM_RE, MID_SENTENCE_CAP_RE, ACRONYM_TERM_RE):
            for match in pat.findall(cleaned):
                parts = match.strip().split()
                while parts and parts[0] in GLOSSARY_STOPWORDS:
                    parts.pop(0)
                while parts and parts[-1] in GLOSSARY_STOPWORDS:
                    parts.pop()
                if not parts:
                    continue
                term = " ".join(parts)
                if len(term) < 2 or term in GLOSSARY_STOPWORDS:
                    continue
                counts[term] += 1
                if term not in seen_in_key and len(term_keys[term]) < 5:
                    term_keys[term].append(key)
                    seen_in_key.add(term)

    candidates: list[GlossaryCandidate] = []
    for term, cnt in counts.most_common():
        if cnt < min_count:
            continue
        keys = term_keys[term]
        first_key = keys[0] if keys else ""
        candidates.append(
            GlossaryCandidate(
                term=term,
                count=cnt,
                sample_keys=keys,
                sample_source=src_map.get(first_key, "")[:160],
                sample_target=tgt_map.get(first_key, "")[:160],
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


def strip_markup_for_billing(text: str) -> str:
    """Strip inline markup tags and format placeholders to measure true billable text length."""
    cleaned = text
    for pat in PLACEHOLDER_PATTERNS[:3]:
        cleaned = pat.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def compute_volume_stats(
    data: Any,
    files_count: int = 1,
    rate_1k: float | None = None,
    rate_word: float | None = None,
    currency: str = "RUB",
) -> VolumeStats:
    """Compute billable localization statistics and optional cost quote."""
    flat = flatten_strings(data)
    non_empty = 0
    words = 0
    raw_chars = 0
    clean_sp = 0
    clean_nosp = 0
    tokens_total = 0
    max_len = 0
    buckets = {"<=20": 0, "21-80": 0, "81-200": 0, ">200": 0}

    for text in flat.values():
        raw_chars += len(text)
        tokens_total += sum(extract_tokens(text).values())
        clean = strip_markup_for_billing(text)
        if not clean:
            continue
        non_empty += 1
        words += len(clean.split())
        clen = len(clean)
        clean_sp += clen
        clean_nosp += len(re.sub(r"\s+", "", clean))
        if clen > max_len:
            max_len = clen
        if clen <= 20:
            buckets["<=20"] += 1
        elif clen <= 80:
            buckets["21-80"] += 1
        elif clen <= 200:
            buckets["81-200"] += 1
        else:
            buckets[">200"] += 1

    avg_len = round(clean_sp / non_empty, 1) if non_empty else 0.0
    quote_amount: float | None = None
    quote_unit = ""
    if rate_word is not None:
        quote_amount = round(words * rate_word, 2)
        quote_unit = f"{rate_word:g} {currency}/word"
    elif rate_1k is not None:
        quote_amount = round((clean_sp / 1000.0) * rate_1k, 2)
        quote_unit = f"{rate_1k:g} {currency}/1k chars"

    return VolumeStats(
        files=files_count,
        strings=len(flat),
        non_empty_strings=non_empty,
        words=words,
        raw_chars=raw_chars,
        clean_chars_with_spaces=clean_sp,
        clean_chars_no_spaces=clean_nosp,
        placeholders_and_tags=tokens_total,
        avg_clean_len=avg_len,
        max_clean_len=max_len,
        buckets=buckets,
        quote_amount=quote_amount,
        quote_unit=quote_unit,
        currency=currency,
    )


def format_stats_markdown(stats: VolumeStats, target_name: str) -> str:
    lines = [
        "# Localization Volume & Billing Stats",
        "",
        f"- **Target:** `{target_name}` ({stats.files} file(s))",
        f"- **Strings:** {stats.strings:,} total ({stats.non_empty_strings:,} non-empty)",
        f"- **Billable words:** {stats.words:,}",
        f"- **Billable chars (with spaces, tags/placeholders excluded):** {stats.clean_chars_with_spaces:,}",
        f"- **Billable chars (without spaces):** {stats.clean_chars_no_spaces:,}",
        f"- **Raw chars (incl. markup):** {stats.raw_chars:,} | **Placeholders/tags/newlines:** {stats.placeholders_and_tags:,}",
        f"- **String length:** avg {stats.avg_clean_len} chars, max {stats.max_clean_len} chars",
        f"- **Length distribution:** `<=20`: {stats.buckets['<=20']}, `21-80`: {stats.buckets['21-80']}, `81-200`: {stats.buckets['81-200']}, `>200`: {stats.buckets['>200']}",
    ]
    if stats.quote_amount is not None:
        lines.append(f"- **Estimated quote:** **{stats.quote_amount:,.2f} {stats.currency}** (at {stats.quote_unit})")
    return "\n".join(lines) + "\n"


def load_html_lint_blocks(path: Path) -> dict[str, str]:
    """Extract visible HTML text blocks for linting while skipping <script>/<style> and preserving inline tags."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(2)
    cleaned = re.sub(r"<(script|style|noscript|svg)\b[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    cleaned = re.sub(r"<!--.*?-->", " ", cleaned, flags=re.S)
    blocks: dict[str, str] = {}
    block_pat = re.compile(
        r"<(h[1-6]|p|li|td|th|dt|dd|button|label|title|figcaption|blockquote|summary)\b[^>]*>(.*?)</\1>",
        re.I | re.S,
    )
    counts: Counter[str] = Counter()
    for m in block_pat.finditer(cleaned):
        tag = m.group(1).lower()
        inner = re.sub(r"[ \t]*[\r\n\t]+[ \t]*", " ", m.group(2)).strip()
        if inner:
            counts[tag] += 1
            blocks[f"{tag}#{counts[tag]}"] = inner
    if not blocks:
        # Fallback for HTML fragments without block wrappers
        collapsed = re.sub(r"[ \t]*[\r\n\t]+[ \t]*", " ", cleaned).strip()
        if collapsed:
            blocks["html#1"] = collapsed
    return blocks


def load_lint_items(path: Path, key_col: str | None = None, val_col: str | None = None) -> dict[str, str]:
    """Load strings for linting from .json, .csv, .md (skipping code fences), .html (skipping script/style), or .txt."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        return flatten_strings(load_json(path))
    if suffix == ".csv":
        return load_csv_map(path, key_col=key_col, val_col=val_col)
    if suffix == ".md":
        return load_markdown_blocks(path)
    if suffix in {".html", ".htm"}:
        return load_html_lint_blocks(path)
    return load_text_lines(path)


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
    """Compare old vs new source JSON/CSV and attach current translations when available."""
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


def format_qa_markdown(
    issues: list[QAIssue],
    source_name: str,
    target_name: str,
    title: str = "Localization QA Report",
) -> str:
    errors = sum(1 for i in issues if i.severity == "ERROR")
    warns = sum(1 for i in issues if i.severity == "WARN")
    lines = [
        f"# {title}",
        "",
        f"- **Source:** `{source_name}`",
    ]
    if target_name and target_name != source_name:
        lines.append(f"- **Target:** `{target_name}`")
    lines.extend([
        f"- **Summary:** {errors} error(s), {warns} warning(s)",
        "",
    ])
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


def format_qa_html(
    issues: list[QAIssue],
    source_name: str,
    target_name: str,
    title: str = "Localization QA Report",
) -> str:
    """Render a zero-dependency standalone interactive dark-mode HTML report."""
    errors = sum(1 for i in issues if i.severity == "ERROR")
    warns = sum(1 for i in issues if i.severity == "WARN")
    code_counts = Counter(i.code for i in issues)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    code_pills = "".join(
        f'<button class="pill" data-code="{html_mod.escape(c)}">{html_mod.escape(c)} ({n})</button>'
        for c, n in code_counts.most_common()
    )

    rows_html: list[str] = []
    for issue in issues:
        sev_cls = "err" if issue.severity == "ERROR" else "warn"
        src_block = (
            f'<div class="kv"><span class="k">Source:</span> <code>{html_mod.escape(issue.source)}</code></div>'
            if issue.source
            else ""
        )
        tgt_block = (
            f'<div class="kv"><span class="k">Target:</span> <code>{html_mod.escape(issue.target)}</code></div>'
            if issue.target
            else ""
        )
        rows_html.append(
            f'<article class="card" data-sev="{issue.severity}" data-code="{html_mod.escape(issue.code)}">'
            f'<div class="card-head">'
            f'<span class="badge {sev_cls}">{issue.severity}</span>'
            f'<span class="code-tag">{html_mod.escape(issue.code)}</span>'
            f'<span class="path">{html_mod.escape(issue.path)}</span>'
            f'</div>'
            f'<p class="msg">{html_mod.escape(issue.message)}</p>'
            f'{src_block}{tgt_block}'
            f'</article>'
        )

    body_content = "".join(rows_html) if rows_html else '<div class="empty">All checks passed — 0 issues found.</div>'
    meta_tgt = (
        f" &rarr; <code>{html_mod.escape(target_name)}</code>"
        if target_name and target_name != source_name
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_mod.escape(title)} — loc-json-qa v{__version__}</title>
<style>
  :root {{ --bg:#0d1117; --surface:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --err:#f85149; --warn:#d29922; --ok:#3fb950; --accent:#58a6ff; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:28px 20px 60px; background:var(--bg); color:var(--text); font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }}
  .wrap {{ max-width:1040px; margin:0 auto; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:12px; border-bottom:1px solid var(--border); padding-bottom:16px; margin-bottom:20px; }}
  h1 {{ margin:0; font-size:22px; letter-spacing:-0.02em; }}
  .sub {{ color:var(--muted); font-size:13px; margin-top:4px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:18px; }}
  .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .kpi .num {{ font-size:26px; font-weight:700; line-height:1.1; }}
  .kpi .lbl {{ color:var(--muted); font-size:12px; margin-top:4px; text-transform:uppercase; letter-spacing:.05em; }}
  .kpi.err .num {{ color:var(--err); }} .kpi.warn .num {{ color:var(--warn); }} .kpi.ok .num {{ color:var(--ok); }}
  .controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:18px; }}
  .pill {{ background:var(--surface); color:var(--text); border:1px solid var(--border); border-radius:999px; padding:5px 12px; font-size:12px; cursor:pointer; }}
  .pill.active, .pill:hover {{ border-color:var(--accent); color:var(--accent); }}
  input.search {{ flex:1; min-width:200px; background:var(--surface); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:6px 12px; font-size:13px; }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin-bottom:10px; }}
  .card-head {{ display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:6px; }}
  .badge {{ font-size:11px; font-weight:700; padding:2px 8px; border-radius:6px; }}
  .badge.err {{ background:rgba(248,81,73,.18); color:var(--err); }}
  .badge.warn {{ background:rgba(210,153,34,.18); color:var(--warn); }}
  .code-tag {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; color:var(--accent); background:rgba(88,166,255,.12); padding:2px 7px; border-radius:5px; }}
  .path {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; color:var(--muted); word-break:break-all; }}
  .msg {{ margin:4px 0 8px; }}
  .kv {{ font-size:12.5px; margin-top:4px; color:var(--muted); }}
  .kv .k {{ font-weight:600; color:var(--text); }}
  code {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; background:rgba(110,118,129,.18); padding:1px 5px; border-radius:4px; color:var(--text); word-break:break-word; }}
  .empty {{ padding:32px; text-align:center; background:var(--surface); border:1px solid var(--border); border-radius:10px; color:var(--ok); font-weight:600; }}
  footer {{ margin-top:28px; color:var(--muted); font-size:12px; text-align:center; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>{html_mod.escape(title)}</h1>
      <div class="sub">Input: <code>{html_mod.escape(source_name)}</code>{meta_tgt}</div>
    </div>
    <div class="sub">loc-json-qa v{__version__} &middot; {generated}</div>
  </header>
  <section class="kpis">
    <div class="kpi {'err' if errors else 'ok'}"><div class="num">{errors}</div><div class="lbl">Errors</div></div>
    <div class="kpi {'warn' if warns else 'ok'}"><div class="num">{warns}</div><div class="lbl">Warnings</div></div>
    <div class="kpi"><div class="num">{len(issues)}</div><div class="lbl">Total Findings</div></div>
    <div class="kpi"><div class="num">{len(code_counts)}</div><div class="lbl">Rule Types Hit</div></div>
  </section>
  <div class="controls">
    <button class="pill active" data-sev="ALL">All ({len(issues)})</button>
    <button class="pill" data-sev="ERROR">Errors ({errors})</button>
    <button class="pill" data-sev="WARN">Warnings ({warns})</button>
    {code_pills}
    <input class="search" id="q" type="search" placeholder="Filter by key, message, or text...">
  </div>
  <main id="list">{body_content}</main>
  <footer>Generated offline by loc-json-qa v{__version__} (zero external dependencies)</footer>
</div>
<script>
(() => {{
  let sev = "ALL", code = "";
  const q = document.getElementById("q");
  const cards = Array.from(document.querySelectorAll(".card"));
  function apply() {{
    const needle = (q.value || "").toLowerCase();
    cards.forEach(c => {{
      const okSev = sev === "ALL" || c.dataset.sev === sev;
      const okCode = !code || c.dataset.code === code;
      const okQ = !needle || c.textContent.toLowerCase().includes(needle);
      c.style.display = (okSev && okCode && okQ) ? "" : "none";
    }});
  }}
  document.querySelectorAll(".pill[data-sev]").forEach(b => b.addEventListener("click", () => {{
    sev = b.dataset.sev; code = "";
    document.querySelectorAll(".pill").forEach(x => x.classList.remove("active"));
    b.classList.add("active"); apply();
  }}));
  document.querySelectorAll(".pill[data-code]").forEach(b => b.addEventListener("click", () => {{
    code = (code === b.dataset.code) ? "" : b.dataset.code; sev = "ALL";
    document.querySelectorAll(".pill").forEach(x => x.classList.remove("active"));
    if (code) b.classList.add("active"); else document.querySelector('.pill[data-sev="ALL"]').classList.add("active");
    apply();
  }}));
  q.addEventListener("input", apply);
}})();
</script>
</body>
</html>
"""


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


def format_diff_html(entries: list[DiffEntry], old_name: str, new_name: str) -> str:
    """Render standalone dark-mode HTML diff report."""
    added = sum(1 for e in entries if e.kind == "ADDED")
    modified = sum(1 for e in entries if e.kind == "MODIFIED")
    removed = sum(1 for e in entries if e.kind == "REMOVED")
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    cards: list[str] = []
    for e in entries:
        cls = {"ADDED": "ok", "MODIFIED": "warn", "REMOVED": "err"}.get(e.kind, "")
        old_b = f'<div class="kv"><span class="k">Old:</span> <code>{html_mod.escape(e.old_source)}</code></div>' if e.old_source else ""
        new_b = f'<div class="kv"><span class="k">New:</span> <code>{html_mod.escape(e.new_source)}</code></div>' if e.new_source else ""
        tr_b = f'<div class="kv"><span class="k">Current translation:</span> <code>{html_mod.escape(e.current_translation)}</code></div>' if e.current_translation else ""
        cards.append(
            f'<article class="card"><div class="card-head"><span class="badge {cls}">{e.kind}</span>'
            f'<span class="path">{html_mod.escape(e.path)}</span></div>{old_b}{new_b}{tr_b}</article>'
        )
    body = "".join(cards) if cards else '<div class="empty">No string changes detected.</div>'
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Patch Diff Report — loc-json-qa v{__version__}</title>
<style>
  :root {{ --bg:#0d1117; --surface:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --err:#f85149; --warn:#d29922; --ok:#3fb950; }}
  body {{ margin:0; padding:28px 20px; background:var(--bg); color:var(--text); font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  .wrap {{ max-width:1040px; margin:0 auto; }}
  h1 {{ margin:0 0 6px; font-size:22px; }} .sub {{ color:var(--muted); margin-bottom:18px; font-size:13px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(3,1fr); gap:12px; margin-bottom:18px; }}
  .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .kpi .num {{ font-size:24px; font-weight:700; }} .kpi.ok .num {{ color:var(--ok); }} .kpi.warn .num {{ color:var(--warn); }} .kpi.err .num {{ color:var(--err); }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px; margin-bottom:10px; }}
  .card-head {{ display:flex; gap:8px; align-items:center; margin-bottom:6px; }}
  .badge {{ font-size:11px; font-weight:700; padding:2px 8px; border-radius:6px; }}
  .badge.ok {{ background:rgba(63,185,80,.18); color:var(--ok); }} .badge.warn {{ background:rgba(210,153,34,.18); color:var(--warn); }} .badge.err {{ background:rgba(248,81,73,.18); color:var(--err); }}
  .path {{ font-family:ui-monospace,Menlo,monospace; font-size:12px; color:var(--muted); }}
  .kv {{ font-size:12.5px; margin-top:4px; color:var(--muted); }} .kv .k {{ color:var(--text); font-weight:600; }}
  code {{ font-family:ui-monospace,Menlo,monospace; background:rgba(110,118,129,.18); padding:1px 5px; border-radius:4px; color:var(--text); }}
  .empty {{ padding:28px; text-align:center; background:var(--surface); border:1px solid var(--border); border-radius:10px; color:var(--ok); }}
</style></head>
<body><div class="wrap">
  <h1>Localization Patch Diff Report</h1>
  <div class="sub"><code>{html_mod.escape(old_name)}</code> &rarr; <code>{html_mod.escape(new_name)}</code> &middot; {generated}</div>
  <div class="kpis">
    <div class="kpi ok"><div class="num">{added}</div><div>Added</div></div>
    <div class="kpi warn"><div class="num">{modified}</div><div>Modified</div></div>
    <div class="kpi err"><div class="num">{removed}</div><div>Removed</div></div>
  </div>
  {body}
</div></body></html>
"""


def write_diff_csv(entries: list[DiffEntry], out_path: Path) -> None:
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["kind", "path", "old_source", "new_source", "current_translation"])
        for entry in entries:
            writer.writerow(
                [entry.kind, entry.path, entry.old_source, entry.new_source, entry.current_translation]
            )


def format_glossary_markdown(candidates: list[GlossaryCandidate], source_name: str) -> str:
    lines = [
        "# Extracted Glossary Candidates",
        "",
        f"- **Source:** `{source_name}`",
        f"- **Candidates found:** {len(candidates)}",
        "",
        "| Term | Count | Sample Keys | Sample Context |",
        "|---|---:|---|---|",
    ]
    for c in candidates:
        keys = ", ".join(f"`{k}`" for k in c.sample_keys[:3])
        ctx = _inline(c.sample_source[:90]).replace("|", "\\|")
        lines.append(f"| `{c.term}` | {c.count} | {keys} | {ctx} |")
    return "\n".join(lines) + "\n"


def write_glossary_csv(candidates: list[GlossaryCandidate], out_path: Path) -> None:
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["source", "target", "count", "sample_keys", "sample_source", "sample_target"])
        for c in candidates:
            writer.writerow(
                [c.term, "", c.count, "; ".join(c.sample_keys), c.sample_source, c.sample_target]
            )


def format_glossary_html(candidates: list[GlossaryCandidate], source_name: str) -> str:
    """Render standalone dark-mode HTML table for extracted glossary candidates."""
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = "".join(
        f"<tr><td><code>{html_mod.escape(c.term)}</code></td><td>{c.count}</td>"
        f"<td><code>{html_mod.escape(', '.join(c.sample_keys[:3]))}</code></td>"
        f"<td>{html_mod.escape(c.sample_source[:120])}</td>"
        f"<td>{html_mod.escape(c.sample_target[:120])}</td></tr>"
        for c in candidates
    )
    body = rows if rows else '<tr><td colspan="5">No recurring glossary candidates found.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Glossary Candidates — loc-json-qa v{__version__}</title>
<style>
  :root {{ --bg:#0d1117; --surface:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --accent:#58a6ff; }}
  body {{ margin:0; padding:28px 20px; background:var(--bg); color:var(--text); font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  h1 {{ margin:0 0 6px; font-size:22px; }} .sub {{ color:var(--muted); margin-bottom:18px; font-size:13px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--surface); border:1px solid var(--border); border-radius:10px; overflow:hidden; }}
  th, td {{ text-align:left; padding:10px 12px; border-bottom:1px solid var(--border); vertical-align:top; }}
  th {{ color:var(--muted); font-size:12px; text-transform:uppercase; }}
  code {{ font-family:ui-monospace,Menlo,monospace; color:var(--accent); font-size:12.5px; }}
</style></head>
<body><div class="wrap">
  <h1>Extracted Glossary Candidates</h1>
  <div class="sub">Source: <code>{html_mod.escape(source_name)}</code> &middot; {len(candidates)} candidate(s) &middot; loc-json-qa v{__version__} &middot; {generated}</div>
  <table><thead><tr><th>Term</th><th>Count</th><th>Sample Keys</th><th>Sample Source</th><th>Sample Target</th></tr></thead>
  <tbody>{body}</tbody></table>
</div></body></html>
"""


def _load_structured(path: Path, key_col: str | None = None, val_col: str | None = None) -> Any:
    if path.suffix.lower() == ".csv":
        return load_csv_map(path, key_col=key_col, val_col=val_col)
    return load_json(path)


def _load_qa_file(path: Path, key_col: str | None = None, val_col: str | None = None) -> Any:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return load_csv_map(path, key_col=key_col, val_col=val_col)
    if suffix in {".html", ".htm"}:
        return load_html_blocks(path)
    if suffix == ".md":
        return load_markdown_blocks(path)
    if suffix == ".txt":
        return load_text_lines(path)
    return load_json(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loc-json-qa",
        description="JSON, CSV, HTML & Markdown localization QA, patch diff, RU MTPE lint, and glossary CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    qa_p = sub.add_parser("qa", help="Run LQA checks on JSON, CSV, HTML, MD, TXT files or directories.")
    qa_p.add_argument("source", type=Path, help="Source file, directory, or single bilingual CSV")
    qa_p.add_argument(
        "target",
        type=Path,
        nargs="?",
        default=None,
        help="Target file or directory (omit when checking a single bilingual CSV)",
    )
    qa_p.add_argument("--key-col", default=None, help="CSV key column name (auto-detected if omitted).")
    qa_p.add_argument("--src-col", default=None, help="Source column name for bilingual CSV.")
    qa_p.add_argument("--tgt-col", default=None, help="Target column name for bilingual CSV.")
    qa_p.add_argument("--val-col", default=None, help="Value column name when comparing two CSV files.")
    qa_p.add_argument("--glossary", type=Path, default=None, help="Optional glossary (.json or .csv).")
    qa_p.add_argument("--max-ratio", type=float, default=1.8, help="Length expansion limit (default: 1.8; 0 disables).")
    qa_p.add_argument("--min-len", type=int, default=8, help="Minimum source length for ratio check (default: 8).")
    qa_p.add_argument("--ignore-newlines", action="store_true", help="Ignore line-break count differences.")
    qa_p.add_argument("--ignore-urls", action="store_true", help="Skip URL preservation checks.")
    qa_p.add_argument("--allow-unclosed-tags", action="store_true", help="Allow unclosed inline rich-text tags running to end of string.")
    qa_p.add_argument("--strict", action="store_true", help="Return exit code 1 on warnings as well as errors.")
    qa_p.add_argument("--out", type=Path, help="Output report path (.md, .txt, .csv, .json, or .html).")

    diff_p = sub.add_parser("diff", help="Diff old and new source JSON or CSV across patches.")
    diff_p.add_argument("old_source", type=Path, help="Path to previous source JSON/CSV")
    diff_p.add_argument("new_source", type=Path, help="Path to updated source JSON/CSV")
    diff_p.add_argument("-t", "--translation", type=Path, help="Optional current translation JSON/CSV.")
    diff_p.add_argument("--key-col", default=None, help="CSV key column name.")
    diff_p.add_argument("--val-col", default=None, help="CSV value column name.")
    diff_p.add_argument("--similarity", type=float, default=0.6, help="Fuzzy threshold (0..1) for keyless arrays.")
    diff_p.add_argument("--out", type=Path, help="Output report path (.md, .txt, .csv, .json, or .html).")

    lint_p = sub.add_parser(
        "lint",
        help="Lint RU .txt/.md/.html/.json/.csv drafts for AI clichés, homoglyphs, typography, and broken tags.",
    )
    lint_p.add_argument("target", type=Path, help="File to lint (.txt, .md, .html, .json, .csv)")
    lint_p.add_argument("--key-col", default=None, help="CSV key column name.")
    lint_p.add_argument("--val-col", default=None, help="CSV value column name.")
    lint_p.add_argument("--no-ai", action="store_true", help="Skip RU AI cliché & EN calque checks.")
    lint_p.add_argument("--no-typo", action="store_true", help="Skip spacing and repeated-word checks.")
    lint_p.add_argument("--no-tags", action="store_true", help="Skip unbalanced inline tag checks.")
    lint_p.add_argument("--allow-unclosed-tags", action="store_true", help="Allow unclosed inline rich-text tags running to end of string.")
    lint_p.add_argument("--no-homoglyphs", action="store_true", help="Skip Latin/Cyrillic mixed-script checks.")
    lint_p.add_argument("--strict", action="store_true", help="Return exit code 1 on warnings as well as errors.")
    lint_p.add_argument("--out", type=Path, help="Output report path (.md, .txt, .csv, .json, or .html).")

    gl_p = sub.add_parser("glossary", help="Extract recurring domain terms into a starter glossary.")
    gl_p.add_argument("source", type=Path, help="Source JSON, CSV, MD, or HTML file (or bilingual CSV)")
    gl_p.add_argument("target", type=Path, nargs="?", default=None, help="Optional target file for context preview")
    gl_p.add_argument("--key-col", default=None, help="CSV key column name.")
    gl_p.add_argument("--src-col", default=None, help="Source column name for CSV.")
    gl_p.add_argument("--tgt-col", default=None, help="Target column name for CSV.")
    gl_p.add_argument("--min-count", type=int, default=2, help="Minimum occurrences to include (default: 2).")
    gl_p.add_argument("--limit", type=int, default=100, help="Maximum candidates to return (default: 100).")
    gl_p.add_argument("--out", type=Path, help="Output path (.csv, .json, .md, or .html).")

    st_p = sub.add_parser("stats", help="Calculate billable strings/words/chars and quote estimates.")
    st_p.add_argument("target", type=Path, help="File (.json/.csv/.html/.md/.txt) or directory")
    st_p.add_argument("--key-col", default=None, help="CSV key column name.")
    st_p.add_argument("--val-col", default=None, help="CSV value column name.")
    st_p.add_argument("--rate-1k", type=float, default=None, help="Billing rate per 1,000 clean characters.")
    st_p.add_argument("--rate-word", type=float, default=None, help="Billing rate per word (overrides --rate-1k).")
    st_p.add_argument("--currency", default="RUB", help="Currency label for quote output (default: RUB).")
    st_p.add_argument("--out", type=Path, help="Optional output path (.md or .json).")

    return parser


def _write_qa_output(
    issues: list[QAIssue],
    out_path: Path | None,
    source_name: str,
    target_name: str,
    title: str,
    prefix: str,
) -> None:
    errors = sum(1 for i in issues if i.severity == "ERROR")
    warns = sum(1 for i in issues if i.severity == "WARN")
    if out_path is None:
        print(format_qa_markdown(issues, source_name, target_name, title=title), end="")
        return
    ext = out_path.suffix.lower()
    if ext == ".csv":
        write_qa_csv(issues, out_path)
    elif ext == ".html":
        out_path.write_text(format_qa_html(issues, source_name, target_name, title=title), encoding="utf-8")
    elif ext == ".json":
        payload = {
            "tool": "loc-json-qa",
            "version": __version__,
            "source": source_name,
            "target": target_name,
            "summary": {"errors": errors, "warnings": warns, "total": len(issues)},
            "issues": [asdict(i) for i in issues],
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        out_path.write_text(format_qa_markdown(issues, source_name, target_name, title=title), encoding="utf-8")
    print(f"{prefix} complete: {errors} error(s), {warns} warning(s). Saved to {out_path}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "qa":
        glossary = load_glossary(args.glossary) if args.glossary else None
        if args.source.is_dir():
            if args.target is None or not args.target.is_dir():
                print("Error: when source is a directory, target must also be a directory.", file=sys.stderr)
                return 2
            issues = run_directory_qa(
                args.source,
                args.target,
                max_ratio=args.max_ratio,
                min_len=args.min_len,
                check_newlines=not args.ignore_newlines,
                glossary=glossary,
                key_col=args.key_col,
                src_col=args.val_col or args.src_col,
                tgt_col=args.val_col or args.tgt_col,
                check_urls=not args.ignore_urls,
                allow_unclosed_tags=args.allow_unclosed_tags,
            )
            target_label = args.target.name
        elif args.target is None:
            if args.source.suffix.lower() != ".csv":
                print(
                    "Error: target file is required unless source is a single bilingual .csv file.",
                    file=sys.stderr,
                )
                return 2
            source_data, target_data = load_bilingual_csv(
                args.source, key_col=args.key_col, src_col=args.src_col, tgt_col=args.tgt_col
            )
            target_label = args.source.name
            issues = run_qa(
                source_data,
                target_data,
                max_ratio=args.max_ratio,
                min_len=args.min_len,
                check_newlines=not args.ignore_newlines,
                glossary=glossary,
                check_urls=not args.ignore_urls,
                allow_unclosed_tags=args.allow_unclosed_tags,
            )
        else:
            source_data = _load_qa_file(args.source, key_col=args.key_col, val_col=args.val_col or args.src_col)
            target_data = _load_qa_file(args.target, key_col=args.key_col, val_col=args.val_col or args.tgt_col)
            target_label = args.target.name
            issues = run_qa(
                source_data,
                target_data,
                max_ratio=args.max_ratio,
                min_len=args.min_len,
                check_newlines=not args.ignore_newlines,
                glossary=glossary,
                check_urls=not args.ignore_urls,
                allow_unclosed_tags=args.allow_unclosed_tags,
            )

        _write_qa_output(issues, args.out, args.source.name, target_label, "Localization QA Report", "QA")
        errors = sum(1 for i in issues if i.severity == "ERROR")
        warns = sum(1 for i in issues if i.severity == "WARN")
        return 1 if (errors > 0 or (args.strict and warns > 0)) else 0

    if args.command == "diff":
        old_data = _load_structured(args.old_source, key_col=args.key_col, val_col=args.val_col)
        new_data = _load_structured(args.new_source, key_col=args.key_col, val_col=args.val_col)
        tr_data = (
            _load_structured(args.translation, key_col=args.key_col, val_col=args.val_col)
            if args.translation
            else None
        )
        entries = run_diff(old_data, new_data, tr_data, similarity=args.similarity)
        added = sum(1 for e in entries if e.kind == "ADDED")
        modified = sum(1 for e in entries if e.kind == "MODIFIED")
        removed = sum(1 for e in entries if e.kind == "REMOVED")

        if args.out:
            ext = args.out.suffix.lower()
            if ext == ".csv":
                write_diff_csv(entries, args.out)
            elif ext == ".html":
                args.out.write_text(format_diff_html(entries, args.old_source.name, args.new_source.name), encoding="utf-8")
            elif ext == ".json":
                args.out.write_text(json.dumps([asdict(e) for e in entries], ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                args.out.write_text(format_diff_markdown(entries, args.old_source.name, args.new_source.name), encoding="utf-8")
            print(f"Diff complete: {added} added, {modified} modified, {removed} removed. Saved to {args.out}")
        else:
            print(format_diff_markdown(entries, args.old_source.name, args.new_source.name), end="")
        return 0

    if args.command == "lint":
        items = load_lint_items(args.target, key_col=args.key_col, val_col=args.val_col)
        issues = run_lint(
            items,
            check_ai=not args.no_ai,
            check_typo=not args.no_typo,
            check_tags=not args.no_tags,
            check_homoglyphs=not args.no_homoglyphs,
            allow_unclosed_tags=args.allow_unclosed_tags,
        )
        _write_qa_output(issues, args.out, args.target.name, args.target.name, "MTPE & Style Lint Report", "Lint")
        errors = sum(1 for i in issues if i.severity == "ERROR")
        warns = sum(1 for i in issues if i.severity == "WARN")
        return 1 if (errors > 0 or (args.strict and warns > 0)) else 0

    if args.command == "glossary":
        if args.target is None and args.source.suffix.lower() == ".csv":
            headers, _ = _read_csv_rows(args.source)
            if len(headers) >= 3 or any(h.lower() in {"ru", "target", "translation"} for h in headers):
                src_data, tgt_data = load_bilingual_csv(
                    args.source, key_col=args.key_col, src_col=args.src_col, tgt_col=args.tgt_col
                )
            else:
                src_data = load_csv_map(args.source, key_col=args.key_col, val_col=args.src_col)
                tgt_data = None
        else:
            src_data = _load_qa_file(args.source, key_col=args.key_col, val_col=args.src_col)
            tgt_data = _load_qa_file(args.target, key_col=args.key_col, val_col=args.tgt_col) if args.target else None

        candidates = extract_glossary_candidates(src_data, tgt_data, min_count=args.min_count, limit=args.limit)
        if args.out:
            ext = args.out.suffix.lower()
            if ext == ".csv":
                write_glossary_csv(candidates, args.out)
            elif ext == ".html":
                args.out.write_text(format_glossary_html(candidates, args.source.name), encoding="utf-8")
            elif ext == ".json":
                args.out.write_text(
                    json.dumps({c.term: "" for c in candidates}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                args.out.write_text(format_glossary_markdown(candidates, args.source.name), encoding="utf-8")
            print(f"Glossary extraction complete: {len(candidates)} candidate term(s). Saved to {args.out}")
        else:
            print(format_glossary_markdown(candidates, args.source.name), end="")
        return 0

    if args.command == "stats":
        if args.target.is_dir():
            files = sorted(
                p for p in args.target.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_QA_EXTS
            )
            merged: dict[str, str] = {}
            for fp in files:
                rel = fp.relative_to(args.target)
                for k, v in flatten_strings(_load_qa_file(fp, key_col=args.key_col, val_col=args.val_col)).items():
                    merged[f"{rel}::{k}"] = v
            stats = compute_volume_stats(
                merged, files_count=len(files), rate_1k=args.rate_1k, rate_word=args.rate_word, currency=args.currency
            )
        else:
            data = _load_qa_file(args.target, key_col=args.key_col, val_col=args.val_col)
            stats = compute_volume_stats(
                data, files_count=1, rate_1k=args.rate_1k, rate_word=args.rate_word, currency=args.currency
            )
        if args.out:
            if args.out.suffix.lower() == ".json":
                args.out.write_text(json.dumps(asdict(stats), ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                args.out.write_text(format_stats_markdown(stats, args.target.name), encoding="utf-8")
            print(f"Stats complete: {stats.strings} strings, {stats.words} words. Saved to {args.out}")
        else:
            print(format_stats_markdown(stats, args.target.name), end="")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
