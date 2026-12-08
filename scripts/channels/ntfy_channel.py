"""Kênh ntfy.sh bọc ntfy_publish() và send_ask_ntfy() tương thích y hệt v1.4."""
from typing import Any

import common
from channels.base import MsgKind, OutMessage


def send(msg: OutMessage) -> dict[str, Any] | None:
    """Gửi OutMessage qua ntfy.sh giữ nguyên hành vi và định dạng header của v1.4."""
    if msg.kind_value == MsgKind.ASK.value and msg.meta.get("event_key"):
        meta = msg.meta
        return common.send_ask_ntfy(
            key=str(meta["event_key"]),
            title=str(meta.get("title") or msg.title),
            category=str(meta.get("category", "School")),
            minutes=int(meta.get("minutes") or common.CONFIG["eod"]["default_makeup_minutes"]),
            dry_run=bool(meta.get("dry_run", False)),
        )
    return common.ntfy_publish(
        msg.title,
        msg.body,
        priority=msg.priority,
        tags=list(msg.tags) if msg.tags else None,
    )
