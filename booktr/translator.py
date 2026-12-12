"""Основной цикл перевода: пакеты → запрос → разбор → проверка → кэш."""
from __future__ import annotations

import re
import sys
import time

from . import config, inline, prompts, typography
from .cache import Cache
from .config import estimate_tokens
from .glossary import Glossary
from .inline import Segment
from .llm import LLM, ContextOverflow
from .segmenter import make_batches, split_sentences

NUM_RE = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")
CYR_RE = re.compile(r"[а-яА-ЯёЁіїєґІЇЄҐўЎ]")
WORD_RE = re.compile(r"[^\W\d_]{3,}")
COMPACT_LANGS = {"zh", "ja", "ko"}  # иероглифы: перевод в символах в 3-5 раз короче


def parse_numbered(reply: str, n: int) -> list[str] | None:
    """Разбирает ответ «[1] …\n[2] …». None — если ответ не по формату.

    Абзацы исходника всегда однострочные, поэтому любая строка без номера после первого
    номера — это лишнее (пояснения модели и т.п.): такой ответ отклоняется и переспрашивается.
    Строки до первого номера («Вот перевод:») просто отбрасываются.
    """
    res: dict[int, str] = {}
    lines = [ln for ln in reply.splitlines() if ln.strip()]
    if n == 1 and len(lines) == 1 and not NUM_RE.match(lines[0]):
        return [inline.normalize_markers(lines[0].strip())]
    for line in lines:
        m = NUM_RE.match(line)
        if m:
            cur = int(m.group(1))
            if cur in res:
                return None
            res[cur] = m.group(2)
        elif res:
            return None
    if sorted(res) != list(range(1, n + 1)):
        return None
    return [inline.normalize_markers(res[i].strip()) for i in range(1, n + 1)]


def _fmt_time(sec: float) -> str:
    sec = int(sec)
    h, m = divmod(sec // 60, 60)
    return f"{h}ч {m:02d}м" if h else f"{m}м {sec % 60:02d}с"


class Translator:
    def __init__(self, llm: LLM, cache: Cache, src: str, tgt: str, batch_tokens: int,
                 glossary: Glossary | None = None):
        self.llm = llm
        self.cache = cache
        self.src, self.tgt = src, tgt
        self.batch_tokens = batch_tokens
        self.glossary = glossary or Glossary()
        self.system = prompts.translation_system(src, tgt)
        self.warnings = 0

    # ---------- вспомогательное ----------

    def warn(self, msg: str) -> None:
        self.warnings += 1
        print(f"\n  ! {msg}", file=sys.stderr)

    def looks_ok(self, seg: Segment, text: str) -> bool:
        plain = inline.strip_markers(text)
        src_plain = seg.plain
        if not plain:
            return False
        ratio = 0.3
        if self.tgt in COMPACT_LANGS and self.src not in COMPACT_LANGS:
            ratio = 0.08
        if len(src_plain) >= 20 and len(plain) < ratio * len(src_plain):
            return False  # подозрительно короткий — вероятно, слитые абзацы или пропуск
        # Имена, названия, ISBN почти не содержат обычных слов со строчной буквы —
        # их допустимо оставить как есть. Остальной текст обязан быть переведён.
        name_like = sum(1 for w in WORD_RE.findall(src_plain) if w[0].islower()) <= 1
        if self.src != self.tgt and plain == src_plain:
            return name_like
        if len(src_plain) >= 15 and not name_like and self.still_in_source_script(plain):
            return False  # остался непереведённым
        return True

    def still_in_source_script(self, text: str) -> bool:
        """Перевод между кириллицей и латиницей, а текст всё ещё в письменности оригинала."""
        s, t = config.script_of(self.src), config.script_of(self.tgt)
        share = config.cyr_share(text)
        if share is None or {s, t} != {"cyr", "latin"}:
            return False
        # → кириллица: достаточно, чтобы кириллица была (латинские имена кораблей и т.п. допустимы);
        # → латиница: русского текста не должно быть больше половины
        return share == 0 if t == "cyr" else share > 0.5

    def foreign(self, text: str) -> list[str]:
        """Слова чужого языка внутри перевода (смешение языков), кроме тех, что есть в словаре."""
        words = config.foreign_words(inline.strip_markers(text), self.tgt)
        if words:
            allowed = self.glossary.target_words()
            words = [w for w in words if w.lower() not in allowed]
        return words

    def call(self, sources: list[str], context: list[str], strict: bool = False,
             temperature: float | None = None, foreign: list[str] | None = None) -> str:
        joined = "\n".join(sources)
        user = prompts.translation_user(sources, self.glossary.for_text(inline.strip_markers(joined)),
                                        context, strict_tags=strict, tgt=self.tgt, foreign=foreign)
        max_tokens = int(estimate_tokens(joined) * 2.5) + 300
        return self.llm.chat([{"role": "system", "content": self.system}, {"role": "user", "content": user}],
                             max_tokens=max_tokens, temperature=temperature)

    def context_for(self, segs: list[Segment], before: int) -> list[str]:
        ctx: list[str] = []
        i = before - 1
        while i >= 0 and len(ctx) < config.CONTEXT_PARAGRAPHS:
            t = self.cache.get(segs[i].source)
            if t:
                ctx.append(inline.strip_markers(t))
            i -= 1
        return list(reversed(ctx))

    def _ctx_after(self, ctx: list[str], done: list[Segment]) -> list[str]:
        extra = [inline.strip_markers(t) for s in done if (t := self.cache.get(s.source))]
        return (ctx + extra)[-config.CONTEXT_PARAGRAPHS:]

    # ---------- перевод ----------

    def translate_group(self, segs: list[Segment], ctx: list[str]) -> None:
        if len(segs) == 1:
            self.translate_one(segs[0], ctx)
            return
        for attempt in range(2):
            try:
                reply = self.call([s.source for s in segs], ctx, strict=attempt > 0)
            except ContextOverflow:
                break
            parsed = parse_numbered(reply, len(segs))
            if parsed is None:
                continue
            bad = []
            for s, t in zip(segs, parsed):
                if inline.check(t, s) and self.looks_ok(s, t) and not self.foreign(t):
                    self.cache.put(s.source, t)
                else:
                    bad.append(s)
            for s in bad:
                self.translate_one(s, ctx)
            return
        mid = len(segs) // 2
        self.translate_group(segs[:mid], ctx)
        self.translate_group(segs[mid:], self._ctx_after(ctx, segs[:mid]))

    def translate_one(self, seg: Segment, ctx: list[str]) -> None:
        last = None
        mixed: tuple[str, list[str]] | None = None  # лучший перевод с чужими словами внутри
        for attempt in range(2):  # пакетная попытка уже была, здесь — ещё две
            try:
                reply = self.call([seg.source], ctx, strict=attempt > 0,
                                  temperature=None if attempt == 0 else 0.3,
                                  foreign=mixed[1] if mixed else None)
            except ContextOverflow:
                self.translate_huge(seg, ctx)
                return
            parsed = parse_numbered(reply, 1)
            if not parsed:
                continue
            t = parsed[0]
            if not self.looks_ok(seg, t):
                continue
            if inline.check(t, seg):
                words = self.foreign(t)
                if not words:
                    self.cache.put(seg.source, t)
                    return
                if mixed is None or len(words) < len(mixed[1]):
                    mixed = (t, words)
                continue
            last = t
        if mixed is not None:
            # Лучше перевод с парой чужих слов, чем оригинал целиком; видно в booktr check
            self.cache.put(seg.source, mixed[0], "mixed")
            self.warn(f"в переводе остались слова другого языка ({', '.join(mixed[1][:5])}): "
                      f"{seg.plain[:60]}…")
            return
        if last is not None:
            self.cache.put(seg.source, inline.repair(last, seg), "repaired")
            self.warn(f"форматирование потеряно: {seg.plain[:70]}…")
        else:
            self.cache.put(seg.source, inline.repair(seg.source, seg), "failed")
            self.warn(f"не удалось перевести, оставлен оригинал: {seg.plain[:70]}…")

    def translate_huge(self, seg: Segment, ctx: list[str]) -> None:
        """Абзац не влез в контекст (или модель зациклилась): переводим кусками по предложениям,
        без форматирования. Кусок, который не удалось перевести, остаётся в оригинале — но
        перевод книги не прерывается."""
        text = inline.repair(seg.source, seg)
        out = []
        failed = 0
        for piece in split_sentences(text, max(200, self.batch_tokens // 2)):
            translated = None
            for _ in range(2):
                try:
                    reply = self.call([piece], ctx[-1:], temperature=0.3)
                except ContextOverflow:
                    continue
                parsed = parse_numbered(reply, 1)
                if parsed:
                    translated = parsed[0]
                    break
            if translated is None:
                failed += 1
                translated = piece
            out.append(translated)
        status = "failed" if failed else "repaired"
        self.cache.put(seg.source, inline.repair(" ".join(out), seg), status)
        if failed:
            self.warn(f"часть абзаца не переведена ({failed} кус.), оставлен оригинал: {seg.plain[:70]}…")
        else:
            self.warn(f"абзац переведён по частям, без форматирования: {seg.plain[:70]}…")

    def already_target(self, seg: Segment) -> bool:
        """Абзац уже в письменности перевода (реклама библиотеки, английский эпиграф в русской
        книге при ru→en и т.п.) — не трогаем. Работает для пар кириллица ↔ латиница."""
        s, t = config.script_of(self.src), config.script_of(self.tgt)
        if {s, t} != {"cyr", "latin"}:
            return False
        letters = [c for c in seg.plain if c.isalpha()]
        if len(letters) < 3:
            return False
        share = config.cyr_share(seg.plain)
        return share > 0.6 if t == "cyr" else share < 0.05

    def run(self, segs: list[Segment], limit: int | None = None) -> None:
        index = {id(s): i for i, s in enumerate(segs)}
        for s in segs:
            if self.already_target(s) and self.cache.get(s.source) is None:
                self.cache.put(s.source, s.source, "skipped")
        pending = [s for s in segs if self.cache.get(s.source) is None]
        done_before = len(segs) - len(pending)
        if done_before:
            print(f"Из кэша: {done_before} из {len(segs)} абзацев уже переведены.", file=sys.stderr)
        batches = make_batches(pending, lambda s: s.source, self.batch_tokens)
        if limit is not None:
            batches = batches[:limit]
        total = sum(estimate_tokens(s.source) for b in batches for s in b)
        done = 0
        t0 = time.time()
        for bi, batch in enumerate(batches, 1):
            ctx = self.context_for(segs, index[id(batch[0])])
            self.translate_group(batch, ctx)
            self.cache.commit()
            done += sum(estimate_tokens(s.source) for s in batch)
            elapsed = time.time() - t0
            eta = elapsed / done * (total - done) if done else 0
            speed = self.llm.stats_tokens / self.llm.stats_seconds if self.llm.stats_seconds else 0
            print(f"[{bi}/{len(batches)}] {100 * done / max(total, 1):5.1f}% | {speed:4.0f} ток/с | "
                  f"прошло {_fmt_time(elapsed)} | осталось ~{_fmt_time(eta)}", file=sys.stderr, flush=True)

    def apply_all(self, segs: list[Segment]) -> tuple[int, int]:
        applied = missing = 0
        for s in segs:
            t = self.cache.get(s.source)
            if t is None:
                missing += 1
                continue
            t = typography.normalize(t, self.tgt)
            if not inline.check(t, s):
                t = inline.repair(t, s)
            inline.apply(s, t)
            applied += 1
        return applied, missing
