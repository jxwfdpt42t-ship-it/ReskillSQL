from __future__ import annotations

import re
import time
from contextlib import contextmanager
from contextvars import ContextVar

from openai import OpenAI

from .config import Settings


_usage_events: ContextVar[list | None] = ContextVar("usage_events", default=None)


@contextmanager
def track_usage():
    events = []
    parent = _usage_events.get()
    token = _usage_events.set(events)
    try:
        yield events
    finally:
        _usage_events.reset(token)
        if parent is not None:
            parent.extend(events)


def usage_summary(events):
    return {"model_calls": len(events),
            "failed_calls": sum(bool(e.get("error")) for e in events),
            "input_tokens": sum(e.get("input_tokens") or 0 for e in events),
            "output_tokens": sum(e.get("output_tokens") or 0 for e in events),
            "calls_without_usage": sum(e.get("input_tokens") is None for e in events),
            "model_seconds": sum(e["seconds"] for e in events)}


def create_client(settings: Settings) -> OpenAI:
    if not settings.api_key:
        raise RuntimeError(
            "Missing model API key. Set OPENAI_API_KEY or GEMINI_API_KEY in your shell/.env."
        )
    kwargs = {"api_key": settings.api_key, "timeout": settings.model_timeout_seconds,
              "max_retries": settings.model_retries}
    if settings.base_url:
        kwargs["base_url"] = settings.base_url
    return OpenAI(**kwargs)


def complete_text(settings: Settings, system: str, user: str, max_tokens: int = 700) -> str:
    client = create_client(settings)
    started = time.monotonic()
    event = {"model": settings.model_name, "input_tokens": None, "output_tokens": None}
    try:
        response = client.chat.completions.create(
            model=settings.model_name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0, max_tokens=max_tokens,
        )
        usage = getattr(response, "usage", None)
        event["resolved_model"] = getattr(response, "model", settings.model_name)
        if usage:
            event.update(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
    except Exception as exc:
        event["error"] = type(exc).__name__
        raise
    finally:
        event["seconds"] = time.monotonic() - started
        if _usage_events.get() is not None:
            _usage_events.get().append(event)
    return (response.choices[0].message.content or "").strip()


def extract_sql(text: str) -> str:
    fenced = re.search(r"```[a-zA-Z0-9_-]*\s*(.*?)```", text, re.IGNORECASE | re.DOTALL)
    if fenced:
        return fenced.group(1).strip().rstrip(";") + ";"

    select_match = re.search(r"((?:WITH|SELECT)\b.*)", text, re.IGNORECASE | re.DOTALL)
    if select_match:
        sql = select_match.group(1).strip()
        sql = re.split(r"\n\s*(?:Explanation|Answer|Result)\s*:", sql, flags=re.IGNORECASE)[0].strip()
        return sql.rstrip(";") + ";"

    return text.strip()
