"""Тесты без сервера: python -m unittest discover -s tests"""
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from booktr import inline  # noqa: E402
from booktr.cache import Cache  # noqa: E402
from booktr.formats import open_book  # noqa: E402
from booktr.translator import Translator, parse_numbered  # noqa: E402

SAMPLES = Path(__file__).parent / "samples"


class FakeLLM:
    """Вместо перевода: «РУ» + исходный текст, с метками. drop_tags — имитирует потерю тегов."""

    def __init__(self, drop_tags=False):
        self.drop_tags = drop_tags
        self.calls = 0
        self.stats_tokens = 0
        self.stats_prompt_tokens = 0
        self.stats_requests = 0
        self.stats_seconds = 0.0
        self.is_llama_server = True
        self.is_cloud = False
        self.model = None
        self.base = "http://fake"

    def chat(self, messages, max_tokens, temperature=None):
        self.calls += 1
        body = messages[-1]["content"].split("Translate:\n", 1)[1].split("\n\nIMPORTANT")[0]
        out = []
        for line in body.splitlines():
            m = re.match(r"\[(\d+)\] (.*)", line)
            text = m.group(2)
            if self.drop_tags:
                text = re.sub(r"</?t\d+>", "", text)
            out.append(f"[{m.group(1)}] РУ {text}")
        return "\n".join(out)


def _translate(path, llm, tmp):
    book = open_book(path)
    segs = book.segments()
    cache = Cache(Path(tmp) / "c.sqlite", "en", "ru")
    tr = Translator(llm, cache, "en", "ru", 200)
    tr.run(segs)
    tr.apply_all(segs)
    book.set_language("en", "ru")
    out = Path(tmp) / ("out" + Path(path).suffix)
    book.save(out)
    cache.close()
    return book, segs, out, tr


class InlineTests(unittest.TestCase):
    def setUp(self):
        self.el = etree.fromstring(
            '<p xmlns:l="x">He <i>said <b>so</b></i> today<a l:href="#n1">[1]</a>.</p>')
        self.seg = inline.extract(self.el, lambda e: False)

    def test_extract(self):
        self.assertEqual(self.seg.source, "He <t1>said <t2>so</t2></t1> today<t3/>.")
        self.assertEqual(self.seg.opaque, {3})

    def test_check(self):
        self.assertTrue(inline.check("Он <t1>сказал <t2>так</t2></t1> сегодня<t3/>.", self.seg))
        self.assertFalse(inline.check("Он <t1>сказал так</t1> сегодня<t3/>.", self.seg))
        self.assertFalse(inline.check("Он <t1>сказал <t2>так</t1></t2><t3/>.", self.seg))
        self.assertFalse(inline.check("Он <t1>сказал <t2>так</t2></t1> сегодня.", self.seg))

    def test_repair_keeps_footnote(self):
        self.assertEqual(inline.repair("Он сказал так сегодня.", self.seg), "Он сказал так сегодня.<t3/>")

    def test_repair_keeps_surviving_tags(self):
        self.assertEqual(inline.repair("Он <t1>сказал так</t1> сегодня<t3/>.", self.seg),
                         "Он <t1>сказал так</t1> сегодня<t3/>.")
        self.assertEqual(inline.repair("Он <t1>сказал <t2>так</t1></t2><t3/>.", self.seg),
                         "Он сказал так<t3/>.")
        fixed = inline.repair("Он <t1>сказал так</t1> сегодня.", self.seg)
        inline.apply(self.seg, fixed)
        self.assertIn("<i>сказал так</i>", etree.tostring(self.el, encoding="unicode"))

    def test_apply(self):
        inline.apply(self.seg, "Он <t1>сказал <t2>так</t2></t1> сегодня<t3/>.")
        self.assertEqual(etree.tostring(self.el, encoding="unicode"),
                         '<p xmlns:l="x">Он <i>сказал <b>так</b></i> сегодня<a l:href="#n1">[1]</a>.</p>')

    def test_parse_numbered(self):
        self.assertEqual(parse_numbered("[1] а\n\n[2] б", 2), ["а", "б"])
        self.assertEqual(parse_numbered("Вот перевод:\n[1] а\n[2] б", 2), ["а", "б"])
        self.assertIsNone(parse_numbered("[1] а", 2))
        # пояснения модели после перевода не должны попасть в книгу
        self.assertIsNone(parse_numbered("[1] a\n\n[2] b\nNote: I kept names.", 2))
        self.assertEqual(parse_numbered("Просто перевод.", 1), ["Просто перевод."])
        self.assertEqual(parse_numbered("[1] Он<t1 /> < T2 >так</t2 >.", 1), ["Он<t1/> <t2>так</t2>."])


class Fb2Tests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            book, segs, out, tr = _translate(SAMPLES / "sample.fb2", FakeLLM(), tmp)
            self.assertEqual(tr.warnings, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("РУ The Silent Harbor", text)
            self.assertIn("<emphasis>quietly</emphasis>", text)
            self.assertIn('<a l:href="#n1" type="note">[1]</a>', text)
            self.assertIn("<p>* * *</p>", text)  # без букв — не трогаем
            self.assertIn("<lang>ru</lang>", text)
            self.assertIn("<src-lang>en</src-lang>", text)
            self.assertIn("<first-name>Jane</first-name>", text)
            self.assertIn("РУ In the north", text)  # сноски переводятся
            self.assertIn("РУ The waves", text)     # стихи
            etree.parse(str(out))

    def test_lost_tags_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, out, tr = _translate(SAMPLES / "sample.fb2", FakeLLM(drop_tags=True), tmp)
            text = out.read_text(encoding="utf-8")
            self.assertGreater(tr.warnings, 0)
            self.assertIn('[1]</a>', text)  # сноска сохранилась даже без форматирования

    def test_resume_uses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            _translate(SAMPLES / "sample.fb2", FakeLLM(), tmp)
            llm = FakeLLM()
            _translate(SAMPLES / "sample.fb2", llm, tmp)
            self.assertEqual(llm.calls, 0)


class ZipTests(unittest.TestCase):
    def test_plain_zip_with_fb2(self):
        import zipfile
        from booktr.formats import book_stem
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("book.zip", "book.fb2.zip"):
                z = Path(tmp) / name
                with zipfile.ZipFile(z, "w") as zf:
                    zf.write(SAMPLES / "sample.fb2", "inner name.fb2")
                self.assertEqual(book_stem(z), (Path(tmp) / "book", ".fb2"))
                self.assertGreater(len(open_book(z).segments()), 5)
            other = Path(tmp) / "other.zip"
            with zipfile.ZipFile(other, "w") as zf:
                zf.writestr("readme.txt", "hi")
            with self.assertRaises(ValueError):
                open_book(other)


class PauseTests(unittest.TestCase):
    def test_glossary_reloaded_after_edit(self):
        import json
        from unittest import mock
        from booktr import cli
        with tempfile.TemporaryDirectory() as tmp:
            g = Path(tmp) / "g.json"
            g.write_text(json.dumps({"terms": [{"src": "John", "tgt": "Джон"}]}), encoding="utf-8")
            answers = []

            def fake_input(prompt):
                if not answers:  # первый Enter: файл испорчен
                    g.write_text("{broken", encoding="utf-8")
                else:            # второй Enter: файл исправлен
                    g.write_text(json.dumps({"terms": [{"src": "John", "tgt": "Иван"}]}), encoding="utf-8")
                answers.append(prompt)
                return ""

            with mock.patch("builtins.input", fake_input):
                result = cli._wait_for_edit(g, None)
            self.assertEqual(len(answers), 2)
            self.assertEqual(result.for_text("John came"), [("John", "Иван", "")])


class EpubTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "s.epub"
            subprocess.run([sys.executable, str(Path(__file__).parent / "make_sample_epub.py"), str(src)], check=True)
            _, segs, out, tr = _translate(src, FakeLLM(), tmp)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.infolist()[0].filename, "mimetype")
                self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
                ch = z.read("OEBPS/text/ch1.xhtml").decode()
                opf = z.read("OEBPS/content.opf").decode()
                nav = z.read("OEBPS/nav.xhtml").decode()
            self.assertIn("<!DOCTYPE html>", ch)
            self.assertIn("<i>quietly</i>", ch)
            self.assertIn("\xa0", ch)
            self.assertIn('<sup>1</sup></a>', ch)
            self.assertIn("<br/>", ch)
            self.assertIn("<pre>code block stays</pre>", ch)
            self.assertIn("РУ In the north", ch)
            self.assertIn('xml:lang="ru"', ch)
            self.assertIn("<dc:language>ru</dc:language>", opf)
            self.assertIn("РУ The Silent Harbor", opf)
            self.assertIn("<li>РУ <a href=\"text/ch1.xhtml\">Chapter One</a></li>", nav)
            self.assertEqual(tr.warnings, 0)


class RobustnessTests(unittest.TestCase):
    def _tr(self, tmp, llm=None, tgt="ru"):
        cache = Cache(Path(tmp) / "c.sqlite", "en", tgt)
        return Translator(llm or FakeLLM(), cache, "en", tgt, 200)

    def _seg(self, xml):
        return inline.extract(etree.fromstring(xml), lambda e: False)

    def test_loose_markers_repaired(self):
        seg = self._seg("<p>He said<br/> <i>slowly</i>.</p>")
        fixed = inline.repair("Он сказал<t1 /> <t2>медленно</t2>.", seg)
        self.assertEqual(fixed, "Он сказал<t1/> <t2>медленно</t2>.")

    def test_echo_rejected_but_names_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tr = self._tr(tmp)
            seg = self._seg("<p>He walked into the room and sat down.</p>")
            self.assertFalse(tr.looks_ok(seg, "He walked into the room and sat down."))
            isbn = self._seg("<p>ISBN: 1-4295-7967-6</p>")
            self.assertTrue(tr.looks_ok(isbn, "ISBN: 1-4295-7967-6"))
            site = self._seg("<p>– SF Reviews.net</p>")
            self.assertTrue(tr.looks_ok(site, "– SF Reviews.net"))

    def test_cjk_short_translation_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            tr = self._tr(tmp, tgt="zh")
            seg = self._seg("<p>He walked into the room and sat down.</p>")
            self.assertTrue(tr.looks_ok(seg, "他走进房间坐下了。"))

    def test_overflow_everywhere_does_not_crash(self):
        from booktr.llm import ContextOverflow

        class Overflowing(FakeLLM):
            def chat(self, *a, **k):
                self.calls += 1
                raise ContextOverflow("loop")

        with tempfile.TemporaryDirectory() as tmp:
            tr = self._tr(tmp, Overflowing())
            seg = self._seg("<p>One. Two. Three.</p>")
            tr.run([seg])
            self.assertEqual(tr.cache.get(seg.source), "One. Two. Three.")
            self.assertGreater(tr.warnings, 0)

    def test_read_timeout_becomes_overflow(self):
        from unittest import mock
        import requests
        from booktr.llm import LLM, ContextOverflow
        llm = LLM("http://localhost:1/v1/chat/completions")
        with mock.patch.object(llm.session, "post", side_effect=requests.ReadTimeout()):
            with self.assertRaises(ContextOverflow):
                llm.chat([{"role": "user", "content": "x"}], 10)

    def test_payload_overrides_server_sampling(self):
        from unittest import mock
        from booktr.llm import LLM
        llm = LLM("http://localhost:1/v1/chat/completions")
        llm._props, llm._props_checked = {"default_generation_settings": {"n_ctx": 16384}}, True
        resp = mock.Mock(status_code=200, text="")
        resp.json.return_value = {"choices": [{"message": {"content": "[1] ok"}, "finish_reason": "stop"}]}
        with mock.patch.object(llm.session, "post", return_value=resp) as post:
            llm.chat([{"role": "user", "content": "x"}], 10)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["repeat_penalty"], 1.0)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("model", payload)
        self.assertNotIn("Authorization", llm.session.headers)

    def test_harmonize_only_people(self):
        from booktr.glossary import harmonize
        terms = harmonize([
            {"src": "Doom", "tgt": "Рок", "note": "place"},
            {"src": "Mount Doom", "tgt": "Роковая Гора", "note": "place"},
            {"src": "Geary", "tgt": "Гири", "note": "male"},
            {"src": "John Geary", "tgt": "Джон Гери", "note": "male"},
        ])
        got = {t["src"]: t["tgt"] for t in terms}
        self.assertEqual(got["Mount Doom"], "Роковая Гора")
        self.assertEqual(got["John Geary"], "Джон Гири")

    def test_glossary_splits_on_overflow(self):
        from booktr.glossary import build
        from booktr.llm import ContextOverflow

        class Picky(FakeLLM):
            def chat(self, messages, max_tokens, temperature=None):
                self.calls += 1
                text = messages[-1]["content"]
                if "\n" in text:
                    raise ContextOverflow("too big")
                return '[{"src": "Geary", "tgt": "Гири", "note": "male"}]' if "Geary" in text else "[]"

        texts = ["Geary came.", "Rain fell.", "Geary left."]
        g = build(texts, Picky(), "en", "ru", chunk_tokens=1000)
        self.assertEqual([t["src"] for t in g.terms], ["Geary"])


def _epub_with_chapter(tmp, chapter: bytes) -> Path:
    path = Path(tmp) / "x.epub"
    opf = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>T</dc:title><dc:language>en</dc:language></metadata>
<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest>
<spine><itemref idref="c"/></spine></package>"""
    container = b"""<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("content.opf", opf)
        z.writestr("c.xhtml", chapter)
    return path


XHTML11 = (b'<?xml version="1.0" encoding="%s"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
           b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n<html xmlns="http://www.w3.org/1999/xhtml">'
           b'<head><title>Chapter</title></head><body>%s</body></html>')


class RuEnTests(unittest.TestCase):
    def _tr(self, tmp):
        return Translator(FakeLLM(), Cache(Path(tmp) / "c.sqlite", "ru", "en"), "ru", "en", 200)

    def _seg(self, text):
        return inline.extract(etree.fromstring(f"<p>{text}</p>"), lambda e: False)

    def test_russian_reply_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tr = self._tr(tmp)
            seg = self._seg("Он вошёл в комнату и сел у окна.")
            self.assertFalse(tr.looks_ok(seg, "Он вошёл в комнату и сел у окна, конечно."))
            self.assertTrue(tr.looks_ok(seg, "He walked into the room and sat by the window."))

    def test_english_paragraph_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            tr = self._tr(tmp)
            self.assertTrue(tr.already_target(self._seg("To be or not to be, that is the question.")))
            self.assertFalse(tr.already_target(self._seg("Он сказал: «OK».")))

    def test_glossary_matches_inflected_names(self):
        from booktr.glossary import Glossary
        g = Glossary([{"src": "Наташа", "tgt": "Natasha"}, {"src": "Иван Петров", "tgt": "Ivan Petrov"}], "ru")
        self.assertEqual([t[0] for t in g.for_text("Он ждал Наташу.")], ["Наташа"])
        self.assertEqual([t[0] for t in g.for_text("Письмо от Ивана Петрова.")], ["Иван Петров"])
        self.assertEqual(g.for_text("Наш дом."), [])
        g2 = Glossary([{"src": "Землянка", "tgt": "the Earthling"}], "ru")
        self.assertEqual(len(g2.for_text("Пока землянка говорила.")), 1)
        self.assertEqual(len(g2.for_text("Он ждал землянку.")), 1)
        en = Glossary([{"src": "John", "tgt": "Джон"}], "en")
        self.assertEqual(en.for_text("Johnny came."), [])


class CyrFakeLLM(FakeLLM):
    """Заглушка, которая выдаёт «кириллический перевод»: латинские буквы → «я», метки сохраняются."""

    def chat(self, messages, max_tokens, temperature=None):
        out = super().chat(messages, max_tokens, temperature)
        table = str.maketrans({c: "я" for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"})
        return "".join(p if re.fullmatch(r"</?t\d+/?>|\[\d+\] ", p) else p.translate(table)
                       for p in re.split(r"(</?t\d+/?>|\[\d+\] )", out))


class CheckTests(unittest.TestCase):
    """booktr check: находит потерянные, лишние, непереведённые абзацы и мусор."""

    def _translated(self, tmp):
        _, _, out, _ = _translate(SAMPLES / "sample.fb2", CyrFakeLLM(), tmp)
        return out

    def _kinds(self, out):
        from booktr.check import check_books
        rep = check_books(SAMPLES / "sample.fb2", out)
        return rep, {p.kind for p in rep.problems}

    def _mutate(self, out, fn):
        tree = etree.parse(str(out))
        ns = {"f": "http://www.gribuser.ru/xml/fictionbook/2.0"}
        ps = tree.getroot().xpath("//f:body[not(@name)]//f:section/f:p", namespaces=ns)
        fn(ps)
        tree.write(str(out), encoding="utf-8", xml_declaration=True)

    def test_clean_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep, kinds = self._kinds(self._translated(tmp))
            self.assertEqual(kinds, set())
            self.assertEqual(rep.structure, [])
            self.assertEqual(rep.elements, [])

    def test_untranslated_and_junk(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._translated(tmp)

            def spoil(ps):
                for ch in list(ps[0]):
                    ps[0].remove(ch)
                ps[0].text = "Well, said John, I suppose we should go now, really."
                ps[3].text = "Мэри посмотрела <t1>на маяк</t1> и вздохнула."
            self._mutate(out, spoil)
            _, kinds = self._kinds(out)
            self.assertIn("untranslated", kinds)
            self.assertIn("junk", kinds)

    def test_duplicate_and_missing(self):
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            out = self._translated(tmp)
            self._mutate(out, lambda ps: ps[0].addnext(copy.deepcopy(ps[0])))
            rep, _ = self._kinds(out)
            self.assertEqual(len(rep.structure), 1, rep.structure)
            self.assertIn("дубль", rep.structure[0])
            self.assertEqual(rep.problems, [])  # остальные абзацы сопоставлены верно, ложных тревог нет
        with tempfile.TemporaryDirectory() as tmp:
            out = self._translated(tmp)
            self._mutate(out, lambda ps: ps[3].getparent().remove(ps[3]))
            rep, _ = self._kinds(out)
            self.assertEqual(len(rep.structure), 1, rep.structure)
            self.assertIn("нет абзаца", rep.structure[0])
            self.assertEqual(rep.problems, [])

    def test_missing_and_duplicate_same_count(self):
        """Пропуск в одном месте + дубль в другом: число абзацев совпадает, но проверка должна найти оба."""
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            out = self._translated(tmp)

            def spoil(ps):
                ps[3].addnext(copy.deepcopy(ps[3]))
                ps[0].getparent().remove(ps[0])
            self._mutate(out, spoil)
            rep, _ = self._kinds(out)
            text = " | ".join(rep.structure)
            self.assertIn("нет абзаца", text)
            self.assertIn("дубль", text)

    def test_same_heading_twice_is_not_duplicate(self):
        from booktr.check import check_pair
        probs = check_pair(2, "THE LOST FLEET COURAGEOUS", "ПОТЕРЯННЫЙ ФЛОТ: ОТВАЖНЫЙ",
                           "The Lost Fleet: Courageous", "ПОТЕРЯННЫЙ ФЛОТ: ОТВАЖНЫЙ", "latin", "cyr")
        self.assertEqual(probs, [])

    def test_russian_quotes_in_english(self):
        from booktr.check import check_pair
        probs = check_pair(5, "«Нет», – решил он.", "«No,» he decided.", None, None, "cyr", "latin")
        self.assertEqual([p.kind for p in probs], ["quotes"])

    def test_lost_footnote(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._translated(tmp)

            def drop_note(ps):
                for p in ps:
                    for a in list(p):
                        if etree.QName(a).localname == "a":
                            p.remove(a)
            self._mutate(out, drop_note)
            rep, _ = self._kinds(out)
            self.assertTrue(any("<a>" in e for e in rep.elements), rep.elements)


class EditorTests(unittest.TestCase):
    def _editor(self, tmp, tgt="en"):
        from booktr.editor import Editor
        tr = Translator(FakeLLM(), Cache(Path(tmp) / "c.sqlite", "ru", tgt), "ru", tgt, 200)
        return Editor(tr)

    def _seg(self, text):
        return inline.extract(etree.fromstring(f"<p>{text}</p>"), lambda e: False)

    def test_normalize_reply(self):
        from booktr.editor import normalize_reply
        self.assertEqual(normalize_reply("[1]\nPolished: Hello.\n[2] Draft: Bye."), "[1] Hello.\n[2] Bye.")

    def test_acceptable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ed = self._editor(tmp)
            seg = self._seg("Он <i>тихо</i> сказал, что устал и хочет домой.")
            draft = "He said <t1>quietly</t1> that he was tired and wanted to go home."
            self.assertTrue(ed.acceptable(seg, draft, "He said <t1>quietly</t1> he was tired and wanted to go home."))
            # потерян тег
            self.assertFalse(ed.acceptable(seg, draft, "He said quietly he was tired and wanted to go home."))
            # переписано до неузнаваемости
            self.assertFalse(ed.acceptable(seg, draft, "<t1>Exhausted</t1>, the man longed for his cozy bed."))
            # русские кавычки в английском
            self.assertFalse(ed.acceptable(seg, draft, "He said <t1>quietly</t1>: «I am tired, I want to go home.»"))

    def test_edit_pass_keeps_structure(self):
        """Редактор-заглушка (повторяет черновик) не должен ничего ломать."""
        from booktr.editor import Editor

        class EchoEditorLLM(FakeLLM):
            def chat(self, messages, max_tokens, temperature=None):
                content = messages[-1]["content"]
                if "Paragraphs to polish" in content:
                    drafts = re.findall(r"^\[(\d+)\]\nOriginal: .*\nDraft: (.*)$", content, re.M)
                    return "\n".join(f"[{n}] {d}" for n, d in drafts)
                return super().chat(messages, max_tokens, temperature)

        with tempfile.TemporaryDirectory() as tmp:
            book = open_book(SAMPLES / "sample.fb2")
            segs = book.segments()
            tr = Translator(EchoEditorLLM(), Cache(Path(tmp) / "c.sqlite", "en", "ru"), "en", "ru", 200)
            tr.run(segs)
            ed = Editor(tr)
            ed.run(segs)
            self.assertEqual(ed.rejected, 0)
            applied, missing = ed.apply_all(segs)
            self.assertEqual(missing, 0)
            out = Path(tmp) / "o.fb2"
            book.save(out)
            self.assertIn('<a l:href="#n1" type="note">[1]</a>', out.read_text(encoding="utf-8"))


class TypographyTests(unittest.TestCase):
    def test_english(self):
        from booktr.typography import normalize
        self.assertEqual(normalize('"Straight from orbit…" Gerardo muttered. He didn\'t care.', "en"),
                         "“Straight from orbit…” Gerardo muttered. He didn’t care.")
        self.assertEqual(normalize('"<t1>Hi</t1>," he said<t2/>.', "en"), "“<t1>Hi</t1>,” he said<t2/>.")
        self.assertEqual(normalize('Odd " quote', "en"), 'Odd " quote')  # непарная — не трогаем

    def test_markdown_removed_any_language(self):
        from booktr.typography import normalize
        self.assertEqual(normalize("She smiled. *No, they differ*, he decided.", "en"),
                         "She smiled. No, they differ, he decided.")
        self.assertEqual(normalize("**Важно** знать", "ru"), "Важно знать")
        self.assertEqual(normalize("* * *", "ru"), "* * *")
        self.assertEqual(normalize("2*3*4 = 24", "en"), "2*3*4 = 24")

    def test_russian_quotes_untouched(self):
        from booktr.typography import normalize
        self.assertEqual(normalize('Он сказал "да".', "ru"), 'Он сказал "да".')


class EpubEdgeTests(unittest.TestCase):
    def _sources(self, body: bytes, enc=b"utf-8"):
        with tempfile.TemporaryDirectory() as tmp:
            book = open_book(_epub_with_chapter(tmp, XHTML11 % (enc, body)))
            return [s.source for s in book.segments()]

    def test_entities_kept(self):
        src = self._sources(b"<p>Hello&mdash;world&nbsp;again&hellip;</p>")
        self.assertIn("Hello\u2014world\xa0again\u2026", src)

    def test_cp1251_with_entities(self):
        body = "<p>Привет&nbsp;мир and more</p>".encode("cp1251")
        src = self._sources(body, b"windows-1251")
        self.assertIn("Привет\xa0мир and more", src)

    def test_pre_inside_div_not_translated(self):
        src = self._sources(b"<div><pre>x = 1 if a else b</pre></div><p>Text here.</p>")
        self.assertNotIn("x = 1", " ".join(src))

    def test_loose_text_translated(self):
        src = self._sources(b"<blockquote>Opening line<p>Second</p></blockquote>"
                            b"<ul><li>Item <i>text</i><ul><li>sub</li></ul></li></ul>")
        self.assertIn("Opening line", src)
        self.assertIn("Item <t1>text</t1>", src)
        self.assertIn("Second", src)
        self.assertIn("sub", src)

    def test_loose_text_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _epub_with_chapter(tmp, XHTML11 % (b"utf-8",
                                      b"<blockquote>Opening line<p>Second</p></blockquote>"))
            _, _, out, _ = _translate(path, FakeLLM(), tmp)
            with zipfile.ZipFile(out) as z:
                ch = z.read("c.xhtml").decode()
            self.assertIn("<blockquote><span>РУ Opening line</span><p>РУ Second</p></blockquote>", ch)

    def test_nav_link_not_wrapped(self):
        body = b'<ol><li><a href="#a">Part One</a><ol><li><a href="#b">Ch 1</a></li></ol></li></ol>'
        with tempfile.TemporaryDirectory() as tmp:
            path = _epub_with_chapter(tmp, XHTML11 % (b"utf-8", body))
            _, _, out, _ = _translate(path, FakeLLM(), tmp)
            with zipfile.ZipFile(out) as z:
                ch = z.read("c.xhtml").decode()
        self.assertIn('<li><a href="#a">РУ Part One</a><ol>', ch)
        self.assertNotIn("<span>", ch)


class ForeignWordsTests(unittest.TestCase):
    """Смешение языков: «Чего вы надеетесьlearn от экипажа…» — повтор, иначе пометка mixed."""

    LEAK = "[1] Он ещё ждал подтверждения, когда позади раздался холодный голос: чего вы надеетесь learn?"
    CLEAN = "[1] Он ещё ждал подтверждения, когда позади раздался холодный голос: что вы надеетесь узнать?"

    def test_detector(self):
        from booktr.config import foreign_words
        self.assertEqual(foreign_words("Чего вы надеетесьlearn от экипажа, руководство surely не доверило бы.",
                                       "ru"), ["learn", "surely"])
        self.assertEqual(foreign_words("Корабли флота, все вспомогательные.populateировали свои запасы сырья.", "ru"),
                         ["populate"])
        self.assertEqual(foreign_words("Спустя почти век войны мысль о pleasure-поездках казалась странной.", "ru"),
                         ["pleasure"])
        # имена и корабли с заглавной, сайты, почта — не ошибка; короткий/нерусский абзац не проверяем
        self.assertEqual(foreign_words("Корабль Dauntless и iPhone капитана, сайт www.sfreviews.net, a@b.ru",
                                       "ru"), [])
        self.assertEqual(foreign_words("РУ He never knew John", "ru"), [])
        # аббревиатуры, единицы после чисел, файлы, латинские обороты — тоже не ошибка
        self.assertEqual(foreign_words("Капитан сказал, что NASA и USB-кабель на месте, скорость 60 mph, "
                                       "3000 rpm, файл config.json, e-mail, и т.д., etc., это de facto так.",
                                       "ru"), [])
        self.assertEqual(foreign_words("The captain smiled and сказал nothing to the lieutenant.", "en"),
                         ["сказал"])
        self.assertEqual(foreign_words("Er sagte nichts und ging weg.", "de"), [])

    def _run(self, replies, tmp, glossary=None):
        from booktr.glossary import Glossary

        class Scripted(FakeLLM):
            def __init__(self):
                super().__init__()
                self.prompts = []

            def chat(self, messages, max_tokens, temperature=None):
                self.prompts.append(messages[-1]["content"])
                return replies[min(len(self.prompts), len(replies)) - 1]

        llm = Scripted()
        cache = Cache(Path(tmp) / "c.sqlite", "en", "ru")
        tr = Translator(llm, cache, "en", "ru", 200, Glossary(glossary or []))
        seg = inline.extract(etree.fromstring(
            "<p>He was still waiting when a cool voice asked: what do you hope to learn?</p>"), lambda e: False)
        tr.translate_group([seg], [])
        row = cache.db.execute("SELECT translation, status FROM tr").fetchone()
        return llm, tr, row

    def test_retry_with_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            llm, tr, row = self._run([self.LEAK, self.CLEAN], tmp)
            self.assertEqual(row, (self.CLEAN[4:], "ok"))
            self.assertIn("foreign words in the text (learn)", llm.prompts[1])
            self.assertEqual(tr.warnings, 0)

    def test_keeps_mixed_translation_instead_of_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            llm, tr, row = self._run([self.LEAK], tmp)
            self.assertEqual(row, (self.LEAK[4:], "mixed"))
            self.assertEqual(tr.warnings, 1)

    def test_glossary_words_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            llm, tr, row = self._run([self.LEAK], tmp, [{"src": "learn", "tgt": "learn"}])
            self.assertEqual(row[1], "ok")
            self.assertEqual(len(llm.prompts), 1)

    def test_check_reports_foreign(self):
        from booktr.check import check_pair
        probs = check_pair(3, "What do you hope to learn from the crew of a merchant ship?",
                           "Чего вы надеетесь learn от экипажа торгового корабля?", None, None, "latin", "cyr")
        self.assertEqual([p.kind for p in probs], ["foreign"])


class ProviderTests(unittest.TestCase):
    """Облачные провайдеры (OpenRouter, DeepSeek, OpenCode Zen…): OpenAI-совместимый API."""

    def _ok(self):
        from unittest import mock
        resp = mock.Mock(status_code=200, text="", headers={})
        resp.json.return_value = {"choices": [{"message": {"content": "[1] ok"}, "finish_reason": "stop"}]}
        return resp

    def _cloud(self):
        from unittest import mock
        import requests
        from booktr.llm import LLM
        llm = LLM("https://api.example.com/v1/chat/completions", api_key="sk-test", model="vendor/model")
        not_found = mock.Mock(status_code=404)
        not_found.raise_for_status.side_effect = requests.HTTPError("404")
        with mock.patch.object(llm.session, "get", return_value=not_found):
            self.assertFalse(llm.is_llama_server)
            self.assertIsNone(llm.n_ctx())
        return llm

    def test_cloud_payload_standard_fields_key_and_model(self):
        from unittest import mock
        llm = self._cloud()
        with mock.patch.object(llm.session, "post", return_value=self._ok()) as post:
            self.assertEqual(llm.chat([{"role": "user", "content": "x"}], 10), "[1] ok")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "vendor/model")
        self.assertNotIn("repeat_penalty", payload)
        self.assertNotIn("chat_template_kwargs", payload)
        self.assertEqual(llm.session.headers["Authorization"], "Bearer sk-test")

    def test_rate_limit_retried(self):
        from unittest import mock
        llm = self._cloud()
        limited = mock.Mock(status_code=429, text="rate limit", headers={"Retry-After": "1"})
        with mock.patch.object(llm.session, "post", side_effect=[limited, self._ok()]), \
                mock.patch("booktr.llm.time.sleep") as sleep:
            self.assertEqual(llm.chat([{"role": "user", "content": "x"}], 10), "[1] ok")
        sleep.assert_called_once_with(1)

    def test_bad_key_clear_error(self):
        from unittest import mock
        from booktr.llm import LLMError
        llm = self._cloud()
        denied = mock.Mock(status_code=401, text="invalid api key", headers={})
        with mock.patch.object(llm.session, "post", return_value=denied):
            with self.assertRaisesRegex(LLMError, "BOOKTR_API_KEY"):
                llm.chat([{"role": "user", "content": "x"}], 10)

    def test_error_with_status_200(self):
        from unittest import mock
        from booktr.llm import LLMError
        llm = self._cloud()
        resp = mock.Mock(status_code=200, text="", headers={})
        resp.json.return_value = {"error": {"message": "model not found"}}
        with mock.patch.object(llm.session, "post", return_value=resp):
            with self.assertRaisesRegex(LLMError, "model not found"):
                llm.chat([{"role": "user", "content": "x"}], 10)

    def _resp(self, code, body="", headers=None, json_body=None):
        from unittest import mock
        import requests
        r = mock.Mock(status_code=code, text=body, headers=headers or {})
        if code >= 400:
            r.raise_for_status.side_effect = requests.HTTPError(str(code))
        r.json.return_value = json_body if json_body is not None else {}
        return r

    def test_loading_server_is_rechecked(self):
        """llama-server грузит модель (503) или ещё не запущен — не запоминаем «это не llama-server»."""
        from unittest import mock
        import requests
        from booktr.llm import LLM
        llm = LLM("http://localhost:1/v1/chat/completions", api_key="k")
        up = self._resp(200, json_body={"default_generation_settings": {"n_ctx": 8192}})
        with mock.patch.object(llm.session, "get",
                               side_effect=[requests.ConnectionError(), self._resp(503, "Loading model"), up]):
            self.assertFalse(llm.is_llama_server)
            self.assertFalse(llm.is_llama_server)
            self.assertTrue(llm.is_llama_server)
            self.assertEqual(llm.n_ctx(), 8192)

    def test_payload_rebuilt_after_server_comes_up(self):
        from unittest import mock
        import requests
        from booktr.llm import LLM
        llm = LLM("http://localhost:1/v1/chat/completions", api_key="k")
        up = self._resp(200, json_body={"n_ctx": 8192})
        with mock.patch.object(llm.session, "get", side_effect=[requests.ConnectionError(), up]), \
                mock.patch.object(llm.session, "post", side_effect=[requests.ConnectionError(), self._ok()]) as post, \
                mock.patch("booktr.llm.time.sleep"):
            llm.chat([{"role": "user", "content": "x"}], 10)
        self.assertNotIn("chat_template_kwargs", post.call_args_list[0].kwargs["json"])
        self.assertIn("chat_template_kwargs", post.call_args_list[1].kwargs["json"])

    def test_keyless_server_without_props_gets_llama_fields(self):
        """Прокси (llama-swap) или Ollama без /props, без ключа — поля llama-server шлём, как раньше."""
        from unittest import mock
        from booktr import cli, config
        from booktr.llm import LLM
        llm = LLM("http://localhost:8080/v1/chat/completions", model="qwen3")
        with mock.patch.object(llm.session, "get", return_value=self._resp(404)), \
                mock.patch.object(llm.session, "post", return_value=self._ok()) as post:
            llm.chat([{"role": "user", "content": "x"}], 10)
            self.assertFalse(llm.is_cloud)
            self.assertEqual(cli._batch_tokens("auto", llm), config.BATCH_FALLBACK)
        self.assertEqual(post.call_args.kwargs["json"]["chat_template_kwargs"], {"enable_thinking": False})

    def test_bad_retry_after_values(self):
        from booktr.llm import _retry_after
        self.assertEqual(_retry_after("-5", 7), 1)
        self.assertEqual(_retry_after("inf", 7), 7)
        self.assertEqual(_retry_after("nan", 7), 7)
        self.assertEqual(_retry_after("Wed, 21 Oct 2026 07:28:00 GMT", 7), 7)
        self.assertEqual(_retry_after(None, 7), 7)
        self.assertEqual(_retry_after("99999", 7), 300)

    def test_rate_limit_has_own_budget_and_clear_error(self):
        from unittest import mock
        from booktr.llm import LLMError
        llm = self._cloud()
        limited = self._resp(429, "rate limit", {"Retry-After": "1"})
        with mock.patch.object(llm.session, "post", side_effect=[limited] * 10 + [self._ok()]), \
                mock.patch("booktr.llm.time.sleep"):
            self.assertEqual(llm.chat([{"role": "user", "content": "x"}], 10), "[1] ok")
        with mock.patch.object(llm.session, "post", return_value=limited), \
                mock.patch("booktr.llm.time.sleep"):
            with self.assertRaisesRegex(LLMError, "лимит запросов"):
                llm.chat([{"role": "user", "content": "x"}], 10)

    def test_moderation_refusal_splits_instead_of_abort(self):
        from unittest import mock
        from booktr.llm import LLMError, Refused, ContextOverflow
        llm = self._cloud()
        flagged = self._resp(403, '{"error":{"message":"Input was flagged by moderation"}}')
        with mock.patch.object(llm.session, "post", return_value=flagged):
            with self.assertRaises(Refused):
                llm.chat([{"role": "user", "content": "x"}], 10)
        self.assertTrue(issubclass(Refused, ContextOverflow))
        with mock.patch.object(llm.session, "post", return_value=self._resp(403, "insufficient credits")):
            with self.assertRaisesRegex(LLMError, "insufficient credits") as cm:
                llm.chat([{"role": "user", "content": "x"}], 10)
            self.assertNotIsInstance(cm.exception, ContextOverflow)

    def test_max_tokens_limit_becomes_overflow(self):
        from unittest import mock
        from booktr.llm import ContextOverflow
        llm = self._cloud()
        with mock.patch.object(llm.session, "post",
                               return_value=self._resp(400, "max_tokens must be <= 4096")):
            with self.assertRaises(ContextOverflow):
                llm.chat([{"role": "user", "content": "x"}], 6000)

    def test_cloud_batch_size(self):
        from booktr import cli, config
        llm = self._cloud()
        self.assertEqual(cli._batch_tokens("auto", llm), config.BATCH_CLOUD)


class UsageTests(unittest.TestCase):
    def test_usage_counted_from_server_answers(self):
        from unittest import mock
        from booktr.llm import LLM
        llm = LLM("http://localhost:1/v1/chat/completions")
        resp = mock.Mock(status_code=200, text="", headers={})
        resp.json.return_value = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 1000, "completion_tokens": 400}}
        with mock.patch.object(llm.session, "post", return_value=resp):
            llm.chat([{"role": "user", "content": "x"}], 10)
            llm.chat([{"role": "user", "content": "x"}], 10)
        self.assertEqual((llm.stats_prompt_tokens, llm.stats_tokens, llm.stats_requests), (2000, 800, 2))

    def test_report_local_hypothetical_and_cloud_actual(self):
        from types import SimpleNamespace
        from unittest import mock
        from booktr import cli, config
        llm = SimpleNamespace(stats_prompt_tokens=2_000_000, stats_tokens=1_000_000, stats_requests=500,
                              is_cloud=False)
        with mock.patch.object(config, "PRICE_IN", 0.30), mock.patch.object(config, "PRICE_OUT", 1.20):
            local = cli._usage_report(llm)
            self.assertIn("отправлено 2 000 000, получено 1 000 000", local)
            self.assertIn("если бы переводили", local)
            self.assertIn("$1.80", local)  # 2×0.30 + 1×1.20
            llm.is_cloud = True
            self.assertIn("стоимость", cli._usage_report(llm))
        self.assertIn("кэша", cli._usage_report(SimpleNamespace(stats_requests=0)))


class CompareTests(unittest.TestCase):
    def test_compare_folder_has_own_cache_and_shared_glossary(self):
        import shutil
        from unittest import mock
        from booktr import cli
        with tempfile.TemporaryDirectory() as tmp:
            books = Path(tmp) / "books"
            books.mkdir()
            shutil.copy(SAMPLES / "sample.fb2", books / "sample.fb2")
            (books / "sample.ru.glossary.json").write_text('{"terms": []}', encoding="utf-8")
            with mock.patch.object(cli, "BOOKS_DIR", books), \
                    mock.patch.object(cli, "LLM", lambda *a, **k: FakeLLM()), \
                    mock.patch.object(cli, "_batch_tokens", lambda v, llm: 200):
                code = cli.main(["translate", str(books / "sample.fb2"), "--compare", "qwen4", "--no-pause"])
                self.assertEqual(code, 0)
                cdir = books / "compare" / "qwen4"
                self.assertTrue((cdir / "sample.ru.fb2").exists())
                self.assertTrue((cdir / "sample.ru.cache.sqlite").exists())
                self.assertFalse((books / "sample.ru.cache.sqlite").exists())
                self.assertFalse((cdir / "sample.ru.glossary.json").exists())
                self.assertEqual(cli.main(["translate", "sample.fb2", "--compare", "../x", "--no-pause"]), 1)


if __name__ == "__main__":
    unittest.main()
