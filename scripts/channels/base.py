"""Định nghĩa kiểu thông điệp đầu ra dùng chung giữa các kênh (Discord, ntfy)."""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class MsgKind(str, Enum):
    REMINDER = "reminder"
    ASK = "ask"
    ASK_RESULT = "ask_result"
    PROPOSAL = "proposal"
    EOD_REPORT = "eod_report"
    INFO = "info"
    ERROR = "error"


@dataclass
class Button:
    label: str
    action: str
    style: str = "secondary"
    custom_id: str = ""
    emoji: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "action": self.action,
            "style": self.style,
            "custom_id": self.custom_id,
            "emoji": self.emoji,
            "payload": dict(self.payload or {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Button":
        return cls(
            label=str(data.get("label", "")),
            action=str(data.get("action", "")),
            style=str(data.get("style", "secondary")),
            custom_id=str(data.get("custom_id", "")),
            emoji=data.get("emoji"),
            payload=dict(data.get("payload") or {}),
        )


@dataclass
class OutMessage:
    kind: MsgKind | str
    channel_key: str
    title: str
    body: str = ""
    buttons: list[Button] = field(default_factory=list)
    priority: int = 3
    tags: list[str] = field(default_factory=list)
    dedupe_key: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def kind_value(self) -> str:
        return self.kind.value if isinstance(self.kind, MsgKind) else str(self.kind)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind_value,
            "channel_key": self.channel_key,
            "title": self.title,
            "body": self.body,
            "buttons": [b.to_dict() for b in (self.buttons or [])],
            "priority": int(self.priority),
            "tags": list(self.tags or []),
            "dedupe_key": self.dedupe_key,
            "meta": dict(self.meta or {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OutMessage":
        raw_kind = data.get("kind", MsgKind.INFO.value)
        try:
            kind_val: MsgKind | str = MsgKind(raw_kind)
        except ValueError:
            kind_val = str(raw_kind)
        return cls(
            kind=kind_val,
            channel_key=str(data.get("channel_key", "reminders")),
            title=str(data.get("title", "")),
            body=str(data.get("body", "")),
            buttons=[Button.from_dict(b) for b in (data.get("buttons") or [])],
            priority=int(data.get("priority", 3)),
            tags=list(data.get("tags") or []),
            dedupe_key=data.get("dedupe_key"),
            meta=dict(data.get("meta") or {}),
        )
