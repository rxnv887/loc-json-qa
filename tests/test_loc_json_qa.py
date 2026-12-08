import csv
import tempfile
import unittest
from pathlib import Path

import loc_json_qa as qa


class TestLocJsonQA(unittest.TestCase):
    def test_qa_clean_passes(self) -> None:
        src = {
            "ui": {"ok": "OK", "hp": "HP: {val}%"},
            "msg": "Line 1\n<color=#fff>Line 2</color>",
        }
        tgt = {
            "ui": {"ok": "OK", "hp": "ОЗ: {val}%"},
            "msg": "Строка 1\n<color=#fff>Строка 2</color>",
        }
        issues = qa.run_qa(src, tgt)
        self.assertEqual(issues, [])

    def test_qa_detects_all_issue_types(self) -> None:
        src = {
            "missing": "Hello",
            "empty": "World",
            "same": "Stim Pack",
            "tags": "Deal <color=#f00>{dmg}</color> damage\nNow",
            "short_btn": "Save Game",
        }
        tgt = {
            "empty": "   ",
            "same": "Stim Pack",
            "tags": "Наносит {damage} урона Сейчас",
            "short_btn": "Сохранить текущий прогресс и закрыть окно игры",
            "stale": "Old entry",
        }
        issues = qa.run_qa(src, tgt, max_ratio=1.8, min_len=8)
        codes = {issue.code for issue in issues}
        self.assertEqual(
            codes,
            {
                "missing_key",
                "empty_translation",
                "untranslated",
                "placeholder_mismatch",
                "length_expansion",
                "extra_key",
            },
        )

    def test_qa_skips_numeric_or_short_untranslated(self) -> None:
        src = {"ver": "v1.0.6", "pct": "100%", "ok": "OK"}
        tgt = {"ver": "v1.0.6", "pct": "100%", "ok": "OK"}
        issues = qa.run_qa(src, tgt)
        self.assertEqual(issues, [])

    def test_diff_keys_and_fuzzy_keyless_lists(self) -> None:
        old_src = {
            "ui": {"keep": "Keep", "edit": "Delete slot {id}?", "drop": "Exit"},
            "quotes": ["Check your supplies before descending.", "Stay quiet."],
        }
        new_src = {
            "ui": {"keep": "Keep", "edit": "Permanently delete slot {id}?", "new": "Credits"},
            "quotes": ["Check your supplies carefully before descending.", "Stay quiet.", "New quote."],
        }
        tr = {
            "ui": {"keep": "Оставить", "edit": "Удалить слот {id}?", "drop": "Выход"},
            "quotes": ["Проверь припасы перед спуском.", "Не шуми."],
        }

        entries = qa.run_diff(old_src, new_src, tr, similarity=0.6)
        by_key = {(e.kind, e.path): e for e in entries}

        self.assertIn(("MODIFIED", "ui.edit"), by_key)
        self.assertEqual(by_key[("MODIFIED", "ui.edit")].current_translation, "Удалить слот {id}?")
        self.assertIn(("ADDED", "ui.new"), by_key)
        self.assertIn(("REMOVED", "ui.drop"), by_key)
        self.assertEqual(by_key[("REMOVED", "ui.drop")].current_translation, "Выход")

        # Keyless array fuzzy match
        self.assertIn(("MODIFIED", "quotes"), by_key)
        self.assertEqual(by_key[("MODIFIED", "quotes")].current_translation, "Проверь припасы перед спуском.")
        self.assertIn(("ADDED", "quotes"), by_key)
        self.assertEqual(by_key[("ADDED", "quotes")].new_source, "New quote.")

    def test_cli_exit_codes_and_csv_export(self) -> None:
        examples = Path(__file__).resolve().parent.parent / "examples"
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = Path(tmp) / "qa_report.csv"
            code = qa.main(["qa", str(examples / "en_v1.json"), str(examples / "ru_v1.json"), "--out", str(out_csv)])
            self.assertEqual(code, 1)
            self.assertTrue(out_csv.exists())
            with out_csv.open("r", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            self.assertGreater(len(rows), 2)
            self.assertEqual(rows[0][0], "severity")

            out_diff = Path(tmp) / "diff_report.md"
            diff_code = qa.main(
                [
                    "diff",
                    str(examples / "en_v1.json"),
                    str(examples / "en_v2.json"),
                    "-t",
                    str(examples / "ru_v1.json"),
                    "--out",
                    str(out_diff),
                ]
            )
            self.assertEqual(diff_code, 0)
            self.assertIn("MODIFIED", out_diff.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
