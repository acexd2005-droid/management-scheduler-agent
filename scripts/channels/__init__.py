"""Bộ điều phối kênh thông báo (Discord outbox + fallback/mirror ntfy.sh)."""
from datetime import datetime
from pathlib import Path
from typing import Any

import common
from channels import discord_outbox, ntfy_channel
from channels.base import Button, MsgKind, OutMessage
import store

__all__ = [
    "Button",
    "MsgKind",
    "OutMessage",
    "bot_alive",
    "dispatch",
]


def bot_alive(
    threshold: int | None = None,
    now_dt: datetime | None = None,
    db_path: Path | str | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Kiểm tra heartbeat của discord_bot không vượt quá threshold giây (mặc định 180s)."""
    cfg = config if config is not None else common.CONFIG
    ch_cfg = cfg.get("channels", {})
    max_age = int(threshold if threshold is not None else ch_cfg.get("heartbeat_timeout_sec", 180))
    last = store.last_beat("discord_bot", db_path=db_path)
    if last is None:
        return False
    ref = now_dt if now_dt is not None else common.now()
    aware = ref.tzinfo is not None and ref.tzinfo.utcoffset(ref) is not None
    ref_local = ref.astimezone(common.TZ) if aware else ref.replace(tzinfo=common.TZ)
    age_sec = (ref_local - last).total_seconds()
    return age_sec <= max_age


def dispatch(
    msg: OutMessage,
    config: dict[str, Any] | None = None,
    db_path: Path | str | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Chọn kênh gửi theo config.channels.primary và trạng thái sống của Discord bot."""
    cfg = config if config is not None else common.CONFIG
    ch_cfg = cfg.get("channels", {})
    primary = str(ch_cfg.get("primary", "ntfy")).strip().lower()
    timeout_sec = int(ch_cfg.get("heartbeat_timeout_sec", 180))
    mirror = bool(ch_cfg.get("mirror_ntfy", False))

    if primary == "discord" and bot_alive(
        threshold=timeout_sec, now_dt=now_dt, db_path=db_path, config=cfg
    ):
        oid = discord_outbox.enqueue(msg, db_path=db_path)
        ntfy_res = ntfy_channel.send(msg) if mirror else None
        return {
            "channel": "discord",
            "outbox_id": oid,
            "mirrored": mirror,
            "ntfy_result": ntfy_res,
        }

    if primary == "discord":
        common.get_logger("channels").warning(
            "Discord bot heartbeat quá %ds hoặc chưa chạy → fallback sang ntfy cho '%s'",
            timeout_sec,
            msg.title,
        )
    res = ntfy_channel.send(msg)
    return {
        "channel": "ntfy",
        "fallback": primary == "discord",
        "result": res,
    }
