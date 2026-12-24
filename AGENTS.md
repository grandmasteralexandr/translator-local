# booktr — agent instructions

CLI translator for FB2 / FB2.ZIP / EPUB books via a local LLM (llama-server, OpenAI-compatible API).
User docs: `README.md`. **Talk to the user in Russian. All program messages, README and code comments stay in Russian.**

## Environment

- System Python 3.12 (Ubuntu). Only dependencies: `lxml`, `requests` — already installed. **Do not add dependencies**
  and do not pip-install anything: system pip is blocked (externally-managed-environment).
- `booktr` command = launcher script `~/.local/bin/booktr` (`PYTHONPATH=<project> python3 -m booktr`).
  From the project dir `python3 -m booktr ...` also works.
- Server: `http://localhost:8085/v1/chat/completions`, model Qwen3.6-35B-A3B (Q4_K_M), 1 slot; per-slot context
  from `GET /props` (`default_generation_settings.n_ctx`). Speed ~40–50 tok/s, a novel takes ~1.5 h.
- `books/` — the user's books, git-ignored. Never modify or delete the user's books; copy to scratchpad for experiments.

## Commands

```bash
python3 -m unittest discover -s tests      # tests (pytest is NOT installed), no server needed
booktr translate books/X.fb2 --limit 2     # quick run against the real model
booktr glossary X.fb2                      # glossary only
booktr check X.fb2 X.ru.fb2                # read-only report: lost/extra/untranslated paragraphs, junk
```

## Architecture (booktr/)

- `formats/fb2.py`, `formats/epub.py` — find text blocks (paragraphs) and return `Segment`s; `set_language`, `save`.
  EPUB: leaf blocks + loose text inside non-leaf blocks (`_wrap_loose`, wraps it in `<span>`).
- `inline.py` — block ↔ text with markers: `<tN>…</tN>` (formatting), `<tN/>` (opaque: footnote refs, images, code,
  anything without letters). `check` = strict marker validation; `repair` keeps surviving markers and never loses
  footnotes; `apply` writes the translation back into the XML.
- `translator.py` — batches of whole paragraphs → `[N] text` → `parse_numbered` (strict: stray lines = reject) →
  `check`/`looks_ok` → cache. Fallbacks: retry → split batch in half → one paragraph at a time → `translate_huge`
  (by sentences). One bad paragraph must never abort the whole book.
- `llm.py` — `ContextOverflow` (context overflow, `finish_reason=length`, read timeout) means "split the batch".
  Qwen3 thinking is disabled via `chat_template_kwargs.enable_thinking=false`.
- `glossary.py` — glossary extraction (chunk overflow → split), `harmonize` only for people (note male/female).
- `prompts.py` — all prompts. `cache.py` — SQLite, key = sha256(PROMPT_VERSION|src|tgt|source).
- `editor.py` — `--edit-pass`: editor pass over cached drafts (sees original + draft); edits stored in table `ed`
  keyed by source+draft; rejected (draft kept) if markers/language/length/similarity checks fail. Uses `EDIT_PROMPT_VERSION`.
- `check.py` — `booktr check`: read-only comparison of original vs finished translation (any tool's output);
  aligns paragraphs (difflib on block type + numbers + footnote count), languages detected from text.
- Mixed-language guard: `config.foreign_words` (lowercase words of the other script inside a cyr↔latin translation)
  → `translate_one` retries with a hint, then keeps the best attempt with cache status `mixed`; also an editor
  rejection and a `check` kind `foreign`.
- `--compare NAME`: output + cache in `books/compare/NAME/`, glossary shared — use it when testing another model.
- Cloud providers (OpenAI-compatible: OpenRouter, OpenCode Zen, DeepSeek…): `--model` / `BOOKTR_MODEL`, key only via
  `BOOKTR_API_KEY`. No key → always llama-server fields (proxies/Ollama ignore them). With a key, `LLM.is_cloud` =
  `/props` doesn't answer as llama-server (5xx/network errors are re-probed); cloud batch = `config.BATCH_CLOUD`;
  moderation refusals raise `Refused` (a `ContextOverflow`, so the batch splits instead of aborting). Optional feature — the local server stays the default.
- `docs/MODELS.md` — tested/considered models, llama.cpp builds, server flags, speed and quality notes; update it when testing a model.
- `cli.py` — commands; output paths next to the book (`X.ru.fb2`, `X.ru.glossary.json`, `X.ru.cache.sqlite`);
  bare file names are also looked up in `books/`; pause for glossary editing (TTY only, `--no-pause`).

## Rules for changes

- Changed the translation prompt text → bump `PROMPT_VERSION` in `prompts.py` (otherwise the cache returns old results).
- Every behavior fix comes with a test in `tests/test_booktr.py` (`FakeLLM` instead of the server).
- Preserve book structure: never lose footnotes/images; don't touch cover, author, `binary`, CSS, code.
- Verify against the real model with a short `--limit` run, not a whole book.
- Commit only when the user asks.

## When the user asks to translate a book

1. Run `booktr glossary <book>` in the background (~15 min per novel); wait for completion, don't poll.
2. Fix `*.glossary.json`: one form per name (Geary → Гири ⇒ John Geary → Джон Гири), character gender in `note`,
   meaningful names of ships/places translated by meaning, ship names in «ёлочки», remove common words and junk,
   keep the JSON valid.
3. Run `booktr translate <book> --no-pause` in the background (hours). Don't poll — wait for the completion notice.
   If your shell tool has a timeout, ask the user to run the translation in their own terminal.
4. Run `booktr check <book> <translation>`; report its summary, the final translate lines
   (translated / untranslated / warnings, plus the token and price lines — copy them as printed) and 3–5 sample paragraphs.
