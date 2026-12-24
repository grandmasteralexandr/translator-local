import os
import re

DEFAULT_URL = os.environ.get("BOOKTR_URL", "http://localhost:8085/v1/chat/completions")
DEFAULT_FROM = os.environ.get("BOOKTR_FROM", "en")
DEFAULT_TO = os.environ.get("BOOKTR_TO", "ru")
DEFAULT_BATCH_TOKENS = os.environ.get("BOOKTR_BATCH_TOKENS", "auto")
# Облачные провайдеры (OpenRouter, DeepSeek, OpenCode Zen и др. с OpenAI-совместимым API).
# Ключ — только через переменную окружения, чтобы он не попадал в историю команд.
API_KEY = os.environ.get("BOOKTR_API_KEY") or None
DEFAULT_MODEL = os.environ.get("BOOKTR_MODEL") or None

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
# Пример цены для итоговой статистики: сколько стоил бы этот перевод у облачного провайдера.
# По умолчанию — DeepSeek V4.1 Flash на OpenRouter (цена на 24.12.2026), $ за 1 млн токенов.
# Свою цену можно задать переменными BOOKTR_PRICE_NAME / BOOKTR_PRICE_IN / BOOKTR_PRICE_OUT.
PRICE_NAME = os.environ.get("BOOKTR_PRICE_NAME", "DeepSeek V4.1 Flash на OpenRouter")
PRICE_IN = float(os.environ.get("BOOKTR_PRICE_IN", "0.30"))
PRICE_OUT = float(os.environ.get("BOOKTR_PRICE_OUT", "1.20"))
BATCH_CLOUD = 2500  # облачный провайдер: контекст большой, но слишком крупные пакеты хуже по качеству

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


_URL_RE = re.compile(r"\S+@\S+|https?://\S+|www\.\S+|\b[\w.-]+\.(?:com|org|net|ru|io|info)\b", re.I)
# Границы — по буквам своей письменности («надеетесьlearn» тоже ловится). Не считаются словами:
# единицы после числа («60 mph»), части имён файлов и кода («config.json», «e-mail», «snake_case»).
_LATIN_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_/\\])(?<![A-Za-z0-9][.-])(?<!\d )[a-z][a-z']{2,}(?![A-Za-z0-9_/\\]|[.-][A-Za-z0-9])")
# Латинские обороты и сокращения, которые встречаются в русском тексте как есть
ALLOWED_LATIN = {
    "etc", "vs", "aka", "mph", "rpm", "kph", "fps", "dpi", "facto", "jure", "quo", "versa", "priori",
    "posteriori", "hoc", "per", "alter", "ego", "cetera", "bona", "fide", "sic", "verbatim", "vice",
}
_CYR_WORD_RE = re.compile(r"(?<![А-Яа-яЁё])[а-яё]{3,}(?![А-Яа-яЁё])")


def foreign_words(text: str, tgt: str) -> list[str]:
    """Слова чужой письменности внутри перевода: «Чего вы надеетесь learn от экипажа…».

    Только для пары кириллица ↔ латиница. Абзац должен быть в основном на языке перевода
    (иначе это «непереведённый абзац» — другая проверка). Ищем слова со строчной буквы:
    имена, названия кораблей и аббревиатуры пишутся с заглавной и допустимы.
    """
    script = script_of(tgt)
    if script not in ("cyr", "latin"):
        return []
    text = _URL_RE.sub(" ", text)
    letters = [c for c in text if c.isalpha()]
    cyr = sum(1 for c in letters if "\u0400" <= c <= "\u04ff")
    own = cyr if script == "cyr" else len(letters) - cyr
    if own < 20 or own < 0.6 * len(letters):
        return []
    if script == "latin":
        return _CYR_WORD_RE.findall(text)
    return [w for w in _LATIN_WORD_RE.findall(text) if w not in ALLOWED_LATIN]


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code.lower(), code)


def estimate_tokens(text: str) -> int:
    """Грубая оценка числа токенов без токенизатора."""
    if not text:
        return 0
    non_ascii = sum(1 for c in text if ord(c) > 127)
    chars_per_token = 2.5 if non_ascii > len(text) * 0.3 else 3.5
    return int(len(text) / chars_per_token) + 1
