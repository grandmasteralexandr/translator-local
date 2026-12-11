"""Кэш переводов в SQLite: позволяет продолжить перевод после остановки."""
from __future__ import annotations

import hashlib
import sqlite3

from .prompts import PROMPT_VERSION


class Cache:
    def __init__(self, path, src: str, tgt: str):
        self.db = sqlite3.connect(str(path))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS tr (key TEXT PRIMARY KEY, source TEXT, translation TEXT, status TEXT)"
        )
        from .prompts import LANG_RULES_VERSION
        rules = LANG_RULES_VERSION.get(tgt.lower())
        self.prefix = f"{PROMPT_VERSION}|{src}|{tgt}|" + (f"r{rules}|" if rules else "")

    def key(self, source: str) -> str:
        return hashlib.sha256((self.prefix + source).encode("utf-8")).hexdigest()

    def get(self, source: str) -> str | None:
        row = self.db.execute("SELECT translation FROM tr WHERE key=?", (self.key(source),)).fetchone()
        return row[0] if row else None

    def put(self, source: str, translation: str, status: str = "ok") -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO tr VALUES (?,?,?,?)", (self.key(source), source, translation, status)
        )

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()


class EditCache:
    """Правки редактора (второй проход). Отдельная таблица в том же файле кэша:
    ключ зависит от оригинала И черновика — если черновик переведён заново, правка тоже делается заново."""

    def __init__(self, db: sqlite3.Connection, src: str, tgt: str):
        from .prompts import EDIT_PROMPT_VERSION
        self.db = db
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS ed (key TEXT PRIMARY KEY, source TEXT, draft TEXT, edited TEXT, status TEXT)"
        )
        self.prefix = f"edit{EDIT_PROMPT_VERSION}|{src}|{tgt}|"

    def key(self, source: str, draft: str) -> str:
        return hashlib.sha256((self.prefix + source + "\x00" + draft).encode("utf-8")).hexdigest()

    def get(self, source: str, draft: str) -> str | None:
        row = self.db.execute("SELECT edited FROM ed WHERE key=?", (self.key(source, draft),)).fetchone()
        return row[0] if row else None

    def put(self, source: str, draft: str, edited: str, status: str = "ok") -> None:
        self.db.execute("INSERT OR REPLACE INTO ed VALUES (?,?,?,?,?)",
                        (self.key(source, draft), source, draft, edited, status))
