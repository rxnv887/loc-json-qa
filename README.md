# loc-json-qa

[![CI](https://github.com/rxnv887/loc-json-qa/actions/workflows/ci.yml/badge.svg)](https://github.com/rxnv887/loc-json-qa/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/rxnv887/loc-json-qa)](https://github.com/rxnv887/loc-json-qa/releases)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **Коротко (RU):** Инструмент командной строки на Python (только стандартная библиотека, 0 внешних зависимостей, 24/24 юнит-тестов, GitHub Actions CI) для автоматической проверки качества локализаций (**JSON, CSV, HTML, Markdown, TXT** и целые каталоги), сравнения обновлений между патчами, подсчёта чистого биллингового объёма (`stats`), извлечения глоссария и быстрой проверки RU-черновиков после ИИ (MTPE). Выгружает отчёты в **Markdown, CSV, JSON и автономный интерактивный HTML** (с фильтрами и поиском, работает оффлайн). Создан на базе практического воркфлоу поддержки [CasualtiesUnknown-RU](https://github.com/rxnv887/CasualtiesUnknown-RU) (**5 961 строка / 39 000+ слов, 4 450+ скачиваний** за 8 релизов, `v1.0.7`).

Lightweight, zero-dependency Python 3.9+ CLI (**v1.3.1**) for **localization QA (LQA)** across **JSON, CSV, HTML, Markdown, TXT, and full directories**, **patch diffing**, **RU MTPE / AI-slop & homoglyph linting**, **starter glossary extraction**, and **billable volume / quote estimation**, with **Markdown, CSV, JSON, and standalone interactive HTML report export**.

- **Live interactive browser playground (LQA + RU MTPE Linter + Quote Calculator, 100% offline):** [rxnv887.github.io/loc-json-qa/](https://rxnv887.github.io/loc-json-qa/)

![loc-json-qa v1.3.1 interactive browser playground](docs/assets/playground_preview.png)

![loc-json-qa v1.3.1 CLI and HTML report showcase](docs/assets/cli_showcase.png)

## Features

### 1. `qa` — Automated LQA Checks (JSON, CSV, HTML, Markdown, TXT & Directories)
Compares a translated file against its source, checks a single bilingual CSV table, or batch-scans two directories of matching localization files (supports `--allow-unclosed-tags` for engine rich-text tags that run to end of string):

| Code | Severity | What it catches |
|---|---|---|
| `missing_key` / `missing_file` | `ERROR` | String (or file in directory batch mode) exists in source but is missing in target |
| `empty_translation` | `ERROR` | Source string is non-empty, target is blank |
| `placeholder_mismatch` | `ERROR` | Missing or altered `{var}`, `{0}`, `%s`, `%d`, `\n`, or inline tags like `<color=#fff>` / `<a href="...">` / `</color>` |
| `unbalanced_tag` | `ERROR` | Unclosed or overlapping inline tags (`<color>`, `<b>`, `<i>`, `<a>`, `<strong>`, etc.; `--allow-unclosed-tags` relaxes unclosed end-of-string rich text) |
| `url_mismatch` | `ERROR` | Broken, altered, or dropped `http(s)://` links in HTML/Markdown/UI strings |
| `glossary_mismatch` | `WARN` | Approved term from `--glossary` (.json/.csv) missing when source term appears |
| `untranslated` | `WARN` | Target equals source verbatim (skips short/numeric tokens like `OK`, `100%`, `v1.0`, and Markdown code fences) |
| `length_expansion` | `WARN` | Target exceeds `--max-ratio` (default `1.8x`) for strings of at least `--min-len` chars (helps prevent UI overflow) |
| `extra_key` | `WARN` | Stale key exists in target but not in source |

### 2. `diff` — Patch Update Diffing (JSON & CSV)
Compares an old and new source JSON or CSV when a game or app updates:
- Lists **added**, **modified**, and **removed** keys recursively across nested JSON or CSV tables.
- Uses `difflib.SequenceMatcher` (configurable `--similarity`, default `0.6`) to pair modified lines inside **keyless string arrays** (dialogue pools, pause-screen quotes).
- Accepts `--translation <target>` to print the **existing translation** alongside every modified or removed line.

### 3. `lint` — RU MTPE, AI-Draft & Homoglyph Linter (`.txt`, `.md`, `.html`, `.json`, `.csv`)
Flags **26 deterministic RU AI-generated clichés & EN calques** («в современном мире», «важно отметить», «давайте разберёмся», «бесшовный опыт», «вывести на новый уровень», etc.), **mixed Latin/Cyrillic homoglyph typos** (`mixed_script`), repeated consecutive words, stray spaces before punctuation, double spaces, and unbalanced inline HTML/UI tags.

### 4. `glossary` — Starter Glossary Extractor
Extracts recurring multi-word Title Case terms, mid-sentence proper nouns, and uppercase acronyms from source JSON/CSV/MD/HTML files (with optional target context preview) to bootstrap a project glossary CSV, JSON, Markdown, or standalone HTML report.

### 5. `stats` — Billable Volume & Instant Quote Calculator
Calculates exact string count, word count, clean character count (with and without spaces, **excluding JSON keys, inline tags, and format placeholders**), string-length histogram, and optional cost quote (`--rate-1k` or `--rate-word`) across single files or entire localization directories.

### 6. Standalone Interactive HTML Reports (`--out report.html`)
Export `qa`, `diff`, `lint`, or `glossary` results directly to a single offline dark-mode HTML file with KPI cards, severity/code filter pills, and live text search — zero external scripts or CDNs required.

![Standalone interactive HTML QA report preview](docs/assets/html_report_preview.png)

## Requirements

- Python 3.9+
- No external packages required (standard library only).

## Usage

### Run LQA on JSON, bilingual CSV, HTML, Markdown, or whole directories

```bash
python3 loc_json_qa.py qa examples/en_v1.json examples/ru_v1.json --out qa_report.html
python3 loc_json_qa.py qa examples/loc_bilingual.csv --glossary examples/glossary.csv --out qa_report.csv
python3 loc_json_qa.py qa docs/en/ docs/ru/ --max-ratio 1.6 --strict --out dir_qa.json
python3 loc_json_qa.py qa en.json ru.json --allow-unclosed-tags --out game_lqa.html
```

### Calculate billable chars/words and quote estimates

```bash
python3 loc_json_qa.py stats examples/en_v1.json --rate-1k 150 --currency RUB
python3 loc_json_qa.py stats localization_folder/ --rate-word 0.03 --currency USD --out quote.json
```

### Diff source files across a patch

```bash
python3 loc_json_qa.py diff examples/en_v1.json examples/en_v2.json -t examples/ru_v1.json --out diff_report.html
python3 loc_json_qa.py diff old_strings.csv new_strings.csv -t ru_strings.csv --out diff.csv
```

### Lint a RU draft for AI clichés, homoglyphs, typography, and broken tags

```bash
python3 loc_json_qa.py lint examples/sample_ai_draft.md --out lint_report.html
python3 loc_json_qa.py lint draft.md --strict --out lint_report.md
```

### Extract a starter glossary from source files

```bash
python3 loc_json_qa.py glossary examples/loc_bilingual.csv --min-count 1 --out glossary_draft.csv
```

**Exit codes (`qa` and `lint`):**
- `0` — no errors (and no warnings if `--strict` is set)
- `1` — issues found
- `2` — file not found, missing CSV column, or invalid JSON syntax

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
