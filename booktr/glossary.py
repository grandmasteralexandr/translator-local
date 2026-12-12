"""Словарь имён и терминов: извлечение моделью, хранение в JSON, подбор под пакет."""
from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import config, prompts
from .config import estimate_tokens
from .llm import LLM, ContextOverflow
from .segmenter import make_batches, split_sentences


VOWEL_ENDINGS = set("аяоеёыийьуюэіїєaeiouy")


def term_regex(src: str, inflected: bool) -> re.Pattern:
    """Регулярка для поиска термина в тексте. Для языков со склонением ищем по основе:
    «Наташа» найдёт «Наташи», «Наташей»; «Иван» — «Ивана», «Иваном»."""
    first = src[:1]
    # Первая буква — без учёта регистра: «Землянка» в начале предложения и «землянка» в середине
    head = f"[{re.escape(first.upper())}{re.escape(first.lower())}]" if first.isalpha() else re.escape(first)
    if not inflected:
        return re.compile(r"(?<!\w)" + head + re.escape(src[1:]) + r"(?!\w)")
    parts = []
    for w in src.split():
        if len(w) >= 4:
            stem = w[:-1] if w[-1].lower() in VOWEL_ENDINGS else w
            parts.append(re.escape(stem) + r"\w{0,3}")
        else:
            parts.append(re.escape(w))
    pattern = r"\s+".join(parts)
    if first.isalpha():
        pattern = head + pattern[len(re.escape(first)):]
    return re.compile(r"(?<!\w)" + pattern + r"(?!\w)")


class Glossary:
    def __init__(self, terms: list[dict] | None = None, source_lang: str | None = None):
        self.terms = [t for t in (terms or []) if t.get("src") and t.get("tgt")]
        inflected = (source_lang or "").lower() in config.INFLECTED_LANGS
        self._patterns = [(term_regex(t["src"], inflected), t) for t in self.terms]

    @classmethod
    def load(cls, path) -> "Glossary":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}: ошибка JSON в строке {e.lineno}, столбце {e.colno}: {e.msg}") from None
        if isinstance(data, dict):
            return cls(data.get("terms", []), data.get("source_lang"))
        return cls(data)

    def save(self, path, src: str, tgt: str) -> None:
        data = {
            "_help": "Правьте tgt/note, удаляйте лишнее. Перевод подставит только термины, встреченные в абзацах.",
            "source_lang": src,
            "target_lang": tgt,
            "terms": self.terms,
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def target_words(self) -> set[str]:
        """Слова из переводов словаря (в нижнем регистре): их латиница в русском тексте — не ошибка."""
        return {w.lower() for t in self.terms for w in re.findall(r"[^\W\d_]+", t["tgt"])}

    def for_text(self, text: str) -> list[tuple[str, str, str]]:
        found = [t for rx, t in self._patterns if rx.search(text)]
        found.sort(key=lambda t: -t.get("count", 0))
        return [(t["src"], t["tgt"], t.get("note", "")) for t in found[: config.GLOSSARY_MAX_TERMS]]


def _parse_json_array(text: str) -> list[dict] | None:
    """Список терминов из ответа модели; None — если ответ не похож на JSON-массив."""
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, list):
        return None
    return [d for d in data if isinstance(d, dict) and isinstance(d.get("src"), str) and isinstance(d.get("tgt"), str)]


def build(texts: list[str], llm: LLM, src: str, tgt: str, chunk_tokens: int) -> Glossary:
    full = "\n".join(texts)
    chunks = make_batches(texts, lambda s: s, chunk_tokens)
    votes: dict[str, Counter] = defaultdict(Counter)
    notes: dict[str, Counter] = defaultdict(Counter)
    system = prompts.glossary_system(src, tgt)
    lost = 0

    def ask(parts: list[str], depth: int = 0) -> list[dict]:
        """Запрос терминов для куска; если не влез или ответ испорчен — делим кусок пополам."""
        nonlocal lost
        items = None
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(parts)}]
        try:
            items = _parse_json_array(llm.chat(msgs, max_tokens=3000, temperature=0.3))
        except ContextOverflow:
            pass
        if items is not None:
            return items
        if depth < 6:
            if len(parts) == 1:
                parts = split_sentences(parts[0], max(100, estimate_tokens(parts[0]) // 2))
            if len(parts) > 1:
                mid = len(parts) // 2
                return ask(parts[:mid], depth + 1) + ask(parts[mid:], depth + 1)
        lost += 1
        return []

    t0 = time.time()
    for i, chunk in enumerate(chunks, 1):
        for item in ask(chunk):
            s = item["src"].strip()
            if not s or len(s) > 60:
                continue
            votes[s][item["tgt"].strip()] += 1
            if item.get("note"):
                notes[s][str(item["note"]).strip()] += 1
        elapsed = time.time() - t0
        eta = elapsed / i * (len(chunks) - i)
        print(f"\rСловарь: {i}/{len(chunks)}, терминов {len(votes)}, осталось ~{int(eta // 60)} мин   ",
              end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    if lost:
        print(f"  ! {lost} кусков текста не удалось обработать — часть терминов могла не попасть в словарь",
              file=sys.stderr)

    terms = []
    for s, c in votes.items():
        count = len(term_regex(s, src.lower() in config.INFLECTED_LANGS).findall(full))
        if count < 2:  # отсекаем выдуманное моделью и случайные слова
            continue
        terms.append({
            "src": s,
            "tgt": c.most_common(1)[0][0],
            "note": notes[s].most_common(1)[0][0] if notes[s] else "",
            "count": count,
        })
    terms.sort(key=lambda t: -t["count"])
    return Glossary(harmonize(terms), src)


PERSON_NOTES = {"male", "female", "person", "man", "woman", "м", "ж", "м.", "ж."}


def _is_person(t: dict) -> bool:
    return str(t.get("note", "")).strip().lower() in PERSON_NOTES


def harmonize(terms: list[dict]) -> list[dict]:
    """Согласует составные имена людей с одиночными: если Geary → Гири, то John Geary → Джон Гири.

    Только для людей: у имён порядок слов при переводе сохраняется, а у названий
    (Mount Doom → Роковая гора) — нет, там пословная замена всё испортит.
    """
    single = {t["src"]: t["tgt"] for t in terms
              if " " not in t["src"] and " " not in t["tgt"] and _is_person(t)}
    for t in terms:
        sw, tw = t["src"].split(), t["tgt"].split()
        if len(sw) < 2 or len(sw) != len(tw) or not _is_person(t):
            continue
        for i, w in enumerate(sw):
            if w in single and w[0].isupper() and tw[i][:1].isupper():
                tw[i] = single[w]
        t["tgt"] = " ".join(tw)
    return terms
