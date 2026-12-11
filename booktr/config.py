import os

DEFAULT_URL = os.environ.get("BOOKTR_URL", "http://localhost:8085/v1/chat/completions")
DEFAULT_FROM = os.environ.get("BOOKTR_FROM", "en")
DEFAULT_TO = os.environ.get("BOOKTR_TO", "ru")
DEFAULT_BATCH_TOKENS = os.environ.get("BOOKTR_BATCH_TOKENS", "auto")

TEMPERATURE = 0.6
TOP_P = 0.8
# Штраф за повторы для перевода вреден: имена, термины и метки <t1>, [1] должны повторяться.
# Передаётся в каждом запросе, чтобы не зависеть от --repeat-penalty сервера.
REPEAT_PENALTY = 1.0

# Доля контекста слота под исходный текст пакета. Остальное: промпт, словарь,
# предыдущий фрагмент и ответ (русский текст в токенах ~1.3-1.5 раза длиннее).
BATCH_CTX_SHARE = 0.18
BATCH_MIN = 300
BATCH_MAX = 3000
BATCH_FALLBACK = 1200  # если n_ctx узнать не удалось

CONTEXT_PARAGRAPHS = 3   # сколько предыдущих переведённых абзацев давать модели
GLOSSARY_MAX_TERMS = 80  # максимум терминов словаря в одном запросе

LANG_NAMES = {
    "en": "English", "ru": "Russian", "uk": "Ukrainian", "be": "Belarusian",
    "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
    "pt": "Portuguese", "pl": "Polish", "cs": "Czech", "nl": "Dutch",
    "sv": "Swedish", "fi": "Finnish", "tr": "Turkish", "ja": "Japanese",
    "zh": "Chinese", "ko": "Korean", "bg": "Bulgarian", "sr": "Serbian",
}

CYRILLIC_LANGS = {"ru", "uk", "be", "bg", "sr", "mk", "kk"}
CJK_LANGS = {"zh", "ja", "ko"}
# Языки, где имена склоняются (Наташа → Наташи, Наташей): словарь ищет термины по основе слова
INFLECTED_LANGS = CYRILLIC_LANGS | {"pl", "cs", "sk", "sl", "hr", "lt", "lv"}


def script_of(lang: str) -> str:
    lang = lang.lower()
    if lang in CYRILLIC_LANGS:
        return "cyr"
    if lang in CJK_LANGS:
        return "cjk"
    return "latin"


def cyr_share(text: str) -> float | None:
    """Доля кириллических букв среди всех букв; None — если букв нет."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    return sum(1 for c in letters if "\u0400" <= c <= "\u04ff") / len(letters)


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code.lower(), code)


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов без токенизатора."""
    if not text:
        return 0
    non_ascii = sum(1 for c in text if ord(c) > 127)
    chars_per_token = 2.5 if non_ascii > len(text) * 0.3 else 3.5
    return int(len(text) / chars_per_token) + 1
