"""Промпты. При изменении текста перевода увеличьте PROMPT_VERSION — кэш станет новым."""
import re

from .config import lang_name

PROMPT_VERSION = "2"
# Версия правил конкретного языка перевода: меняется только кэш этого направления
LANG_RULES_VERSION = {"en": "2"}
EDIT_PROMPT_VERSION = "1"  # промпт редактора; при изменении — увеличить

LANG_RULES = {
    "ru": (
        "- Use Russian book typography: «ёлочки» for quotes, „лапки“ for nested quotes.\n"
        "- Format dialogue the Russian way: when a paragraph STARTS with direct speech, start it with an em dash "
        "and separate author's words with em dashes (— Привет, — сказал он.). Direct speech in the middle "
        "of a narrative paragraph goes in «ёлочки» instead (Он кивнул: «Хорошо».).\n"
        "- Keep ты/вы consistent with the relationship between characters; "
        "agree verbs and adjectives with each character's gender.\n"
    ),
    "en": (
        "- Use English typography: direct speech goes in double quotation marks “…” (nested: ‘…’). "
        "Never start dialogue with a dash — convert dash-dialogue and «» / „“ quotes to English quotation marks "
        "(— Привет, — сказал он. → “Hi,” he said.).\n"
        "- Dialogue tags: if a speech verb (said, asked, replied, reported, admitted, whispered…) follows the quote, "
        "end the quoted sentence with a comma (or ? / !) inside the quotes and continue in lowercase: "
        "“Ridge is clear,” the sniper reported. “Are you sure?” he asked. "
        "If the narration after the quote is an action, not speech, keep it a separate sentence: "
        "“Yes.” He smiled. “I see.” Gerardo bit his lip. Never write “Yes,” he smiled.\n"
        "- Write idiomatic English with natural word order; do not calque the source syntax. "
        "Transliterate names consistently and follow the glossary.\n"
    ),
    "uk": (
        "- Use Ukrainian typography: «ялинки» for quotes; dialogue with em dashes (— Привіт, — сказав він.).\n"
        "- Keep ти/ви consistent; agree verbs with each character's gender.\n"
    ),
}


def translation_system(src: str, tgt: str) -> str:
    return (
        f"You are an expert literary translator. Translate fiction from {lang_name(src)} into {lang_name(tgt)}.\n\n"
        "Quality:\n"
        f"- Write natural, fluent, literary {lang_name(tgt)} that reads as if originally written in it.\n"
        "- Preserve meaning, tone, style, humor, register and the author's voice. "
        "Do not omit, summarize, add, soften or censor anything.\n"
        "- Translate idioms and wordplay by meaning, not word for word.\n"
        "- Keep names and terms consistent; follow the glossary when it is given.\n"
        f"{LANG_RULES.get(tgt.lower(), '')}"
        "\nFormat (strict):\n"
        "- The input is a list of paragraphs; each line starts with a marker like [1], [2].\n"
        "- Output exactly the same markers in the same order, one paragraph per line, each line starting with its marker. "
        "Never merge, split, skip or reorder paragraphs.\n"
        "- Tags <t1>…</t1> mark formatting (italic, bold, links): put the same tag around the corresponding words of the translation.\n"
        "- Tags like <t2/> are fixed objects (footnote references, images): keep them at the corresponding place.\n"
        "- Every tag must appear in your output exactly as many times as in the input. Never translate or change tags.\n"
        "- Output only the translation: no comments, explanations or original text."
    )


def translation_user(paragraphs: list[str], glossary: list[tuple[str, str, str]],
                     context: list[str], strict_tags: bool = False,
                     tgt: str | None = None, foreign: list[str] | None = None) -> str:
    parts = []
    if glossary:
        lines = []
        for src, tgt, note in glossary:
            lines.append(f"{src} → {tgt}" + (f" ({note})" if note else ""))
        parts.append("Glossary:\n" + "\n".join(lines))
    if context:
        parts.append("Preceding text, already translated (for context only, do NOT output it):\n" + "\n".join(context))
    body = "\n".join(f"[{i}] {p}" for i, p in enumerate(paragraphs, 1))
    parts.append("Translate:\n" + body)
    if strict_tags:
        tags = []
        for m in re.finditer(r"<t(\d+)(/?)>", body):
            tags.append(f"<t{m.group(1)}/>" if m.group(2) else f"<t{m.group(1)}>…</t{m.group(1)}>")
        if tags:
            parts.append("IMPORTANT: your translation must contain each of these tags exactly once, "
                         "around/at the matching words: " + ", ".join(tags) + ".")
    if foreign and tgt:
        # Повтор после «смешения языков»: модель оставила в переводе слова другого языка
        words = ", ".join(dict.fromkeys(foreign))
        parts.append(f"IMPORTANT: write the whole translation in {lang_name(tgt)} only. "
                     f"A previous attempt left foreign words in the text ({words}) — translate them too.")
    return "\n\n".join(parts)


def glossary_system(src: str, tgt: str) -> str:
    return (
        f"You build a translation glossary for a book being translated from {lang_name(src)} into {lang_name(tgt)}.\n"
        "From the given text extract: character names (full names and short forms), nicknames, place names, "
        "organizations, invented words and special terms that must be translated consistently through the book. "
        "Do not include ordinary dictionary words.\n"
        f"For each item give its {lang_name(tgt)} translation. If the book or series has a published "
        f"{lang_name(tgt)} translation, use its established names; otherwise use standard transcription for personal "
        "names and translate the meaning of meaningful names (ships, inns, nicknames). In note write the gender for people (male/female), otherwise place/org/term.\n"
        'Answer ONLY with a JSON array like [{"src": "John", "tgt": "Джон", "note": "male"}]. '
        "If there is nothing, answer []."
    )


def edit_system(src: str, tgt: str) -> str:
    return (
        f"You are a senior literary editor and a native {lang_name(tgt)} writer. You receive paragraphs of a novel: "
        f"the original in {lang_name(src)} and a draft translation into {lang_name(tgt)}.\n\n"
        "Your job: polish each draft so it reads like a published book originally written in "
        f"{lang_name(tgt)}.\n"
        "- Fix calques, unnatural word order, awkward or wordy phrasing, wrong collocations and register.\n"
        "- Check the draft against the original and fix clear mistranslations.\n"
        "- Keep the meaning, every detail, names and terms. Do NOT add, remove, explain or embellish anything. "
        "Do not change the author's style into your own.\n"
        "- If a draft paragraph is already good, return it unchanged.\n"
        f"{LANG_RULES.get(tgt.lower(), '')}"
        "\nFormat (strict):\n"
        "- Output one line per paragraph: its marker [N] followed by the polished text. Same markers, same order, "
        "never merge, split or skip paragraphs. Do not output the original or the word Draft.\n"
        "- Keep every tag from the draft (<t1>…</t1>, <t2/>) exactly once, around/at the matching words.\n"
        "- Output only the polished paragraphs: no comments."
    )


def edit_user(originals: list[str], drafts: list[str], glossary: list[tuple[str, str, str]],
              context: list[str]) -> str:
    parts = []
    if glossary:
        parts.append("Glossary:\n" + "\n".join(f"{s} → {t}" + (f" ({n})" if n else "") for s, t, n in glossary))
    if context:
        parts.append("Preceding text (final version, for context only, do NOT output it):\n" + "\n".join(context))
    body = "\n\n".join(f"[{i}]\nOriginal: {o}\nDraft: {d}" for i, (o, d) in enumerate(zip(originals, drafts), 1))
    parts.append("Paragraphs to polish:\n\n" + body)
    return "\n\n".join(parts)
