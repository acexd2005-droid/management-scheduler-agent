"""Kênh Discord Outbox: ghi OutMessage vào bảng outbox trong SQLite để discord_bot.py gửi bất đồng bộ."""
from pathlib import Path

import common
from channels.base import MsgKind, OutMessage
import store


def _record_ask_state(msg: OutMessage) -> None:
    """Đồng bộ metadata asks trong logs/state.json khi gửi câu hỏi hậu kiểm qua Discord."""
    meta = msg.meta or {}
    key = meta.get("event_key")
    clean_title = str(meta.get("title") or msg.title or "").strip()
    if not key or not clean_title:
        return
    category = str(meta.get("category", "School"))
    minutes = int(meta.get("minutes") or common.CONFIG["eod"]["default_makeup_minutes"])
    dry_run = bool(meta.get("dry_run", False))
    with common.state_lock():
        st = common.load_state()
        prev = st.get("asks", {}).get(key, {})
        st.setdefault("asks", {})[key] = {
            "title": clean_title,
            "category": category,
            "minutes": minutes,
            "dry_run": dry_run,
            "resolved": bool(prev.get("resolved", False)),
            "auto_fallback": bool(prev.get("auto_fallback", False)),
            "ts": common.now().isoformat(),
        }
        common.save_state(st)


def enqueue(msg: OutMessage, db_path: Path | str | None = None) -> int | None:
    if msg.kind_value == MsgKind.ASK.value and msg.meta.get("event_key"):
        _record_ask_state(msg)
    return store.enqueue(msg, dedupe_key=msg.dedupe_key, db_path=db_path)
