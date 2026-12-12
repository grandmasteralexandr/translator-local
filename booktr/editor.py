"""Второй проход — литературная редактура черновика (флаг --edit-pass).

Редактор видит оригинал и черновой перевод и делает текст естественнее. Правка проверяется так же
строго, как перевод (номера, метки, язык), плюс защита от «переписывания»: если правка слишком
далеко ушла от черновика, остаётся черновик. Черновики (кэш перевода) не изменяются.
"""
from __future__ import annotations

import difflib
import re
import sys
import time

from . import inline, prompts, typography
from .cache import EditCache
from .config import estimate_tokens
from .inline import Segment
from .llm import ContextOverflow
from .segmenter import make_batches
from .translator import Translator, _fmt_time, parse_numbered

WORDS_RE = re.compile(r"\w+")

# Пределы «допустимой» правки относительно черновика
MIN_SIMILARITY = 0.35   # доля общих слов (по порядку); меньше — это уже не правка, а другой текст
LENGTH_RANGE = (0.6, 1.6)


LABEL_RE = re.compile(r"^(?:polished|draft|edited|final|translation|original)\s*(?:text|version)?\s*:\s*", re.I)
BARE_MARKER_RE = re.compile(r"^[ \t]*\[(\d+)\][ \t]*\n+(?![ \t]*\[\d+\])", re.M)


def normalize_reply(reply: str) -> str:
    """«[1]\nтекст» → «[1] текст»; убирает подписи «Polished:», «Draft:» в начале абзаца."""
    reply = BARE_MARKER_RE.sub(r"[\1] ", reply)
    lines = []
    for line in reply.splitlines():
        m = re.match(r"^(\s*\[\d+\]\s*)(.*)$", line)
        if m:
            line = m.group(1) + LABEL_RE.sub("", m.group(2))
        lines.append(line)
    return "\n".join(lines)


def similarity(a: str, b: str) -> float:
    wa = WORDS_RE.findall(inline.strip_markers(a).lower())
    wb = WORDS_RE.findall(inline.strip_markers(b).lower())
    if not wa or not wb:
        return 0.0
    return difflib.SequenceMatcher(a=wa, b=wb, autojunk=False).ratio()


class Editor:
    def __init__(self, tr: Translator):
        self.tr = tr
        self.cache = EditCache(tr.cache.db, tr.src, tr.tgt)
        self.system = prompts.edit_system(tr.src, tr.tgt)
        self.rejected = 0
        self.changed = 0

    def acceptable(self, seg: Segment, draft: str, edited: str) -> bool:
        if not inline.check(edited, seg) or not self.tr.looks_ok(seg, edited):
            return False
        if edited == draft:
            return True
        if self.tr.tgt.lower() == "en" and any(q in edited and q not in draft for q in "«»„"):
            return False  # редактор «вернул» русские кавычки в английский текст
        if len(self.tr.foreign(edited)) > len(self.tr.foreign(draft)):
            return False  # редактор добавил слова другого языка
        ld, le = len(inline.strip_markers(draft)), len(inline.strip_markers(edited))
        if ld >= 20 and not (LENGTH_RANGE[0] <= le / ld <= LENGTH_RANGE[1]):
            return False
        return similarity(draft, edited) >= MIN_SIMILARITY

    def call(self, segs: list[Segment], drafts: list[str], ctx: list[str]) -> str:
        originals = [s.source for s in segs]
        glossary = self.tr.glossary.for_text(inline.strip_markers("\n".join(originals)))
        user = prompts.edit_user(originals, drafts, glossary, ctx)
        max_tokens = int(estimate_tokens("\n".join(drafts)) * 1.6) + 300
        return self.tr.llm.chat([{"role": "system", "content": self.system}, {"role": "user", "content": user}],
                                max_tokens=max_tokens, temperature=0.4)

    def store(self, seg: Segment, draft: str, edited: str | None) -> None:
        if edited is None:
            self.cache.put(seg.source, draft, draft, "kept-draft")
            self.rejected += 1
            return
        self.cache.put(seg.source, draft, edited, "ok")
        if edited != draft:
            self.changed += 1

    def edit_group(self, segs: list[Segment], drafts: list[str], ctx: list[str]) -> None:
        for attempt in range(2):
            try:
                reply = self.call(segs, drafts, ctx)
            except ContextOverflow:
                break
            parsed = parse_numbered(normalize_reply(reply), len(segs))
            if parsed is None:
                continue
            bad = []
            for s, d, e in zip(segs, drafts, parsed):
                if self.acceptable(s, d, e):
                    self.store(s, d, e)
                else:
                    bad.append((s, d))
            for s, d in bad:
                self.edit_one(s, d, ctx)
            return
        if len(segs) == 1:
            self.store(segs[0], drafts[0], None)
            return
        mid = len(segs) // 2
        self.edit_group(segs[:mid], drafts[:mid], ctx)
        self.edit_group(segs[mid:], drafts[mid:], ctx)

    def edit_one(self, seg: Segment, draft: str, ctx: list[str]) -> None:
        try:
            parsed = parse_numbered(normalize_reply(self.call([seg], [draft], ctx)), 1)
        except ContextOverflow:
            parsed = None
        if parsed and self.acceptable(seg, draft, parsed[0]):
            self.store(seg, draft, parsed[0])
        else:
            self.store(seg, draft, None)  # правка не прошла проверки — оставляем черновик

    def final(self, seg: Segment) -> str | None:
        """Итоговый текст абзаца: правка, если есть, иначе черновик."""
        draft = self.tr.cache.get(seg.source)
        if draft is None:
            return None
        return self.cache.get(seg.source, draft) or draft

    def run(self, segs: list[Segment]) -> None:
        todo = []
        for s in segs:
            draft = self.tr.cache.get(s.source)
            if draft is None or draft == s.source:  # не переведён или оставлен как есть (ISBN, уже на языке)
                continue
            if self.cache.get(s.source, draft) is None:
                todo.append((s, draft))
        if not todo:
            print("Редактура: всё уже отредактировано.", file=sys.stderr)
            return
        index = {id(s): i for i, s in enumerate(segs)}
        # во входе и оригинал, и черновик — поэтому пакет вдвое меньше
        batches = make_batches(todo, lambda p: p[0].source + p[1], self.tr.batch_tokens)
        total = sum(estimate_tokens(s.source + d) for s, d in todo)
        done, t0 = 0, time.time()
        print(f"Редактура: {len(todo)} абзацев, {len(batches)} пакетов", file=sys.stderr)
        for bi, batch in enumerate(batches, 1):
            first = index[id(batch[0][0])]
            ctx = []
            i = first - 1
            while i >= 0 and len(ctx) < 2:
                t = self.final(segs[i])
                if t:
                    ctx.insert(0, inline.strip_markers(t))
                i -= 1
            self.edit_group([s for s, _ in batch], [d for _, d in batch], ctx)
            self.tr.cache.commit()
            done += sum(estimate_tokens(s.source + d) for s, d in batch)
            elapsed = time.time() - t0
            eta = elapsed / done * (total - done) if done else 0
            print(f"[ред. {bi}/{len(batches)}] {100 * done / max(total, 1):5.1f}% | "
                  f"прошло {_fmt_time(elapsed)} | осталось ~{_fmt_time(eta)}", file=sys.stderr, flush=True)
        print(f"Редактура: изменено {self.changed}, без изменений {len(todo) - self.changed - self.rejected}, "
              f"правка отклонена (оставлен черновик) {self.rejected}", file=sys.stderr)

    def apply_all(self, segs: list[Segment]) -> tuple[int, int]:
        applied = missing = 0
        for s in segs:
            t = self.final(s)
            if t is None:
                missing += 1
                continue
            t = typography.normalize(t, self.tr.tgt)
            if not inline.check(t, s):
                t = inline.repair(t, s)
            inline.apply(s, t)
            applied += 1
        return applied, missing
