"""Клиент к OpenAI-совместимому /v1/chat/completions: llama-server или облачный провайдер.

llama-server узнаём по ответу на /props: ему шлём свои поля (repeat_penalty, отключение
рассуждений Qwen). Облачному провайдеру — только стандартные поля, ключ и название модели."""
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


class Refused(ContextOverflow):
    """Провайдер отказал по модерации. Как и переполнение — дробим пакет: отказной кусок
    останется в оригинале, а перевод книги не прервётся."""


MODERATION_RE = re.compile(r"moderat|flagged|safety|content[ _-]?(policy|filter)", re.I)
MAX_TOKENS_RE = re.compile(r"max_tokens|max_completion_tokens|too large|maximum", re.I)


def _retry_after(value, default: int) -> int:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if v != v or v in (float("inf"), float("-inf")):  # NaN или бесконечность
        return default
    return int(max(1, min(v, 300)))


class LLM:
    def __init__(self, url: str = config.DEFAULT_URL, temperature: float = config.TEMPERATURE,
                 top_p: float = config.TOP_P, timeout: int = 900,
                 api_key: str | None = None, model: str | None = None):
        self.url = url
        self.base = url.split("/v1/")[0].rstrip("/")
        self.temperature = temperature
        self.top_p = top_p
        self.timeout = timeout
        self.model = model
        # С ключом — вероятно облачный провайдер; без ключа — свой сервер (llama-server, прокси к нему,
        # Ollama, LM Studio): ему, как и раньше, всегда шлём поля llama-server, остальные их игнорируют.
        self.has_key = bool(api_key)
        self.session = requests.Session()
        if api_key:
            self.session.headers["Authorization"] = f"Bearer {api_key}"
        self.stats_tokens = 0         # получено от модели (completion_tokens)
        self.stats_prompt_tokens = 0  # отправлено модели (prompt_tokens)
        self.stats_requests = 0
        self.stats_seconds = 0.0
        self._props: dict | None = None
        self._props_checked = False
        self._props_tries = 0

    def _get_props(self) -> dict | None:
        if self._props_checked:
            return self._props
        self._props_tries += 1
        try:
            r = self.session.get(f"{self.base}/props", timeout=10)
        except requests.RequestException:
            r = None
        if r is None or r.status_code >= 500:
            # Сервер недоступен или ещё грузит модель (503) — спросим позже, но не бесконечно.
            if self._props_tries >= 3:
                self._props_checked = True
            return None
        self._props_checked = True
        try:
            r.raise_for_status()
            d = r.json()
            self._props = d if isinstance(d, dict) else None
        except Exception:
            self._props = None
        return self._props

    @property
    def is_llama_server(self) -> bool:
        """Слать ли поля llama-server (repeat_penalty, отключение рассуждений Qwen)."""
        if not self.has_key:
            return True
        return self._get_props() is not None

    @property
    def is_cloud(self) -> bool:
        return self.has_key and not self.is_llama_server

    def n_ctx(self) -> int | None:
        d = self._get_props()
        if not d:
            return None
        return d.get("default_generation_settings", {}).get("n_ctx") or d.get("n_ctx")

    def _payload(self, messages, max_tokens, temperature) -> dict:
        payload = {
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "top_p": self.top_p,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if self.model:
            payload["model"] = self.model
        if self.is_llama_server:
            payload["repeat_penalty"] = config.REPEAT_PENALTY
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        return payload

    def chat(self, messages: list[dict], max_tokens: int, temperature: float | None = None) -> str:
        delay = 5
        failures = 0      # сеть и ошибки 5xx
        rate_limited = 0  # 429 — считаем отдельно: сервер отвечает, просто просит подождать
        while failures < 8:
            # Собираем запрос на каждой попытке: сервер мог появиться, пока мы ждали.
            payload = self._payload(messages, max_tokens, temperature)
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
                failures += 1
                continue
            text = r.text[:500]
            if r.status_code in (400, 403) and MODERATION_RE.search(text):
                raise Refused(text)
            if r.status_code == 400 and ("context" in text.lower() or MAX_TOKENS_RE.search(text)):
                raise ContextOverflow(text)
            if r.status_code == 401:
                raise LLMError(f"HTTP 401: неверный ключ — проверьте переменную BOOKTR_API_KEY. Ответ: {text}")
            if r.status_code == 403:
                raise LLMError(f"HTTP 403: доступ запрещён (ключ, баланс или доступ к модели). Ответ: {text}")
            if r.status_code == 429:
                rate_limited += 1
                if rate_limited > 20:
                    raise LLMError(f"лимит запросов провайдера исчерпан (429 подряд {rate_limited - 1} раз). "
                                   f"Ответ: {text}")
                wait = _retry_after(r.headers.get("Retry-After"), delay)
                print(f"\nЛимит запросов у провайдера (429), повтор через {wait} с…", file=sys.stderr)
                time.sleep(wait)
                delay = min(delay * 2, 120)
                continue
            if r.status_code >= 500:
                print(f"\nОшибка сервера {r.status_code}, повтор через {delay} с…", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                failures += 1
                continue
            if r.status_code != 200:
                raise LLMError(f"HTTP {r.status_code}: {text}")
            d = r.json()
            if not d.get("choices"):
                # Некоторые провайдеры (OpenRouter) возвращают ошибку с кодом 200.
                raise LLMError(f"ответ без choices: {str(d)[:500]}")
            choice = d["choices"][0]
            usage = d.get("usage") or {}
            self.stats_tokens += usage.get("completion_tokens", 0) or 0
            self.stats_prompt_tokens += usage.get("prompt_tokens", 0) or 0
            self.stats_requests += 1
            self.stats_seconds += time.time() - t0
            if choice.get("finish_reason") == "length":
                raise ContextOverflow("ответ обрезан по max_tokens")
            content = choice["message"].get("content") or ""
            return THINK_RE.sub("", content).strip()
        raise LLMError("Сервер не отвечает после нескольких попыток")
