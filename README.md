# loc-json-qa

> **Коротко (RU):** Инструмент командной строки на Python (только стандартная библиотека, без внешних зависимостей, 5/5 юнит-тестов) для автоматической проверки качества JSON-локализаций и сравнения обновлений между версиями. До релиза находит пропущенные, пустые и непереведённые строки, повреждённые теги и переменные, а также слишком длинные формулировки с риском обрезки в интерфейсе. При выходе патча сопоставляет изменения даже в массивах без ключей и выгружает готовый отчёт в **Markdown** или **CSV**. Создан на базе воркфлоу поддержки [CasualtiesUnknown-RU](https://github.com/rxnv887/CasualtiesUnknown-RU) (~5 960 строк / ~39 000 слов, **4 450+ скачиваний** за 8 релизов, `v1.0.7`).

Lightweight, zero-dependency Python 3.9+ CLI for **JSON localization QA (LQA)** and **game patch diffing** (standard library only, 5/5 unit tests passing, Markdown & CSV report export).

Built from the practical workflow of maintaining [CasualtiesUnknown-RU](https://github.com/rxnv887/CasualtiesUnknown-RU) (an EN → RU indie game localization of ~5,960 strings / ~39,000 words with **4,450+ downloads** across 8 releases, latest `v1.0.7`). Works with any flat or nested JSON localization files, including UTF-8 BOM (`utf-8-sig`) files and keyless string arrays.

## Features

### 1. `qa` — Automated LQA Checks
Compares a translated JSON file against its source JSON and catches common MTPE / manual localization bugs:

| Code | Severity | What it catches |
|---|---|---|
| `missing_key` | `ERROR` | String exists in source but is missing in target |
| `empty_translation` | `ERROR` | Source string is non-empty, target is blank |
| `placeholder_mismatch` | `ERROR` | Missing or altered `{var}`, `{0}`, `%s`, `%d`, `\n`, or inline tags like `<color=#fff>` / `</color>` |
| `untranslated` | `WARN` | Target equals source verbatim (skips short/numeric tokens like `OK`, `100%`, `v1.0`) |
| `length_expansion` | `WARN` | Target exceeds `--max-ratio` (default `1.8x`) for strings of at least `--min-len` chars (helps prevent UI button overflow) |
| `extra_key` | `WARN` | Stale key exists in target but not in source |

### 2. `diff` — Patch Update Diffing
Compares an old and new source JSON when a game or app updates:
- Lists **added**, **modified**, and **removed** keys recursively across nested JSON.
- Uses `difflib.SequenceMatcher` (configurable `--similarity`, default `0.6`) to pair modified lines inside **keyless string arrays** (such as dialogue pools or pause-screen quotes) instead of dumping them as unrelated deletions and additions.
- Accepts `--translation <target.json>` to print the **existing translation** right alongside every modified or removed line.

## Requirements

- Python 3.9+
- No external packages required (standard library only).

## Usage

### Run LQA on a translation

```bash
python3 loc_json_qa.py qa examples/en_v1.json examples/ru_v1.json
```

Export report to Markdown or CSV (auto-detected by file extension):

```bash
python3 loc_json_qa.py qa examples/en_v1.json examples/ru_v1.json --out report.md
python3 loc_json_qa.py qa examples/en_v1.json examples/ru_v1.json --out report.csv
```

Custom thresholds & strict mode for CI:

```bash
python3 loc_json_qa.py qa en.json ru.json --max-ratio 1.6 --min-len 6 --strict
```

**Exit codes (`qa`):**
- `0` — no errors (and no warnings if `--strict` is set)
- `1` — QA issues found
- `2` — file not found or invalid JSON syntax (prints exact line and column)

### Diff source files across a patch

```bash
python3 loc_json_qa.py diff examples/en_v1.json examples/en_v2.json -t examples/ru_v1.json
```

Export diff to CSV or Markdown:

```bash
python3 loc_json_qa.py diff examples/en_v1.json examples/en_v2.json -t examples/ru_v1.json --out diff.csv
```

## Example Output

```markdown
# Localization QA Report

- **Source:** `en_v1.json`
- **Target:** `ru_v1.json`
- **Summary:** 4 error(s), 3 warning(s)

### [WARN] `length_expansion` — `ui.save_exit`
- Target is 4.62x longer than source (60 vs 13 chars; limit 1.80x).
- **Source:** `Save and Exit`
- **Target:** `Сохранить текущий прогресс и немедленно выйти в главное меню`

### [ERROR] `placeholder_mismatch` — `ui.confirm_delete`
- Placeholder/tag mismatch: missing ['{slot}'].
- **Source:** `Delete save slot {slot}?`
- **Target:** `Удалить слот сохранения?`

### [ERROR] `placeholder_mismatch` — `items.stim_pack.desc`
- Placeholder/tag mismatch: missing ['<color=#e05a47>', '</color>', '\n'].
- **Source:** `Recommended dose: <color=#e05a47>%d ml</color>.\nDo not stack.`
- **Target:** `Рекомендуемая доза: %d мл. Не суммировать.`
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
