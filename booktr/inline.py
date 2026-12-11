"""Превращение блока XML в текст с метками и обратно.

<p>Он <emphasis>тихо</emphasis> сказал<a l:href="#n1">[1]</a></p>
  -> "Он <t1>тихо</t1> сказал<t2/>"

Парные метки <tN>…</tN> — форматирование, текст внутри переводится.
Одиночные <tN/> — непереводимые объекты (сноски, картинки, код), вставляются как есть.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Callable

from lxml import etree

MARKER_RE = re.compile(r"<(/?)t(\d+)(/?)>")
SPLIT_RE = re.compile(r"(</?t\d+/?>)")
WS_RE = re.compile(r"[ \t\r\n]+")  # без \xa0: неразрывные пробелы сохраняем
LETTER_RE = re.compile(r"[^\W\d_]")
# Неточные варианты меток, которые иногда пишет модель: <t1 />, < T1 >, </t1 >, <t 1/>
LOOSE_MARKER_RE = re.compile(r"<\s*(/?)\s*[tT]\s*(\d+)\s*(/?)\s*>")


def localname(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    return etree.QName(el).localname


def has_letters(text: str) -> bool:
    return bool(LETTER_RE.search(text or ""))


@dataclass
class Segment:
    elem: etree._Element
    source: str
    templates: dict[int, etree._Element] = field(default_factory=dict)
    opaque: set[int] = field(default_factory=set)
    translation: str | None = None

    @property
    def plain(self) -> str:
        return strip_markers(self.source)


def normalize_markers(text: str) -> str:
    """Приводит неточные варианты меток к каноническому виду <tN>, </tN>, <tN/>."""
    return LOOSE_MARKER_RE.sub(lambda m: f"<{m.group(1)}t{m.group(2)}{m.group(3)}>", text)


def strip_markers(text: str) -> str:
    return WS_RE.sub(" ", MARKER_RE.sub("", text)).strip()


def _shallow(el):
    t = copy.deepcopy(el)
    for ch in list(t):
        t.remove(ch)
    t.text = None
    t.tail = None
    return t


def extract(elem, is_opaque: Callable[[etree._Element], bool]) -> Segment | None:
    """Строит сегмент из блока. None, если переводить нечего."""
    parts: list[str] = []
    templates: dict[int, etree._Element] = {}
    opaque: set[int] = set()
    counter = 0

    def walk(el):
        nonlocal counter
        for ch in el:
            if not isinstance(ch.tag, str):  # комментарии, инструкции
                parts.append(ch.tail or "")
                continue
            counter += 1
            n = counter
            text_inside = "".join(ch.itertext())
            if is_opaque(ch) or not has_letters(text_inside):
                t = copy.deepcopy(ch)
                t.tail = None
                templates[n] = t
                opaque.add(n)
                parts.append(f"<t{n}/>")
            else:
                templates[n] = _shallow(ch)
                parts.append(f"<t{n}>")
                parts.append(ch.text or "")
                walk(ch)
                parts.append(f"</t{n}>")
            parts.append(ch.tail or "")

    parts.append(elem.text or "")
    walk(elem)
    source = WS_RE.sub(" ", "".join(parts)).strip()
    if not has_letters(strip_markers(source)):
        return None
    return Segment(elem=elem, source=source, templates=templates, opaque=opaque)


def check(text: str, seg: Segment) -> bool:
    """Проверяет, что в переводе все метки на месте и правильно вложены."""
    seen_open: set[int] = set()
    seen_self: set[int] = set()
    stack: list[int] = []
    for m in MARKER_RE.finditer(text):
        closing, n, selfclose = m.group(1) == "/", int(m.group(2)), m.group(3) == "/"
        if n not in seg.templates:
            return False
        if selfclose:
            if closing or n not in seg.opaque or n in seen_self:
                return False
            seen_self.add(n)
        elif closing:
            if not stack or stack[-1] != n:
                return False
            stack.pop()
        else:
            if n in seg.opaque or n in seen_open:
                return False
            seen_open.add(n)
            stack.append(n)
    if stack:
        return False
    paired = set(seg.templates) - seg.opaque
    return seen_open == paired and seen_self == seg.opaque


def repair(text: str, seg: Segment) -> str:
    """Запасной вариант: оставляет уцелевшие правильно вложенные теги, убирает остальные.

    Непереводимые объекты (сноски, картинки) не теряются: пропавшие дописываются в конец.
    """
    text = normalize_markers(text)
    toks = list(MARKER_RE.finditer(text))
    opens: dict[int, int] = {}
    closes: dict[int, int] = {}
    for m in toks:
        n = int(m.group(2))
        if m.group(3) or n not in seg.templates or n in seg.opaque:
            continue
        d = closes if m.group(1) else opens
        d[n] = d.get(n, 0) + 1
    keep = {n for n in opens if opens[n] == 1 and closes.get(n) == 1}

    while True:  # убираем пары, которые нарушают вложенность
        stack: list[int] = []
        bad = None
        for m in toks:
            n = int(m.group(2))
            if m.group(3) or n not in keep:
                continue
            if not m.group(1):
                stack.append(n)
            elif not stack or stack[-1] != n:
                bad = {n} | ({stack[-1]} if stack else set())
                break
            else:
                stack.pop()
        if bad is None and stack:
            bad = set(stack)
        if not bad:
            break
        keep -= bad

    used: set[int] = set()

    def sub(m):
        n = int(m.group(2))
        if m.group(3):
            if n in seg.opaque and n not in used and not m.group(1):
                used.add(n)
                return m.group(0)
            return ""
        return m.group(0) if n in keep else ""

    out = MARKER_RE.sub(sub, text)
    missing = [n for n in sorted(seg.opaque) if n not in used]
    if missing:
        out = out.rstrip() + "".join(f"<t{n}/>" for n in missing)
    return WS_RE.sub(" ", out).strip()


def apply(seg: Segment, text: str) -> None:
    """Записывает перевод (с валидными метками) обратно в XML-элемент."""
    elem = seg.elem
    for ch in list(elem):
        elem.remove(ch)
    elem.text = None
    stack: list[list] = [[elem, None]]  # [родитель, последний ребёнок]

    def add_text(s: str):
        if not s:
            return
        parent, last = stack[-1]
        if last is None:
            parent.text = (parent.text or "") + s
        else:
            last.tail = (last.tail or "") + s

    for tok in SPLIT_RE.split(text):
        m = MARKER_RE.fullmatch(tok)
        if not m:
            add_text(tok)
            continue
        closing, n, selfclose = m.group(1) == "/", int(m.group(2)), m.group(3) == "/"
        if closing:
            stack.pop()
            continue
        new = copy.deepcopy(seg.templates[n])
        stack[-1][0].append(new)
        stack[-1][1] = new
        if not selfclose:
            stack.append([new, None])
