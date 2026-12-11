"""Нарезка абзацев на пакеты примерно заданного размера (абзац никогда не режется)."""
from __future__ import annotations

import re

from .config import estimate_tokens

SENTENCE_RE = re.compile(r"(?<=[.!?…»\"”])\s+(?=\S)")


def make_batches(items: list, text_of, limit: int) -> list[list]:
    """items — что угодно; text_of(item) -> строка. Пакет набирается, пока не превысит limit."""
    batches: list[list] = []
    cur: list = []
    size = 0
    for it in items:
        t = estimate_tokens(text_of(it))
        if cur and size + t > limit:
            batches.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += t
    if cur:
        batches.append(cur)
    return batches


def split_sentences(text: str, limit: int) -> list[str]:
    """Для огромного абзаца: куски из целых предложений размером ~limit токенов."""
    sentences = SENTENCE_RE.split(text)
    return [" ".join(b) for b in make_batches(sentences, lambda s: s, limit)]
