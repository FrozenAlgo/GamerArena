from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import requests

from app.catalog import GAME_TITLES, STATIONS, resolve_station_id
from app.config import settings
from app.schemas import ChatResponse, Item

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).with_name("prompt.txt")
GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "reply": {"type": "STRING"},
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "quantity": {"type": "INTEGER"},
                },
                "required": ["name", "quantity"],
            },
        },
        "not_available": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
        },
    },
    "required": ["reply", "items", "not_available"],
}


class AssistantConfigurationError(RuntimeError):
    """Raised when the Gemini API key is not configured."""


def build_system_prompt() -> str:
    """Populate the assistant system prompt dynamically from catalog.py."""
    template = PROMPT_PATH.read_text(encoding="utf-8")
    station_catalog = "\n".join(
        f"- {s.id} ({s.display_name}): {s.rate} {settings.currency} per {s.billing_unit} — {s.capacity} units available"
        for s in STATIONS
    )
    available_titles = "\n".join(f"- {title}" for title in GAME_TITLES)
    station_ids = ", ".join(s.id for s in STATIONS)
    return (
        template.replace("{venue_name}", settings.venue_name)
        .replace("{opening_hours}", settings.opening_hours_label)
        .replace("{currency}", settings.currency)
        .replace("{station_catalog}", station_catalog)
        .replace("{available_titles}", available_titles)
        .replace("{station_ids}", station_ids)
    )


def _extract_json_object(raw_text: str) -> str:
    """Strip optional markdown code fences so JSON validation stays resilient."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _normalize_assistant_response(raw_json: str) -> ChatResponse:
    """Parse and sanitize the model's structured reply against the real catalog."""
    parsed = ChatResponse.model_validate_json(_extract_json_object(raw_json))

    merged_quantities: dict[str, int] = {}
    not_available = list(dict.fromkeys(name.strip() for name in parsed.not_available if name.strip()))

    for item in parsed.items:
        station_id = resolve_station_id(item.name)
        if station_id is None:
            if item.name not in not_available:
                not_available.append(item.name)
            continue
        merged_quantities[station_id] = min(
            20, merged_quantities.get(station_id, 0) + item.quantity
        )

    normalized_items = [
        Item(name=station_id, quantity=quantity)
        for station_id, quantity in merged_quantities.items()
    ]
    return ChatResponse(
        reply=parsed.reply.strip(),
        items=normalized_items,
        not_available=not_available,
    )


def _call_openai_compatible(
    system_prompt: str, messages: list[dict[str, str]]
) -> str:
    endpoint = f"{settings.gemini_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.gemini_model,
        "messages": [{"role": "system", "content": system_prompt}, *messages],
        "response_format": {"type": "json_object"},
        "temperature": 0.3,
    }
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {settings.gemini_api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=(5, 60),
    )
    response.raise_for_status()
    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (IndexError, KeyError, TypeError) as error:
        raise ValueError("LLM returned no chat response.") from error
    if not isinstance(content, str) or not content.strip():
        raise ValueError("LLM returned an empty response.")
    return content


def _call_native_gemini(system_prompt: str, messages: list[dict[str, str]]) -> str:
    base_url = settings.gemini_base_url.rstrip("/")
    endpoint = f"{base_url}/models/{settings.gemini_model}:generateContent"
    response = requests.post(
        endpoint,
        headers={"x-goog-api-key": settings.gemini_api_key or ""},
        json={
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [
                {
                    "role": "user" if message["role"] == "user" else "model",
                    "parts": [{"text": message["content"]}],
                }
                for message in messages
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_RESPONSE_SCHEMA,
                "temperature": 0.3,
            },
        },
        timeout=(5, 60),
    )
    response.raise_for_status()
    data = response.json()
    try:
        content = data["candidates"][0]["content"]["parts"][0]["text"]
    except (IndexError, KeyError, TypeError) as error:
        raise ValueError("Gemini returned no chat response.") from error
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Gemini returned an empty response.")
    return content


def respond(messages: list[dict[str, str]]) -> ChatResponse:
    """Send conversation messages to Gemini and return a validated ChatResponse."""
    if not settings.gemini_api_key:
        raise AssistantConfigurationError(
            "Set GEMINI_API_KEY or API_KEY in your .env file to enable the AI Assistant."
        )

    system_prompt = build_system_prompt()
    if settings.is_openai_compatible:
        raw_content = _call_openai_compatible(system_prompt, messages)
    else:
        raw_content = _call_native_gemini(system_prompt, messages)

    return _normalize_assistant_response(raw_content)


def test_parse_helper(raw_json: str) -> ChatResponse:
    """Exposed helper for verifying response normalization in tests."""
    return _normalize_assistant_response(raw_json)
