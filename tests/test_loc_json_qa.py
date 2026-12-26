import csv
import json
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
            "docs": "Read https://example.com/docs",
        }
        tgt = {
            "empty": "   ",
            "same": "Stim Pack",
            "tags": "Наносит {damage} урона Сейчас",
            "short_btn": "Сохранить текущий прогресс и закрыть окно игры",
            "docs": "Читайте https://broken.invalid/docs",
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
                "url_mismatch",
                "extra_key",
            },
        )

    def test_qa_skips_numeric_or_short_untranslated(self) -> None:
        src = {"ver": "v1.0.6", "pct": "100%", "ok": "OK"}
        tgt = {"ver": "v1.0.6", "pct": "100%", "ok": "OK"}
        issues = qa.run_qa(src, tgt)
        self.assertEqual(issues, [])

    def test_qa_unbalanced_inline_tags(self) -> None:
        src = {"tip": "<b>Warning</b>"}
        tgt = {"tip": "<b>Внимание<b>"}
        issues = qa.run_qa(src, tgt)
        codes = {i.code for i in issues}
        self.assertIn("unbalanced_tag", codes)

    def test_qa_glossary_consistency(self) -> None:
        src = {
            "item.medkit": "Use Medkit to restore health.",
            "item.stim": "Inject Stim Pack quickly.",
        }
        tgt = {
            "item.medkit": "Используй аптечку для восстановления здоровья.",
            "item.stim": "Вколи ускоритель быстро.",
        }
        glossary = {
            "Medkit": ["аптечк"],
            "Stim Pack": ["стимулятор", "стимпак"],
        }
        issues = qa.run_qa(src, tgt, glossary=glossary)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].code, "glossary_mismatch")
        self.assertEqual(issues[0].path, "item.stim")

    def test_bilingual_csv_qa_and_glossary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "loc.csv"
            p.write_text(
                "key,en,ru\n"
                "ui.play,Play,Играть\n"
                "ui.hp,HP: {val},ОЗ: {value}\n"
                "item.1,Take Medkit,Возьми бинт\n",
                encoding="utf-8",
            )
            g = Path(tmp) / "glossary.csv"
            g.write_text("source,target\nMedkit,аптечк|медкит\n", encoding="utf-8")

            src_map, tgt_map = qa.load_bilingual_csv(p)
            glossary = qa.load_glossary(g)
            issues = qa.run_qa(src_map, tgt_map, glossary=glossary)
            codes = {i.code for i in issues}
            self.assertIn("placeholder_mismatch", codes)
            self.assertIn("glossary_mismatch", codes)

    def test_two_csv_files_qa_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_p = Path(tmp) / "en_v1.csv"
            new_p = Path(tmp) / "en_v2.csv"
            ru_p = Path(tmp) / "ru_v1.csv"
            old_p.write_text("key;text\nui.ok;OK\nui.exit;Exit Game\n", encoding="utf-8")
            new_p.write_text("key;text\nui.ok;OK\nui.exit;Quit Game\nui.new;Settings\n", encoding="utf-8")
            ru_p.write_text("key;text\nui.ok;ОК\nui.exit;Выйти из игры\n", encoding="utf-8")

            old_m = qa.load_csv_map(old_p)
            new_m = qa.load_csv_map(new_p)
            ru_m = qa.load_csv_map(ru_p)
            entries = qa.run_diff(old_m, new_m, ru_m)
            by_key = {(e.kind, e.path): e for e in entries}
            self.assertIn(("MODIFIED", "ui.exit"), by_key)
            self.assertEqual(by_key[("MODIFIED", "ui.exit")].current_translation, "Выйти из игры")
            self.assertIn(("ADDED", "ui.new"), by_key)

    def test_html_blocks_qa_and_url_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            en_h = Path(tmp) / "en.html"
            ru_h = Path(tmp) / "ru.html"
            en_h.write_text(
                "<html><head><title>App</title><script>var x = 'ignore';</script></head>"
                "<body><h1>Welcome</h1><p>Visit <a href='https://app.example/help'>Help</a>.</p>"
                "<button>Save</button></body></html>",
                encoding="utf-8",
            )
            ru_h.write_text(
                "<html><head><title>Приложение</title></head>"
                "<body><h1>Добро пожаловать</h1><p>Откройте <a href='https://wrong.example/help'>Справку</a>.</p>"
                "</body></html>",
                encoding="utf-8",
            )
            issues = qa.run_qa(qa.load_html_blocks(en_h), qa.load_html_blocks(ru_h))
            codes = {i.code for i in issues}
            self.assertIn("url_mismatch", codes)
            self.assertIn("missing_key", codes)

    def test_markdown_blocks_skip_code_fences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            en_m = Path(tmp) / "en.md"
            ru_m = Path(tmp) / "ru.md"
            en_m.write_text(
                "# Guide\n\nInstall now.\n\n```bash\necho stay_untranslated\n```\n\n- Check logs\n",
                encoding="utf-8",
            )
            ru_m.write_text(
                "# Руководство\n\nУстановите сейчас.\n\n```bash\necho stay_untranslated\n```\n\n- Проверьте логи\n",
                encoding="utf-8",
            )
            issues = qa.run_qa(qa.load_markdown_blocks(en_m), qa.load_markdown_blocks(ru_m))
            self.assertEqual(issues, [])

    def test_directory_batch_qa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_d = Path(tmp) / "en"
            tgt_d = Path(tmp) / "ru"
            src_d.mkdir()
            tgt_d.mkdir()
            (src_d / "ui.json").write_text(json.dumps({"ok": "Save", "hp": "HP: {v}"}), encoding="utf-8")
            (tgt_d / "ui.json").write_text(json.dumps({"ok": "Сохранить", "hp": "ОЗ: {x}"}), encoding="utf-8")
            (src_d / "extra.json").write_text(json.dumps({"a": "One"}), encoding="utf-8")

            issues = qa.run_directory_qa(src_d, tgt_d)
            codes = {i.code for i in issues}
            self.assertIn("placeholder_mismatch", codes)
            self.assertIn("missing_file", codes)
            self.assertTrue(any(i.path == "ui.json::hp" for i in issues))

    def test_lint_detects_ai_cliches_calques_homoglyphs_typography_and_tags(self) -> None:
        items = {
            "line:1": "В современном мире важно отметить, что бесшовный опыт выведет бизнес на новый уровень.",
            "line:2": "Двойной  пробел и лишний пробел , а также и и подряд.",
            "line:3": "<b>Незакрытый тег в сообщении",
            "line:4": "Cистема готова к запуску.",  # Latin 'C' mixed into Cyrillic word
            "line:5": "Чистая, живая и понятная фраза про IT-сферу без штампов.",
        }
        issues = qa.run_lint(items)
        codes = {i.code for i in issues}
        self.assertIn("ai_cliche", codes)
        self.assertIn("double_space", codes)
        self.assertIn("space_before_punct", codes)
        self.assertIn("repeated_word", codes)
        self.assertIn("unbalanced_tag", codes)
        self.assertIn("mixed_script", codes)
        self.assertFalse(any(i.path == "line:5" for i in issues))

    def test_mixed_script_ignores_tags_urls_and_inline_code(self) -> None:
        text = "Открой <color=#fff>инвентарь</color> на https://example.com и запусти `loc_json_qa`."
        self.assertEqual(qa.find_mixed_script_words(text), [])

    def test_glossary_extraction(self) -> None:
        src = {
            "a": "Use Stim Pack in Med Bay before HUD flickers.",
            "b": "Another Stim Pack is hidden inside Med Bay.",
            "c": "Check HUD battery level.",
        }
        tgt = {
            "a": "Используй стимпак в медотсеке.",
            "b": "Ещё один стимпак лежит в медотсеке.",
            "c": "Проверь заряд HUD.",
        }
        cands = qa.extract_glossary_candidates(src, tgt, min_count=2)
        terms = {c.term for c in cands}
        self.assertIn("Stim Pack", terms)
        self.assertIn("Med Bay", terms)
        self.assertIn("HUD", terms)

    def test_html_and_json_report_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            examples = Path(__file__).resolve().parent.parent / "examples"
            out_html = Path(tmp) / "qa.html"
            out_json = Path(tmp) / "qa.json"
            out_diff_html = Path(tmp) / "diff.html"
            out_gl_csv = Path(tmp) / "gl.csv"

            rc_h = qa.main(["qa", str(examples / "en_v1.json"), str(examples / "ru_v1.json"), "--out", str(out_html)])
            self.assertEqual(rc_h, 1)
            html_txt = out_html.read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", html_txt)
            self.assertIn("placeholder_mismatch", html_txt)
            self.assertIn("&lt;color=#e05a47&gt;", html_txt)  # properly HTML-escaped

            rc_j = qa.main(["qa", str(examples / "en_v1.json"), str(examples / "ru_v1.json"), "--out", str(out_json)])
            self.assertEqual(rc_j, 1)
            parsed = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(parsed["version"], qa.__version__)
            self.assertGreater(parsed["summary"]["errors"], 0)

            rc_d = qa.main(
                ["diff", str(examples / "en_v1.json"), str(examples / "en_v2.json"), "-t", str(examples / "ru_v1.json"), "--out", str(out_diff_html)]
            )
            self.assertEqual(rc_d, 0)
            self.assertIn("Localization Patch Diff Report", out_diff_html.read_text(encoding="utf-8"))

            rc_g = qa.main(["glossary", str(examples / "loc_bilingual.csv"), "--min-count", "1", "--out", str(out_gl_csv)])
            self.assertEqual(rc_g, 0)
            self.assertTrue(out_gl_csv.exists())

    def test_lint_cli_strict_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            draft = Path(tmp) / "draft.md"
            draft.write_text(
                "# Заголовок\n\n"
                "В современном мире давайте разберёмся, как работает сервис.\n"
                "Чистая строка.\n",
                encoding="utf-8",
            )
            out_md = Path(tmp) / "lint.md"
            self.assertEqual(qa.main(["lint", str(draft), "--out", str(out_md)]), 0)
            self.assertIn("ai_cliche", out_md.read_text(encoding="utf-8"))
            self.assertEqual(qa.main(["lint", str(draft), "--strict", "--out", str(out_md)]), 1)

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

            bi_csv = Path(tmp) / "bi.csv"
            bi_csv.write_text("key,en,ru\nbtn.save,Save,Сохранить\n", encoding="utf-8")
            self.assertEqual(qa.main(["qa", str(bi_csv)]), 0)

    def test_allow_unclosed_tags_mode_catches_unexpected_close(self) -> None:
        src = {
            "ok_richtext": '<color="green">25 XP',
            "bad_close": "<b>Warning</b>",
        }
        tgt = {
            "ok_richtext": '<color="green">25 опыта',
            "bad_close": "Внимание</b>",
        }
        strict_issues = qa.run_qa(src, tgt, allow_unclosed_tags=False)
        relaxed_issues = qa.run_qa(src, tgt, allow_unclosed_tags=True)
        self.assertTrue(any(i.path == "ok_richtext" and i.code == "unbalanced_tag" for i in strict_issues))
        self.assertFalse(any(i.path == "ok_richtext" and i.code == "unbalanced_tag" for i in relaxed_issues))
        self.assertTrue(any(i.path == "bad_close" and i.code == "unbalanced_tag" for i in relaxed_issues))

    def test_html_attributes_placeholder_matching(self) -> None:
        src = {"link": 'Open <a href="https://example.com" class="btn">Docs</a> now.'}
        tgt_ok = {"link": 'Откройте <a href="https://example.com" class="btn">Документацию</a> сейчас.'}
        tgt_bad = {"link": 'Откройте <a href="https://evil.invalid" class="btn">Документацию</a> сейчас.'}
        self.assertEqual(qa.run_qa(src, tgt_ok), [])
        bad_codes = {i.code for i in qa.run_qa(src, tgt_bad)}
        self.assertIn("placeholder_mismatch", bad_codes)
        self.assertIn("url_mismatch", bad_codes)

    def test_lint_html_multiline_tags_and_md_code_fences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html_p = Path(tmp) / "page.html"
            html_p.write_text(
                "<html><head><style>.a  { color: red ; }</style><script>const x = 'В современном мире';</script></head>"
                "<body><p>\n  Откройте <a href='https://ex.com'>полезную\n    ссылку</a> сейчас.\n</p></body></html>",
                encoding="utf-8",
            )
            self.assertEqual(qa.run_lint(qa.load_lint_items(html_p)), [])

            # Conjugated perfective clichés must match
            conj_issues = qa.run_lint({
                "line:1": "Этот шаг выведет проект на новый уровень и откроет новые горизонты."
            })
            self.assertEqual(sum(1 for i in conj_issues if i.code == "ai_cliche"), 2)

            md_p = Path(tmp) / "doc.md"
            md_p.write_text(
                "# Заголовок\n\nЧистый абзац.\n\n```text\nВ современном мире  и и\n```\n",
                encoding="utf-8",
            )
            self.assertEqual(qa.run_lint(qa.load_lint_items(md_p)), [])

    def test_directory_qa_forwards_ignore_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_d = Path(tmp) / "en"
            tgt_d = Path(tmp) / "ru"
            src_d.mkdir()
            tgt_d.mkdir()
            (src_d / "a.json").write_text(json.dumps({"u": "Visit https://en.example.com"}), encoding="utf-8")
            (tgt_d / "a.json").write_text(json.dumps({"u": "Открой https://ru.example.com"}), encoding="utf-8")
            self.assertEqual(qa.main(["qa", str(src_d), str(tgt_d)]), 1)
            self.assertEqual(qa.main(["qa", str(src_d), str(tgt_d), "--ignore-urls"]), 0)

    def test_glossary_html_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.json"
            src.write_text(json.dumps({"a": "Take Stim Pack", "b": "Use Stim Pack"}), encoding="utf-8")
            out_h = Path(tmp) / "gl.html"
            self.assertEqual(qa.main(["glossary", str(src), "--min-count", "2", "--out", str(out_h)]), 0)
            txt = out_h.read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", txt)
            self.assertIn("Stim Pack", txt)

    def test_stats_billable_volume_and_quote_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "game.json"
            p.write_text(
                json.dumps({
                    "ui": {"play": "Play", "desc": "Deal <color=#f00>{dmg}</color> damage\nNow"},
                    "empty": "   ",
                }),
                encoding="utf-8",
            )
            stats = qa.compute_volume_stats(qa.load_json(p), rate_1k=200.0, currency="RUB")
            self.assertEqual(stats.strings, 3)
            self.assertEqual(stats.non_empty_strings, 2)
            # Clean text: "Play" (4) + "Deal damage Now" (15) = 19 chars, 4 words
            self.assertEqual(stats.words, 4)
            self.assertEqual(stats.clean_chars_with_spaces, 19)
            self.assertAlmostEqual(stats.quote_amount or 0.0, 3.8, places=2)

            out_json = Path(tmp) / "stats.json"
            rc = qa.main(["stats", str(p), "--rate-word", "3.5", "--currency", "RUB", "--out", str(out_json)])
            self.assertEqual(rc, 0)
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(loaded["words"], 4)
            self.assertAlmostEqual(loaded["quote_amount"], 14.0, places=2)

    def test_stats_directory_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "loc"
            d.mkdir()
            (d / "a.json").write_text(json.dumps({"k1": "Hello world"}), encoding="utf-8")
            (d / "b.csv").write_text("key,text\nk2,Second file text\n", encoding="utf-8")
            out_md = Path(tmp) / "stats.md"
            rc = qa.main(["stats", str(d), "--rate-1k", "100", "--out", str(out_md)])
            self.assertEqual(rc, 0)
            txt = out_md.read_text(encoding="utf-8")
            self.assertIn("2 file(s)", txt)
            self.assertIn("Estimated quote", txt)


if __name__ == "__main__":
    unittest.main()
