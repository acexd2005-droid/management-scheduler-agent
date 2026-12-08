#!/usr/bin/env python3
"""Daemon Discord Bot (discord.py 2.x): gửi thông điệp từ SQLite outbox, ghi heartbeat & xử lý nút hậu kiểm [P1]."""
import argparse
import asyncio
import fcntl
import os
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))
import discord  # noqa: E402
from discord.ext import commands, tasks  # noqa: E402

import channels  # noqa: E402
from channels.base import OutMessage  # noqa: E402
import common  # noqa: E402
import discord_views  # noqa: E402
import store  # noqa: E402

log = common.get_logger("discord_bot")
MAX_OUTBOX_ATTEMPTS = 3


def create_bot_intents(config: dict[str, Any] | None = None) -> discord.Intents:
    """Khởi tạo Discord Intents: tắt Message Content Intent ở Phase 1–4; chỉ bật khi llm.enabled=true."""
    cfg = config if config is not None else common.CONFIG
    intents = discord.Intents.default()
    intents.guilds = True
    intents.messages = True
    intents.message_content = bool((cfg.get("llm") or {}).get("enabled", False))
    return intents


def resolve_guild_channels(
    guild: Any,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ánh xạ khóa kênh logic (reminders, followup, makeup, eod, assistant) sang TextChannel trong guild."""
    cfg = config if config is not None else common.CONFIG
    wanted: dict[str, str] = dict(((cfg.get("discord") or {}).get("channel_names") or {}))
    text_channels = list(getattr(guild, "text_channels", []) or [])
    by_exact = {c.name: c for c in text_channels if getattr(c, "name", None)}
    by_lower = {c.name.lower(): c for c in text_channels if getattr(c, "name", None)}

    resolved: dict[str, Any] = {}
    for key, ch_name in wanted.items():
        found = by_exact.get(ch_name) or by_lower.get(ch_name.lower())
        if found is not None:
            resolved[key] = found
    return resolved


async def deliver_outbox_batch(
    channel_map: dict[str, Any],
    db_path: Path | str | None = None,
    max_attempts: int = MAX_OUTBOX_ATTEMPTS,
    limit: int = 20,
) -> dict[str, int]:
    """Đọc các bản ghi outbox đang pending và gửi lên kênh Discord tương ứng; quá 3 lần lỗi -> fallback ntfy."""
    pending = store.fetch_pending(limit=limit, db_path=db_path)
    stats = {"sent": 0, "retried": 0, "fallback": 0}

    for item in pending:
        oid = int(item["id"])
        ch_key = str(item["channel_key"])
        kind = str(item["kind"])
        payload = dict(item["payload"])
        ch = channel_map.get(ch_key)

        try:
            if ch is None:
                raise RuntimeError(f"Chưa tìm thấy kênh Discord cho channel_key={ch_key!r}")
            if kind == "ask":
                embed, view, _ = discord_views.build_followup_embed_and_view(payload, db_path=db_path)
                sent_msg = await ch.send(embed=embed, view=view)
            else:
                embed = discord_views.build_reminder_embed(payload)
                sent_msg = await ch.send(embed=embed)
            msg_id = str(getattr(sent_msg, "id", "") or "")
            store.mark_sent(oid, discord_msg_id=msg_id or None, db_path=db_path)
            stats["sent"] += 1
        except Exception as exc:
            attempts = store.increment_attempt(oid, db_path=db_path)
            log.warning("Gửi outbox id=%d thất bại (lần %d/%d): %s", oid, attempts, max_attempts, exc)
            if attempts >= max_attempts:
                store.mark_failed(oid, status="fallback_ntfy", db_path=db_path)
                await asyncio.to_thread(channels.ntfy_channel.send, OutMessage.from_dict(payload))
                stats["fallback"] += 1
            else:
                stats["retried"] += 1

    return stats


class SchedulerDiscordBot(commands.Bot):
    def __init__(self, config: dict[str, Any] | None = None, db_path: Path | str | None = None):
        self.cfg = config if config is not None else common.CONFIG
        self.db_path = db_path
        self.channel_map: dict[str, Any] = {}
        poll_sec = float(((self.cfg.get("discord") or {}).get("outbox_poll_seconds") or 5))
        super().__init__(command_prefix="!", intents=create_bot_intents(self.cfg))
        self.outbox_loop.change_interval(seconds=max(2.0, poll_sec))

    async def setup_hook(self) -> None:
        store.init_db(self.db_path)
        self.add_dynamic_items(discord_views.AskDynamicButton)
        self.heartbeat_loop.start()
        self.outbox_loop.start()

    def _refresh_channels(self) -> dict[str, Any]:
        raw_gid = os.getenv("DISCORD_GUILD_ID", "").strip()
        guild = None
        if raw_gid and raw_gid.isdigit() and int(raw_gid) > 0:
            guild = self.get_guild(int(raw_gid))
        if guild is None and self.guilds:
            guild = self.guilds[0]
        if guild is not None:
            self.channel_map = resolve_guild_channels(guild, self.cfg)
        return self.channel_map

    async def on_ready(self) -> None:
        cmap = self._refresh_channels()
        store.beat("discord_bot", db_path=self.db_path)
        log.info(
            "Discord bot đã sẵn sàng: user=%s, kênh đã ánh xạ=%s",
            getattr(self.user, "name", "unknown"),
            sorted(cmap.keys()),
        )

    @tasks.loop(seconds=30.0)
    async def heartbeat_loop(self) -> None:
        store.beat("discord_bot", db_path=self.db_path)

    @heartbeat_loop.before_loop
    async def _before_heartbeat(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=5.0)
    async def outbox_loop(self) -> None:
        if not self.channel_map:
            self._refresh_channels()
        if not self.channel_map:
            return
        await deliver_outbox_batch(self.channel_map, db_path=self.db_path)

    @outbox_loop.before_loop
    async def _before_outbox(self) -> None:
        await self.wait_until_ready()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Daemon Discord Bot cho Management Scheduler Agent")
    ap.add_argument("--dry-run", action="store_true", help="Kiểm tra cấu hình, DB và intents mà không mở kết nối mạng")
    args = ap.parse_args(argv)

    ver = store.init_db()
    intents = create_bot_intents()
    has_token = bool(os.getenv("DISCORD_BOT_TOKEN", "").strip())
    has_owner = bool(discord_views.get_owner_id())
    raw_gid = os.getenv("DISCORD_GUILD_ID", "").strip()
    has_guild = bool(raw_gid and raw_gid.isdigit() and int(raw_gid) > 0)

    if args.dry_run:
        print(
            f"[DRY-RUN] discord_bot sẵn sàng: schema_v={ver}, message_content={intents.message_content}, "
            f"env(token={has_token}, owner_id={has_owner}, guild_id={has_guild}), "
            f"channels={list((common.CONFIG.get('discord', {}).get('channel_names') or {}).values())}"
        )
        return 0

    if not has_token:
        log.error("Chưa cấu hình DISCORD_BOT_TOKEN trong .env — dừng khởi động.")
        return 1

    lock_file = open(common.LOGS / ".discord_bot.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("Một tiến trình discord_bot khác đang chạy, thoát.")
        return 0

    bot = SchedulerDiscordBot()
    bot.run(os.environ["DISCORD_BOT_TOKEN"].strip(), log_handler=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
