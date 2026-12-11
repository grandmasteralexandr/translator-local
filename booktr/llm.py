"""Клиент к llama-server (OpenAI-совместимый /v1/chat/completions)."""
from __future__ import annotations

import re
import sys
import time

import requests

from . import config

THINK_RE = re.compile(r"<think>.*?</think>", re.S)


class LLMError(Exception):
    pass


class ContextOverflow(LLMError):
    """Запрос или ответ не помещается в контекст / в лимит длины / во время ожидания —
    пакет надо уменьшить."""


class LLM:
    def __init__(self, url: str = config.DEFAULT_URL, temperature: float = config.TEMPERATURE,
                 top_p: float = config.TOP_P, timeout: int = 900):
        self.url = url
        self.base = url.split("/v1/")[0].rstrip("/")
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.session = requests.Session()
        self.stats_tokens = 0
        self.stats_seconds = 0.0

    def n_ctx(self) -> int | None:
        try:
            r = self.session.get(f"{self.base}/props", timeout=10)
            r.raise_for_status()
            d = r.json()
            return d.get("default_generation_settings", {}).get("n_ctx") or d.get("n_ctx")
        except Exception:
            return None

    def chat(self, messages: list[dict], max_tokens: int, temperature: float | None = None) -> str:
        payload = {
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "top_p": self.top_p,
            "repeat_penalty": config.REPEAT_PENALTY,
            "max_tokens": max_tokens,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        delay = 5
        for attempt in range(8):
            try:
                t0 = time.time()
                r = self.session.post(self.url, json=payload, timeout=self.timeout)
            except requests.ReadTimeout:
                # Сервер работает, но не успел ответить: пакет слишком велик для этой скорости.
                print(f"\nОтвет не пришёл за {self.timeout} с — уменьшаю пакет", file=sys.stderr)
                raise ContextOverflow("таймаут ответа") from None
            except (requests.ConnectionError, requests.Timeout) as e:
                print(f"\nСервер недоступен ({type(e).__name__}), повтор через {delay} с…", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            if r.status_code == 400 and "context" in r.text.lower():
                raise ContextOverflow(r.text[:300])
            if r.status_code >= 500:
                print(f"\nОшибка сервера {r.status_code}, повтор через {delay} с…", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            if r.status_code != 200:
                raise LLMError(f"HTTP {r.status_code}: {r.text[:500]}")
            d = r.json()
            choice = d["choices"][0]
            usage = d.get("usage") or {}
            self.stats_tokens += usage.get("completion_tokens", 0)
            self.stats_seconds += time.time() - t0
            if choice.get("finish_reason") == "length":
                raise ContextOverflow("ответ обрезан по max_tokens")
            content = choice["message"].get("content") or ""
            return THINK_RE.sub("", content).strip()
        raise LLMError("Сервер не отвечает после нескольких попыток")
