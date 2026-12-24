from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import config
from .cache import Cache
from .formats import book_stem, open_book
from .glossary import Glossary, build as build_glossary
from .llm import LLM, LLMError


BOOKS_DIR = Path(__file__).resolve().parent.parent / "books"


def _resolve_book(arg: str) -> Path:
    """Путь к книге; если файла нет, а указано только имя — ищем в папке books/ проекта."""
    p = Path(arg).expanduser()
    if p.exists():
        return p
    candidate = BOOKS_DIR / arg
    if not p.is_absolute() and candidate.exists():
        return candidate
    raise FileNotFoundError(f"Книга не найдена: {arg} (искал также в {BOOKS_DIR})")


def _paths(book: Path, tgt: str):
    stem, ext = book_stem(book)
    return {
        "out": Path(f"{stem}.{tgt}{ext}"),
        "cache": Path(f"{stem}.{tgt}.cache.sqlite"),
        "glossary": Path(f"{stem}.{tgt}.glossary.json"),
    }


def _make_llm(args) -> LLM:
    llm = LLM(args.url, temperature=args.temperature, api_key=config.API_KEY, model=args.model)
    if llm.is_cloud:
        print(f"Облачный провайдер {llm.base}"
              + (f", модель {llm.model}" if llm.model else " — модель не задана (--model или BOOKTR_MODEL)"),
              file=sys.stderr)
    return llm


def _usage_report(llm) -> str:
    """Итог по токенам за этот запуск и цена: фактическая (облако) или «если бы» (локальная модель)."""
    sent = getattr(llm, "stats_prompt_tokens", 0)
    got = getattr(llm, "stats_tokens", 0)
    requests_n = getattr(llm, "stats_requests", 0)
    if not requests_n:
        return "  токенов за этот запуск: 0 (всё взято из кэша)"
    def n(x):
        return f"{x:,}".replace(",", " ")
    cost = sent / 1e6 * config.PRICE_IN + got / 1e6 * config.PRICE_OUT
    money = f"${cost:.2f}" if cost >= 0.01 else f"${cost:.4f}"
    lines = [f"  токенов за этот запуск: отправлено {n(sent)}, получено {n(got)}, всего {n(sent + got)} "
             f"(запросов {n(requests_n)})"]
    price = f"(${config.PRICE_IN:.2f} за 1 млн отправленных, ${config.PRICE_OUT:.2f} за 1 млн полученных)"
    if getattr(llm, "is_cloud", False):
        lines.append(f"  стоимость по цене {config.PRICE_NAME} {price}: ≈ {money}")
    else:
        lines.append(f"  если бы переводили через {config.PRICE_NAME} {price}: ≈ {money}"
                     " (примерно: у другой модели токены считаются немного иначе)")
    return "\n".join(lines)


def _batch_tokens(value: str, llm: LLM) -> int:
    if value != "auto":
        return int(value)
    n_ctx = llm.n_ctx()
    if not n_ctx and llm.is_cloud:
        # Облачный провайдер: /props нет, контекст у таких моделей заведомо большой.
        print(f"Провайдер не сообщает контекст, размер пакета {config.BATCH_CLOUD}", file=sys.stderr)
        return config.BATCH_CLOUD
    if not n_ctx:
        print(f"Не удалось узнать контекст сервера, размер пакета {config.BATCH_FALLBACK}", file=sys.stderr)
        return config.BATCH_FALLBACK
    size = max(config.BATCH_MIN, min(config.BATCH_MAX, int(n_ctx * config.BATCH_CTX_SHARE)))
    print(f"Контекст сервера {n_ctx} → пакет ~{size} токенов исходника", file=sys.stderr)
    return size


def _make_glossary(book, llm, src, tgt, path: Path, batch_tokens: int) -> Glossary:
    from .inline import strip_markers
    texts = [strip_markers(s.source) for s in book.segments()]
    print("Составляю словарь имён и терминов…", file=sys.stderr)
    g = build_glossary(texts, llm, src, tgt, chunk_tokens=int(batch_tokens * 2.5))
    g.save(path, src, tgt)
    print(f"Словарь: {len(g.terms)} терминов → {path}", file=sys.stderr)
    return g


def _wait_for_edit(gpath: Path, glossary: Glossary) -> Glossary:
    """Пауза после составления словаря: можно поправить файл, затем Enter — перевод продолжится."""
    print(f"\nСловарь сохранён: {gpath}\n"
          "Откройте его, поправьте имена и термины, сохраните файл.", file=sys.stderr)
    while True:
        try:
            input("Нажмите Enter, чтобы начать перевод (Ctrl+C — выйти)… ")
        except EOFError:
            return glossary
        try:
            glossary = Glossary.load(gpath)
        except (OSError, ValueError) as e:
            print(f"Не удалось прочитать словарь: {e}\nИсправьте файл и нажмите Enter ещё раз.", file=sys.stderr)
            continue
        print(f"Словарь: {len(glossary.terms)} терминов", file=sys.stderr)
        return glossary


def cmd_glossary(args) -> int:
    book_path = _resolve_book(args.book)
    paths = _paths(book_path, args.to_lang)
    out = Path(args.glossary) if args.glossary else paths["glossary"]
    if out.exists() and not args.force:
        print(f"{out} уже существует (используйте --force для пересоздания)", file=sys.stderr)
        return 1
    llm = _make_llm(args)
    book = open_book(book_path)
    _make_glossary(book, llm, args.from_lang, args.to_lang, out, _batch_tokens(args.batch_tokens, llm))
    print("Поправьте словарь, затем запустите: booktr translate " + str(book_path)
          + (f" --glossary {out}" if args.glossary else ""), file=sys.stderr)
    print(_usage_report(llm), file=sys.stderr)
    return 0


def cmd_translate(args) -> int:
    from .translator import Translator

    book_path = _resolve_book(args.book)
    paths = _paths(book_path, args.to_lang)
    if args.compare:
        # Отдельная папка со своим кэшем: перевод другой моделью не смешивается с основным.
        # Словарь — общий, рядом с книгой (его правили вручную).
        if not re.fullmatch(r"[\w.-]+", args.compare):
            raise ValueError(f"--compare: имя папки без пробелов и слешей, например qwen4 (дано: {args.compare})")
        cdir = BOOKS_DIR / "compare" / args.compare
        cdir.mkdir(parents=True, exist_ok=True)
        paths["out"] = cdir / paths["out"].name
        paths["cache"] = cdir / paths["cache"].name
        print(f"Сравнение: перевод и кэш в {cdir}", file=sys.stderr)
    out = Path(args.out) if args.out else paths["out"]
    llm = _make_llm(args)
    batch_tokens = _batch_tokens(args.batch_tokens, llm)

    book = open_book(book_path)
    segs = book.segments()
    print(f"{book_path.name}: {len(segs)} абзацев", file=sys.stderr)

    glossary = Glossary()
    gpath = Path(args.glossary) if args.glossary else paths["glossary"]
    if not args.no_glossary:
        if gpath.exists():
            glossary = Glossary.load(gpath)
            print(f"Словарь: {len(glossary.terms)} терминов из {gpath}", file=sys.stderr)
        else:
            glossary = _make_glossary(book, llm, args.from_lang, args.to_lang, gpath, batch_tokens)
            if not args.no_pause and sys.stdin.isatty():
                glossary = _wait_for_edit(gpath, glossary)

    cache = Cache(paths["cache"], args.from_lang, args.to_lang)
    tr = Translator(llm, cache, args.from_lang, args.to_lang, batch_tokens, glossary)
    editor = None
    try:
        tr.run(segs, limit=args.limit)
        if args.edit_pass:
            from .editor import Editor
            editor = Editor(tr)
            editor.run(segs)
    except KeyboardInterrupt:
        cache.close()
        print("\nОстановлено. Прогресс сохранён — запустите ту же команду, чтобы продолжить.", file=sys.stderr)
        print(_usage_report(llm), file=sys.stderr)
        return 130
    except LLMError:
        cache.close()  # всё переведённое до ошибки сохраняется
        print(_usage_report(llm), file=sys.stderr)
        raise

    applied, missing = (editor or tr).apply_all(segs)
    cache.close()
    book.set_language(args.from_lang, args.to_lang)
    book.save(out)
    print(f"\nГотово: {out}", file=sys.stderr)
    print(f"  переведено абзацев: {applied}, без перевода: {missing}, предупреждений: {tr.warnings}",
          file=sys.stderr)
    print(_usage_report(llm), file=sys.stderr)
    return 0


def cmd_check(args) -> int:
    from .check import check_books, print_report
    src, dst = _resolve_book(args.original), _resolve_book(args.translation)
    return print_report(check_books(src, dst), src.name, dst.name, examples=args.examples)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="booktr", description="Перевод книг FB2/EPUB локальной моделью")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("book", help="путь к .fb2, .fb2.zip (или .zip с .fb2) или .epub")
        sp.add_argument("--from", dest="from_lang", default=config.DEFAULT_FROM, help="язык оригинала (en)")
        sp.add_argument("--to", dest="to_lang", default=config.DEFAULT_TO, help="язык перевода (ru)")
        sp.add_argument("--url", default=config.DEFAULT_URL, help="адрес /v1/chat/completions")
        sp.add_argument("--model", default=config.DEFAULT_MODEL,
                        help="название модели у облачного провайдера (для llama-server не нужно); "
                             "ключ — в переменной BOOKTR_API_KEY")
        sp.add_argument("--batch-tokens", default=config.DEFAULT_BATCH_TOKENS,
                        help="размер пакета в токенах исходника или auto (по контексту сервера)")
        sp.add_argument("--temperature", type=float, default=config.TEMPERATURE)
        sp.add_argument("--glossary", help="путь к словарю JSON (по умолчанию рядом с книгой)")

    t = sub.add_parser("translate", help="перевести книгу")
    common(t)
    t.add_argument("--out", help="куда сохранить (по умолчанию книга.ru.fb2)")
    t.add_argument("--compare", metavar="ИМЯ",
                   help="перевести в отдельную папку books/compare/ИМЯ/ со своим кэшем "
                        "(для сравнения моделей); словарь берётся общий, рядом с книгой")
    t.add_argument("--no-glossary", action="store_true", help="не составлять и не использовать словарь")
    t.add_argument("--limit", type=int, help="перевести только N пакетов (для пробы)")
    t.add_argument("--edit-pass", action="store_true",
                   help="второй проход: литературная редактура черновика (примерно вдвое дольше)")
    t.add_argument("--no-pause", action="store_true",
                   help="не ждать Enter после составления словаря (для запуска без присмотра)")
    t.set_defaults(func=cmd_translate)

    g = sub.add_parser("glossary", help="только составить словарь имён и терминов")
    common(g)
    g.add_argument("--force", action="store_true", help="пересоздать, если уже есть")
    g.set_defaults(func=cmd_glossary)

    c = sub.add_parser("check", help="проверить готовый перевод: потерянные, лишние, непереведённые абзацы")
    c.add_argument("original", help="исходная книга")
    c.add_argument("translation", help="перевод (сделанный любой программой)")
    c.add_argument("--examples", type=int, default=5, help="сколько примеров показывать на каждую проблему")
    c.set_defaults(func=cmd_check)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except (LLMError, FileNotFoundError, ValueError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
