"""Проверка готового перевода: booktr check оригинал перевод.

Только читает обе книги и печатает отчёт — ничего не меняет и к модели не обращается.
Работает с переводом, сделанным любой программой, если структура книги сохранена.
"""
from __future__ import annotations

import difflib
import re
import sys
from collections import Counter
from dataclasses import dataclass, field

from . import config
from .formats import open_book
from .inline import localname

# Служебные метки и теги, которые не должны быть видны в тексте книги
JUNK_RE = re.compile(r"</?t\d+\s*/?>|&lt;|&gt;|</?(?:emphasis|strong|p|a|i|b|em)\b[^>]*>|^\s*\[\d+\]\s")
DASH_DIALOGUE_RE = re.compile(r"^\s*[-–—]\s*\S")
WORD_RE = re.compile(r"[^\W\d_]{3,}")
COUNTED = ("image", "img", "a", "section", "poem", "table", "epigraph", "cite", "sup")


@dataclass
class Problem:
    kind: str
    index: int  # номер абзаца в оригинале (с 1)
    src: str
    dst: str


@dataclass
class Report:
    src_count: int = 0
    dst_count: int = 0
    pairs: int = 0
    problems: list[Problem] = field(default_factory=list)
    structure: list[str] = field(default_factory=list)
    elements: list[str] = field(default_factory=list)
    src_script: str = ""
    dst_script: str = ""

    def by_kind(self) -> dict[str, list[Problem]]:
        d: dict[str, list[Problem]] = {}
        for p in self.problems:
            d.setdefault(p.kind, []).append(p)
        return d


KINDS = {
    "untranslated": "остался на языке оригинала",
    "same": "совпадает с оригиналом",
    "empty": "пустой в переводе",
    "short": "подозрительно короткий (пропуск или слияние абзацев?)",
    "long": "подозрительно длинный (лишний текст, слияние?)",
    "duplicate": "повторяет предыдущий абзац",
    "junk": "служебные метки/теги видны как текст",
    "dash": "диалог с тире в английском тексте",
}


def _script(texts: list[str]) -> str:
    share = config.cyr_share(" ".join(texts))
    if share is None:
        return "?"
    return "cyr" if share > 0.5 else "latin"


def _signature(seg) -> tuple:
    """Что обычно не меняется при переводе: тип блока, числа, количество сносок/картинок."""
    return (localname(seg.elem), tuple(re.findall(r"\d+", _visible(seg.elem))), len(seg.opaque))


def _visible(elem) -> str:
    return re.sub(r"[ \t\r\n]+", " ", "".join(elem.itertext())).strip()


def _count_elements(book) -> Counter:
    roots = []
    if hasattr(book, "trees"):
        roots = [t.getroot() for t in book.trees.values()]
    elif hasattr(book, "root"):
        roots = [book.root]
    c = Counter()
    for r in roots:
        for el in r.iter():
            name = localname(el)
            if name in COUNTED:
                c[name] += 1
    return c


def _name_like(text: str) -> bool:
    """Имена, названия, ISBN — почти без обычных слов со строчной буквы."""
    return sum(1 for w in WORD_RE.findall(text) if w[0].islower()) <= 1


def check_pair(i: int, s: str, d: str, prev_s: str | None, prev_d: str | None,
               src_script: str, dst_script: str) -> list[Problem]:
    out = []

    def add(kind):
        out.append(Problem(kind, i, s, d))

    if not d.strip():
        add("empty")
        return out
    if JUNK_RE.search(d):
        add("junk")
    if prev_d is not None and d == prev_d and s != prev_s:
        add("duplicate")
    meaningful = len(s) >= 15 and not _name_like(s)
    if {src_script, dst_script} == {"cyr", "latin"}:
        # Кириллица ↔ латиница: видно по буквам, остался ли текст на языке оригинала
        # → русский: латинские имена и ISBN допустимы; → английский: кириллицы быть не должно вовсе
        share = config.cyr_share(d)
        letters = sum(1 for c in d if c.isalpha())
        if share is not None and (
                (dst_script == "cyr" and share == 0 and meaningful)
                or (dst_script == "latin" and share > 0.5 and letters >= 4)):
            add("untranslated")
    elif meaningful and d == s:
        add("same")
    if len(s) >= 40:
        ratio = len(d) / len(s)
        low = 0.08 if dst_script == "?" else 0.35
        if ratio < low:
            add("short")
        elif ratio > 3.0:
            add("long")
    if dst_script == "latin" and src_script == "cyr" and DASH_DIALOGUE_RE.match(d):
        add("dash")
    return out


def check_books(src_path, dst_path) -> Report:
    src_book, dst_book = open_book(src_path), open_book(dst_path)
    src_segs, dst_segs = src_book.segments(), dst_book.segments()
    rep = Report(src_count=len(src_segs), dst_count=len(dst_segs))
    # Текст как его увидит читатель (с сохранёнными в книге «метками», если они там остались)
    src_text = [_visible(s.elem) for s in src_segs]
    dst_text = [_visible(s.elem) for s in dst_segs]
    rep.src_script, rep.dst_script = _script(src_text), _script(dst_text)

    # Сопоставляем абзацы. При одинаковом числе — по порядку; иначе выравниваем по «подписям»
    pairs: list[tuple[int, int]] = []
    if len(src_segs) == len(dst_segs):
        pairs = [(i, i) for i in range(len(src_segs))]
    else:
        sm = difflib.SequenceMatcher(a=[_signature(s) for s in src_segs],
                                     b=[_signature(s) for s in dst_segs], autojunk=False)
        for op, a1, a2, b1, b2 in sm.get_opcodes():
            if op == "equal" or (op == "replace" and a2 - a1 == b2 - b1):
                pairs.extend(zip(range(a1, a2), range(b1, b2)))
            elif op == "delete":
                rep.structure.append(f"в переводе нет абзацев {a1 + 1}–{a2} оригинала: «{src_text[a1][:80]}»")
            elif op == "insert":
                rep.structure.append(f"в переводе лишние абзацы {b1 + 1}–{b2} (после абзаца {a1} оригинала): "
                                     f"«{dst_text[b1][:80]}»")
            else:
                rep.structure.append(f"абзацы {a1 + 1}–{a2} оригинала ↔ {b1 + 1}–{b2} перевода не совпадают "
                                     f"по структуре: «{src_text[a1][:60]}» ↔ «{dst_text[b1][:60]}»")
    rep.pairs = len(pairs)

    prev = None
    for si, di in pairs:
        s, d = src_text[si], dst_text[di]
        prev_s = src_text[prev[0]] if prev else None
        prev_d = dst_text[prev[1]] if prev else None
        rep.problems.extend(check_pair(si + 1, s, d, prev_s, prev_d, rep.src_script, rep.dst_script))
        prev = (si, di)

    # Сноски, картинки, разделы — по всей книге
    sc, dc = _count_elements(src_book), _count_elements(dst_book)
    for name in COUNTED:
        if sc[name] != dc[name]:
            rep.elements.append(f"<{name}>: в оригинале {sc[name]}, в переводе {dc[name]}")
    return rep


def print_report(rep: Report, src_name: str, dst_name: str, examples: int = 5) -> int:
    w = sys.stdout.write
    scripts = {"cyr": "кириллица", "latin": "латиница", "?": "не определено"}
    w(f"Оригинал: {src_name} — {rep.src_count} абзацев ({scripts.get(rep.src_script, rep.src_script)})\n")
    w(f"Перевод:  {dst_name} — {rep.dst_count} абзацев ({scripts.get(rep.dst_script, rep.dst_script)})\n\n")

    total = 0
    if rep.structure:
        total += len(rep.structure)
        w(f"✗ Структура не совпадает ({len(rep.structure)}):\n")
        for line in rep.structure[:examples]:
            w(f"    {line}\n")
        w("\n")
    else:
        w("✓ Количество и порядок абзацев совпадают\n")
    if rep.elements:
        total += len(rep.elements)
        w("✗ Различается число элементов (сноски, картинки, разделы):\n")
        for line in rep.elements:
            w(f"    {line}\n")
        w("\n")
    else:
        w("✓ Сноски, картинки и разделы на месте\n")

    groups = rep.by_kind()
    for kind, title in KINDS.items():
        items = groups.get(kind, [])
        if not items:
            continue
        total += len(items)
        w(f"\n✗ {title}: {len(items)}\n")
        for p in items[:examples]:
            w(f"    #{p.index}\n      оригинал: {p.src[:150]}\n      перевод:  {p.dst[:150]}\n")
        if len(items) > examples:
            w(f"    … и ещё {len(items) - examples}\n")

    w("\n")
    if total == 0:
        w(f"Проблем не найдено ({rep.pairs} абзацев проверено).\n")
        return 0
    w(f"Найдено проблем: {total}.\n")
    return 1
