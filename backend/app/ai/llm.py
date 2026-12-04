"""Єдиний шлюз до LLM — локальний OpenCode-сервер (OpenCode API).

Транспорт (авто):
  1) якщо задані OPENCODE_BASE_URL + OPENCODE_API_TOKEN -> прямий HTTP
  2) інакше -> `opencode api post /api/experimental/generate/text` (CLI сам
     робить discovery і auth; перевірено на цій машині). Сабпроцес ~200 мс
     накладних — мізерно проти секунд LLM-викликів.

Контракт: {prompt, model:{id, providerID}} -> {"data":{"text":"..."}}.
Всі AI-модулі системи йдуть тільки через цей клієнт (лічильник викликів/токенів,
graceful fallback: cooldown 5 хв після першої помилки).
Structured outputs над текстовим API: generate_json() = JSON-промпт ->
Pydantic-валідація -> 1 авто-retry з текстом помилки.
"""
import json
import re
import subprocess
import time
from datetime import datetime

import httpx
from pydantic import BaseModel, ValidationError

from ..config import settings


def _discover_base_url() -> str:
    if settings.opencode_base_url:
        return settings.opencode_base_url.rstrip("/")
    try:
        out = subprocess.run(["opencode", "service", "status"],
                             capture_output=True, text=True, timeout=10)
        m = re.search(r"https?://\S+", out.stdout)
        if m:
            return m.group(0).rstrip("/")
    except Exception:
        pass
    return ""


class LLMClient:
    def __init__(self) -> None:
        self.base_url = _discover_base_url()
        self.token = settings.opencode_api_token
        self.calls = 0
        self.tokens_est = 0
        self.errors = 0
        self._failed_until = 0.0
        self._http = httpx.Client(timeout=120.0)

    @property
    def available(self) -> bool:
        return bool(self.base_url) and time.time() >= self._failed_until

    @property
    def _direct_http(self) -> bool:
        return bool(self.token)  # прямий HTTP тільки з явним токеном

    def _fail(self, msg: str) -> None:
        self.errors += 1
        self._failed_until = time.time() + 300  # 5 хв cooldown
        raise RuntimeError(f"LLM unavailable: {msg}")

    # ---------- базовий виклик ----------
    def generate_text(self, prompt: str) -> str:
        if not self.available:
            raise RuntimeError("LLM недоступний (cooldown)")
        body = {"prompt": prompt,
                "model": {"id": settings.llm_model_id,
                          "providerID": settings.llm_provider_id}}
        try:
            if self._direct_http:
                r = self._http.post(
                    f"{self.base_url}/api/experimental/generate/text", json=body,
                    headers={"Authorization": f"Bearer {self.token}"})
                r.raise_for_status()
                text = r.json()["data"]["text"]
            else:
                out = subprocess.run(
                    ["opencode", "api", "post", "/api/experimental/generate/text",
                     "--data", json.dumps(body)],
                    capture_output=True, text=True, timeout=180)
                if out.returncode != 0:
                    self._fail(out.stderr.strip() or f"exit {out.returncode}")
                text = json.loads(out.stdout)["data"]["text"]
        except Exception as e:
            self._fail(str(e))
        self.calls += 1
        self.tokens_est += (len(prompt) + len(text)) // 4
        return text

    # ---------- structured output ----------
    def generate_json(self, prompt: str, cls: type[BaseModel],
                      retries: int = 1) -> BaseModel:
        p = prompt
        last_err: Exception | None = None
        for attempt in range(retries + 1):
            text = self.generate_text(p)
            try:
                return cls.model_validate(_extract_json(text))
            except (ValidationError, ValueError) as e:
                last_err = e
                p = (prompt + "\n\nТВОЯ ПОПЕРЕДНЯ ВІДПОВІДЬ БУЛА НЕВАЛІДНОЮ JSON: "
                     f"{_extract_json(text)[:400]}\nПОМИЛКА: {e}\n"
                     "Поверни ЛИШЕ виправлений валідний JSON без пояснень.")
        raise last_err

    # ---------- статистика ----------
    def stats(self) -> dict:
        return {"available": self.available, "base_url": self.base_url,
                "model": f"{settings.llm_provider_id}/{settings.llm_model_id}",
                "transport": "http" if self._direct_http else "cli",
                "calls": self.calls, "tokens_est": self.tokens_est, "errors": self.errors}

    # ---------- арбітр (викликається з RulesEngine) ----------
    def arbiter_decide(self, rule_name: str, expected: dict, observed: dict,
                       now: datetime):
        from .schemas import ArbitrationDecision
        prompt = (
            "Ти — AI-арбітр розумного дому. Правило не виконано автоматично, бо "
            "стан сенсорів суперечить очікуваному контексту поведінки.\n"
            f"Правило: {rule_name}\nОчікувалося: {json.dumps(expected, ensure_ascii=False)}\n"
            f"Зафіксовано: {json.dumps(observed, ensure_ascii=False)}\n"
            f"Час: {now}\nОбери рішення: execute (виконати все одно), skip (пропустити "
            "сьогодні), delay (перевірити пізніше) або ask_user (питати людину одним "
            "кліком). Дай коротку причину українською.\n"
            'Формат: {"decision":"execute|skip|delay|ask_user","reason":"...","options":'
            '[{"value":"execute","label":"..."}]}\nЛише JSON.')
        return self.generate_json(prompt, ArbitrationDecision)


def _extract_json(text: str):
    """Витягує JSON-об'єкт з відповіді (модель іноді загортає у ```fence)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    for pattern in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pattern, t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                continue
    raise ValueError(f"no JSON in model output: {text[:200]}")
