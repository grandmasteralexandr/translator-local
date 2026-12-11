"""Механическая типографика перевода при сборке книги (кэш не меняется).

Модель иногда непоследовательна: то “…”, то "…", то выделяет мысли *звёздочками* как в markdown.
Такие вещи надёжнее исправить кодом, чем просить в промпте.
"""
from __future__ import annotations

import re

from .inline import SPLIT_RE

# *мысль* или **важно** — markdown-выделение, которого в книге быть не должно
MARKDOWN_RE = re.compile(r"(?<![\w*])\*{1,2}(?=\S)([^*\n]+?)(?<=\S)\*{1,2}(?![\w*])")
APOSTROPHE_RE = re.compile(r"(?<=[^\W\d_])'(?=[^\W\d_])")  # don't, Gerardo's
OPENING_AFTER = set(" \t\n([{—–-\x00")  # \x00 — граница метки

SMART_QUOTES = {"en": ("“", "”", "’")}


def _smart_double(text: str, open_q: str, close_q: str) -> str:
    """Прямые " → открывающие/закрывающие по предыдущему символу."""
    out = []
    for i, ch in enumerate(text):
        if ch == '"':
            ch = open_q if i == 0 or text[i - 1] in OPENING_AFTER else close_q
        out.append(ch)
    return "".join(out)


def normalize(text: str, tgt: str) -> str:
    """Применяется к тексту абзаца с метками <tN> — метки не затрагиваются."""
    parts = SPLIT_RE.split(text)
    plain_idx = [i for i, p in enumerate(parts) if not SPLIT_RE.fullmatch(p)]
    # markdown-звёздочки — для всех языков
    for i in plain_idx:
        parts[i] = MARKDOWN_RE.sub(r"\1", parts[i])
    quotes = SMART_QUOTES.get(tgt.lower())
    if quotes:
        open_q, close_q, apos = quotes
        # кавычки считаем по всему абзацу сразу (кавычка может открываться до метки и закрываться после)
        joined = "\x00".join(parts[i] for i in plain_idx)
        if joined.count('"') % 2 == 0:  # непарные не трогаем — не угадать, где какая
            joined = _smart_double(joined, open_q, close_q)
        joined = APOSTROPHE_RE.sub(apos, joined)
        for i, piece in zip(plain_idx, joined.split("\x00")):
            parts[i] = piece
    return "".join(parts)
