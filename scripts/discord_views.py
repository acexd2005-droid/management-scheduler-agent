"""Các thành phần giao diện Discord (Embed, Persistent Dynamic Button, Modal hậu kiểm [P1])."""
import asyncio
import os
from pathlib import Path
import re
from typing import Any

import discord

import actions
import common
import store

log = common.get_logger("discord_views")


def get_owner_id(explicit_owner_id: int | None = None) -> int | None:
    if explicit_owner_id is not None:
        return int(explicit_owner_id)
    raw = os.getenv("DISCORD_OWNER_ID", "").strip()
    if not raw or not raw.isdigit() or int(raw) == 0:
        return None
    return int(raw)


async def _reply_ephemeral(interaction: discord.Interaction, text: str) -> None:
    if not interaction.response.is_done():
        await interaction.response.send_message(text, ephemeral=True)
    else:
        await interaction.followup.send(text, ephemeral=True)


async def ensure_owner(interaction: discord.Interaction, owner_id: int | None = None) -> bool:
    target_owner = get_owner_id(owner_id)
    user_id = getattr(getattr(interaction, "user", None), "id", None)
    if target_owner is None or user_id != target_owner:
        await _reply_ephemeral(interaction, "⛔ Không có quyền thực hiện thao tác này.")
        return False
    return True


def build_reminder_embed(payload: dict[str, Any]) -> discord.Embed:
    """Tạo embed cho kênh #nhắc-lịch (hoặc thông báo chung)."""
    title = str(payload.get("title") or "⏰ Nhắc lịch")
    body = str(payload.get("body") or "")
    return discord.Embed(title=title[:256], description=body[:4000], color=discord.Color.blurple())


def build_disabled_ask_view(short_id: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Đã xong",
            emoji="✅",
            style=discord.ButtonStyle.success,
            custom_id=f"ask:completed:{short_id}",
            disabled=True,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Xong 1 phần",
            emoji="🔄",
            style=discord.ButtonStyle.primary,
            custom_id=f"ask:partial:{short_id}",
            disabled=True,
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Chưa xong – Xếp bù",
            emoji="⏳",
            style=discord.ButtonStyle.secondary,
            custom_id=f"ask:overdue:{short_id}",
            disabled=True,
        )
    )
    return view


def build_followup_embed_and_view(
    payload: dict[str, Any],
    db_path: Path | str | None = None,
) -> tuple[discord.Embed, discord.ui.View, str]:
    """Tạo embed + 3 nút persistent hậu kiểm [P1] và lưu ánh xạ short_id vào component_map."""
    meta = dict(payload.get("meta") or {})
    title = str(meta.get("title") or payload.get("title") or "Công việc [P1]")
    category = str(meta.get("category") or "School")
    minutes = int(meta.get("minutes") or common.CONFIG["eod"]["default_makeup_minutes"])
    start_hm = str(meta.get("start_hm") or "")
    end_hm = str(meta.get("end_hm") or "")

    ref = {
        "event_key": str(meta.get("event_key") or ""),
        "title": title,
        "category": category,
        "minutes": minutes,
        "start_hm": start_hm,
        "end_hm": end_hm,
    }
    short_id = store.put_component("ask", ref, db_path=db_path)

    if start_hm and end_hm:
        desc = f"**{title}**   ({start_hm}–{end_hm}, {minutes} phút)\nBạn đã hoàn thành chưa?"
    else:
        desc = f"**{title}** ({minutes} phút)\nBạn đã hoàn thành chưa?"

    embed = discord.Embed(
        title=f"⌛ Hết giờ block • [{category}]",
        description=desc[:4000],
        color=discord.Color.gold(),
    )

    view = discord.ui.View(timeout=None)
    view.add_item(AskDynamicButton(action="completed", short_id=short_id))
    view.add_item(AskDynamicButton(action="partial", short_id=short_id))
    view.add_item(AskDynamicButton(action="overdue", short_id=short_id))
    return embed, view, short_id


async def _finalize_ask_message(orig_message: Any, short_id: str, result_text: str, ok: bool = True) -> None:
    if orig_message is None or not hasattr(orig_message, "edit"):
        return
    disabled_view = build_disabled_ask_view(short_id)
    embeds = getattr(orig_message, "embeds", None) or []
    if embeds:
        old = embeds[0]
        new_desc = f"{old.description or ''}\n\n{result_text}".strip()[:4000]
        new_color = discord.Color.green() if ok else discord.Color.red()
        updated_embed = discord.Embed(title=old.title, description=new_desc, color=new_color)
        await orig_message.edit(embed=updated_embed, view=disabled_view)
    else:
        await orig_message.edit(content=result_text, view=disabled_view)


def _resolved_status_text(st: dict[str, Any], event_key: str) -> str:
    return (
        st.get("events", {}).get(event_key, {}).get("status")
        or st.get("asks", {}).get(event_key, {}).get("status")
        or "đã chốt"
    )


class CompletedNoteModal(discord.ui.Modal, title="Xác nhận Hoàn thành"):
    note_input = discord.ui.TextInput(
        label="Ghi chú tiến độ (không bắt buộc)",
        style=discord.TextStyle.paragraph,
        placeholder="Nhập nhanh kết quả vừa làm được hoặc để trống...",
        required=False,
        max_length=500,
    )

    def __init__(
        self,
        short_id: str,
        orig_message: Any = None,
        owner_id: int | None = None,
        db_path: Path | str | None = None,
    ):
        super().__init__(timeout=300)
        self.short_id = short_id
        self.orig_message = orig_message
        self.owner_id = owner_id
        self.db_path = db_path

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await ensure_owner(interaction, owner_id=self.owner_id):
            return
        await interaction.response.defer(ephemeral=True)

        comp = store.get_component(self.short_id, db_path=self.db_path)
        if not comp:
            await interaction.followup.send("Không tìm thấy thông tin công việc.", ephemeral=True)
            return
        ev_key = str(comp["ref"].get("event_key") or "")
        st = common.load_state()
        if common.is_event_resolved(st, ev_key) or not store.consume_component(self.short_id, db_path=self.db_path):
            cur_st = _resolved_status_text(st, ev_key)
            await interaction.followup.send(f"Việc này đã được xử lý ({cur_st})", ephemeral=True)
            return

        note_val = (self.note_input.value or "").strip() or None
        res = await asyncio.to_thread(
            actions.handle_status,
            ev_key,
            "completed",
            note=note_val,
            source="discord",
        )
        await _finalize_ask_message(self.orig_message, self.short_id, res["message"], ok=bool(res["ok"]))
        await interaction.followup.send(res["message"], ephemeral=True)


class PartialPhase1Modal(discord.ui.Modal, title="Ghi nhận Xong 1 phần"):
    done_input = discord.ui.TextInput(
        label="Đã làm được",
        style=discord.TextStyle.paragraph,
        placeholder="Ví dụ: Đã đọc xong lý thuyết mục 4.1–4.3",
        required=False,
        max_length=500,
    )
    remaining_input = discord.ui.TextInput(
        label="Phần còn lại",
        style=discord.TextStyle.short,
        placeholder="Ví dụ: Làm bài tập 4.4–4.6",
        required=False,
        max_length=200,
    )

    def __init__(
        self,
        short_id: str,
        orig_message: Any = None,
        owner_id: int | None = None,
        db_path: Path | str | None = None,
    ):
        super().__init__(timeout=300)
        self.short_id = short_id
        self.orig_message = orig_message
        self.owner_id = owner_id
        self.db_path = db_path

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await ensure_owner(interaction, owner_id=self.owner_id):
            return
        await interaction.response.defer(ephemeral=True)

        comp = store.get_component(self.short_id, db_path=self.db_path)
        if not comp:
            await interaction.followup.send("Không tìm thấy thông tin công việc.", ephemeral=True)
            return
        ev_key = str(comp["ref"].get("event_key") or "")
        st = common.load_state()
        if common.is_event_resolved(st, ev_key) or not store.consume_component(self.short_id, db_path=self.db_path):
            cur_st = _resolved_status_text(st, ev_key)
            await interaction.followup.send(f"Việc này đã được xử lý ({cur_st})", ephemeral=True)
            return

        done_val = (self.done_input.value or "").strip() or None
        rem_val = (self.remaining_input.value or "").strip() or None
        res = await asyncio.to_thread(
            actions.handle_status,
            ev_key,
            "partial",
            note=done_val,
            next_task=rem_val,
            source="discord",
        )
        await _finalize_ask_message(self.orig_message, self.short_id, res["message"], ok=bool(res["ok"]))
        await interaction.followup.send(res["message"], ephemeral=True)


async def process_ask_click(
    interaction: discord.Interaction,
    action: str,
    short_id: str,
    owner_id: int | None = None,
    db_path: Path | str | None = None,
) -> str:
    """Xử lý sự kiện bấm 1 trong 3 nút hậu kiểm [P1]."""
    if not await ensure_owner(interaction, owner_id=owner_id):
        return "denied"

    comp = store.get_component(short_id, db_path=db_path)
    if comp is None:
        await _reply_ephemeral(interaction, "Không tìm thấy thông tin công việc.")
        return "missing"

    ev_key = str(comp["ref"].get("event_key") or "")
    st = common.load_state()
    if comp["consumed_at"] is not None or common.is_event_resolved(st, ev_key):
        cur_st = _resolved_status_text(st, ev_key)
        await _reply_ephemeral(interaction, f"Việc này đã được xử lý ({cur_st})")
        return "already_resolved"

    if action == "completed":
        modal = CompletedNoteModal(
            short_id=short_id,
            orig_message=interaction.message,
            owner_id=owner_id,
            db_path=db_path,
        )
        await interaction.response.send_modal(modal)
        return "modal_completed"

    if action == "partial":
        modal = PartialPhase1Modal(
            short_id=short_id,
            orig_message=interaction.message,
            owner_id=owner_id,
            db_path=db_path,
        )
        await interaction.response.send_modal(modal)
        return "modal_partial"

    if action == "overdue":
        await interaction.response.defer()
        if not store.consume_component(short_id, db_path=db_path):
            cur_st = _resolved_status_text(common.load_state(), ev_key)
            await interaction.followup.send(f"Việc này đã được xử lý ({cur_st})", ephemeral=True)
            return "already_resolved"
        mins = comp["ref"].get("minutes")
        res = await asyncio.to_thread(
            actions.handle_status,
            ev_key,
            "overdue",
            minutes=int(mins) if mins is not None else None,
            source="discord",
        )
        await _finalize_ask_message(interaction.message, short_id, res["message"], ok=bool(res["ok"]))
        return "overdue"

    await _reply_ephemeral(interaction, f"Hành động không hợp lệ: {action}")
    return "invalid"


_BUTTON_SPEC = {
    "completed": ("Đã xong", "✅", discord.ButtonStyle.success),
    "partial": ("Xong 1 phần", "🔄", discord.ButtonStyle.primary),
    "overdue": ("Chưa xong – Xếp bù", "⏳", discord.ButtonStyle.secondary),
}


class AskDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"ask:(?P<action>completed|partial|overdue):(?P<short_id>[a-z2-7]{10})",
):
    """Persistent Dynamic Button sống sót qua các lần restart của discord_bot.py."""

    def __init__(self, action: str, short_id: str):
        label, emoji, style = _BUTTON_SPEC[action]
        super().__init__(
            discord.ui.Button(
                label=label,
                emoji=emoji,
                style=style,
                custom_id=f"ask:{action}:{short_id}",
            )
        )
        self.action = action
        self.short_id = short_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Item[Any],
        match: re.Match[str],
        /,
    ) -> "AskDynamicButton":
        return cls(action=match.group("action"), short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        await process_ask_click(interaction, self.action, self.short_id)
