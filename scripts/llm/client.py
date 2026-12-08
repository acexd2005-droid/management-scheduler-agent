"""Client gọi Gemini / Anthropic REST API với timeout 20 giây (không bao giờ ghi/in LLM_API_KEY ra log)."""
import os
from typing import Any

import httpx

import common


def call_provider(prompt: str, config: dict[str, Any] | None = None) -> str:
    """Gọi LLM provider theo config.llm.provider ('gemini' | 'anthropic') và trả về chuỗi text phản hồi."""
    cfg = config if config is not None else common.CONFIG
    llm_cfg = cfg.get("llm") or {}
    provider = str(llm_cfg.get("provider") or "gemini").strip().lower()
    model = str(llm_cfg.get("model") or "gemini-2.5-flash").strip()
    timeout_sec = float(llm_cfg.get("timeout_seconds") or 20.0)
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Chưa cấu hình LLM_API_KEY trong .env")

    if provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        resp = httpx.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            },
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        body = resp.json()
        candidates = body.get("candidates") or []
        parts = (((candidates[0] if candidates else {}).get("content") or {}).get("parts")) or []
        return str((parts[0] if parts else {}).get("text") or "")

    if provider == "anthropic":
        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 512,
                "temperature": 0.1,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        body = resp.json()
        blocks = body.get("content") or []
        return str((blocks[0] if blocks else {}).get("text") or "")

    raise ValueError(f"LLM provider không được hỗ trợ: {provider!r}")
