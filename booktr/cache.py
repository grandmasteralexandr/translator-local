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
        self.prefix = f"{PROMPT_VERSION}|{src}|{tgt}|"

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
