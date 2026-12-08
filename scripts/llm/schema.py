"""Kiểm tra nghiêm ngặt schema JSON đầu ra của LLM bằng Pydantic (SPEC v2 — 5.B)."""
import json
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

IntentType = Literal[
    "complete",
    "partial",
    "overdue",
    "schedule_makeup",
    "reschedule",
    "cancel_makeup",
    "query_today",
    "query_queue",
    "query_exam",
    "unknown",
]

CategoryType = Literal["School", "Workspace", "Habit"]


class ParsedIntent(BaseModel):
    intent: IntentType
    task_query: str = ""
    category: CategoryType | None = None
    done_note: str | None = None
    remaining: str | None = None
    minutes: int | None = Field(default=None, ge=1, le=600)
    preferred_time: str | None = None
    deadline: str | None = None
    confidence: float = Field(..., ge=0.0, le=1.0)


def _extract_json_str(raw: str) -> str:
    s = (raw or "").strip()
    m_fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.DOTALL | re.IGNORECASE)
    if m_fence:
        return m_fence.group(1).strip()
    first = s.find("{")
    last = s.rfind("}")
    if first != -1 and last != -1 and last > first:
        return s[first : last + 1]
    return s


def validate_intent_json(raw: str) -> ParsedIntent:
    """Parse chuỗi JSON từ LLM và validate qua Pydantic ParsedIntent; lỗi bất kỳ đều raise ValueError."""
    cleaned = _extract_json_str(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM không trả về JSON hợp lệ: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Đầu ra LLM phải là một JSON object.")
    try:
        return ParsedIntent.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"JSON của LLM sai schema: {exc}") from exc
