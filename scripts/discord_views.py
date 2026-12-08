"""Các thành phần giao diện Discord (Embed, Persistent Dynamic Button, Modal hậu kiểm [P1])."""
from datetime import datetime
import asyncio
import os
from pathlib import Path
import re
from typing import Any

import discord
from notion_client import Client

import actions
import common
from makeup import engine as mk_engine
from makeup.subtask import create_or_update_child, parse_minutes, resolve_deadline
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


class RetryPartialModalView(discord.ui.View):
    """Nút 'Nhập lại' giữ nguyên dữ liệu cũ khi người dùng gõ sai ô trong Modal Xong 1 phần."""

    def __init__(
        self,
        short_id: str,
        orig_message: Any,
        owner_id: int | None,
        db_path: Path | str | None,
        done_val: str,
        rem_val: str,
        min_val: str,
        dl_val: str,
    ):
        super().__init__(timeout=300)
        self.short_id = short_id
        self.orig_message = orig_message
        self.owner_id = owner_id
        self.db_path = db_path
        self.done_val = done_val
        self.rem_val = rem_val
        self.min_val = min_val
        self.dl_val = dl_val

    @discord.ui.button(label="Nhập lại", emoji="🔄", style=discord.ButtonStyle.primary)
    async def retry_btn(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await ensure_owner(interaction, owner_id=self.owner_id):
            return
        modal = PartialSubtaskModal(
            short_id=self.short_id,
            orig_message=self.orig_message,
            owner_id=self.owner_id,
            db_path=self.db_path,
            done_default=self.done_val,
            remaining_default=self.rem_val,
            minutes_default=self.min_val,
            deadline_default=self.dl_val,
        )
        await interaction.response.send_modal(modal)


class PartialSubtaskModal(discord.ui.Modal, title="Ghi nhận Xong 1 phần & Xếp bù"):
    def __init__(
        self,
        short_id: str,
        orig_message: Any = None,
        owner_id: int | None = None,
        db_path: Path | str | None = None,
        default_minutes: int = 60,
        done_default: str | None = None,
        remaining_default: str | None = None,
        minutes_default: str | None = None,
        deadline_default: str | None = None,
    ):
        super().__init__(timeout=300)
        self.short_id = short_id
        self.orig_message = orig_message
        self.owner_id = owner_id
        self.db_path = db_path

        clamped_min = max(10, min(480, int(default_minutes or 60)))
        eff_min_default = minutes_default if minutes_default is not None else str(clamped_min)

        self.done_input = discord.ui.TextInput(
            label="Đã làm được",
            style=discord.TextStyle.paragraph,
            placeholder="Ví dụ: lý thuyết 4.1–4.3 (không bắt buộc, <=500 ký tự)",
            default=done_default,
            required=False,
            max_length=500,
        )
        self.remaining_input = discord.ui.TextInput(
            label="Phần còn lại cần làm",
            style=discord.TextStyle.short,
            placeholder="Ví dụ: Bài tập 4.4–4.6 (bắt buộc, 3–200 ký tự)",
            default=remaining_default,
            required=True,
            min_length=3,
            max_length=200,
        )
        self.minutes_input = discord.ui.TextInput(
            label="Thời lượng ước tính (phút)",
            style=discord.TextStyle.short,
            placeholder="10–480 (hỗ trợ 60, 1h, 1h30, 90p, 90')",
            default=eff_min_default,
            required=True,
            max_length=20,
        )
        self.deadline_input = discord.ui.TextInput(
            label="Hạn chót (không bắt buộc)",
            style=discord.TextStyle.short,
            placeholder="dd/mm (để trống = lấy ngày thi hoặc +2 ngày)",
            default=deadline_default,
            required=False,
            max_length=20,
        )
        self.add_item(self.done_input)
        self.add_item(self.remaining_input)
        self.add_item(self.minutes_input)
        self.add_item(self.deadline_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await ensure_owner(interaction, owner_id=self.owner_id):
            return

        comp = store.get_component(self.short_id, db_path=self.db_path)
        if not comp:
            await _reply_ephemeral(interaction, "Không tìm thấy thông tin công việc.")
            return

        done_raw = (self.done_input.value or "").strip()
        rem_raw = (self.remaining_input.value or "").strip()
        min_raw = (self.minutes_input.value or "").strip()
        dl_raw = (self.deadline_input.value or "").strip()
        parent_title = str(comp["ref"].get("title") or "")

        errors: list[str] = []
        if len(done_raw) > 500:
            errors.append("• Ô **Đã làm được** không được vượt quá 500 ký tự.")
        if not (3 <= len(rem_raw) <= 200):
            errors.append("• Ô **Phần còn lại cần làm** bắt buộc từ 3–200 ký tự.")

        parsed_mins: int | None = None
        try:
            parsed_mins = parse_minutes(min_raw)
        except ValueError as exc:
            errors.append(f"• Ô **Thời lượng ước tính (phút)** không hợp lệ: {exc}")

        deadline_iso: str | None = None
        try:
            deadline_iso = resolve_deadline(dl_raw, parent_title, rem_raw)
        except ValueError as exc:
            errors.append(f"• Ô **Hạn chót** không hợp lệ: {exc}")

        if errors:
            retry_view = RetryPartialModalView(
                short_id=self.short_id,
                orig_message=self.orig_message,
                owner_id=self.owner_id,
                db_path=self.db_path,
                done_val=done_raw,
                rem_val=rem_raw,
                min_val=min_raw,
                dl_val=dl_raw,
            )
            err_body = "⚠️ Dữ liệu nhập chưa hợp lệ:\n" + "\n".join(errors) + "\n\nBấm **Nhập lại** để chỉnh sửa:"
            await interaction.response.send_message(err_body, view=retry_view, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        ev_key = str(comp["ref"].get("event_key") or "")
        st = common.load_state()
        if common.is_event_resolved(st, ev_key) or not store.consume_component(self.short_id, db_path=self.db_path):
            cur_st = _resolved_status_text(st, ev_key)
            await interaction.followup.send(f"Việc này đã được xử lý ({cur_st})", ephemeral=True)
            return

        res = await asyncio.to_thread(
            actions.handle_status,
            ev_key,
            "partial",
            note=done_raw or None,
            next_task=rem_raw,
            source="discord",
            remaining_minutes=parsed_mins,
            deadline=deadline_iso,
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
        def_min = int(comp["ref"].get("minutes") or common.CONFIG["eod"]["default_makeup_minutes"])
        modal = PartialSubtaskModal(
            short_id=short_id,
            orig_message=interaction.message,
            owner_id=owner_id,
            db_path=db_path,
            default_minutes=def_min,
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


def _fmt_option_button_label(blocks: list[tuple[datetime, datetime]], ref_today=None) -> str:
    if not blocks:
        return "Chọn khung"
    today_d = ref_today or common.now().date()
    s0, e0 = blocks[0]
    diff = (s0.date() - today_d).days
    if diff == 0:
        day_lbl = "Hôm nay"
    elif diff == 1:
        day_lbl = "Mai"
    else:
        day_lbl = s0.strftime("%d/%m")
    suffix = f" (+{len(blocks) - 1} khối)" if len(blocks) > 1 else ""
    return f"{day_lbl} {s0:%H:%M}–{e0:%H:%M}{suffix}"[:80]


def build_proposal_embed_and_view(
    proposal_data: dict[str, Any],
    db_path: Path | str | None = None,
) -> tuple[discord.Embed, discord.ui.View]:
    """Tạo embed + nút chọn khung giờ bù (#xếp-bù) theo SPEC 3.D."""
    task = dict(proposal_data.get("task") or {})
    options: list[list[tuple[datetime, datetime]]] = list(proposal_data.get("options") or [])
    title = str(task.get("title") or "Công việc cần bù")
    cat = str(task.get("category") or "School")
    rem_min = int(task.get("remaining_minutes") or task.get("minutes") or 60)
    score_val = float(task.get("score") or 0.0)
    due_raw = str(task.get("due") or "")
    due_part = f", hạn {due_raw[8:10]}/{due_raw[5:7]}" if len(due_raw) >= 10 else ""

    desc_lines = [f"**[{cat}] {title}** ({rem_min} phút{due_part}, điểm {score_val:.1f})"]
    if not options:
        desc_lines.append("⚠️ Chưa tìm thấy khoảng trống phù hợp trong 72h tới.")
    for idx, opt in enumerate(options, 1):
        spans = ", ".join(f"{s:%d/%m %H:%M}–{e:%H:%M}" for s, e in opt)
        desc_lines.append(f"{idx}. 🗓️ {spans}")

    embed = discord.Embed(
        title="📅 Đề xuất giờ bù",
        description="\n".join(desc_lines)[:4000],
        color=discord.Color.teal(),
    )
    view = discord.ui.View(timeout=None)
    shown_flat: list[list[str]] = []
    for opt in options[:3]:
        ser_blocks = [[s.isoformat(), e.isoformat()] for s, e in opt]
        shown_flat.extend(ser_blocks)
        sid = store.put_component("proposal", {"task": task, "blocks": ser_blocks}, db_path=db_path)
        lbl = _fmt_option_button_label(opt)
        view.add_item(MakeupPickDynamicButton(short_id=sid, label=lbl))

    ctrl_sid = store.put_component(
        "proposal_ctrl",
        {"task": task, "excluded_blocks": shown_flat},
        db_path=db_path,
    )
    view.add_item(MakeupActionDynamicButton(action="more", short_id=ctrl_sid))
    view.add_item(MakeupActionDynamicButton(action="later", short_id=ctrl_sid))
    view.add_item(MakeupActionDynamicButton(action="skip", short_id=ctrl_sid))
    return embed, view


def build_escalation_embed_and_view(
    esc_data: dict[str, Any],
    db_path: Path | str | None = None,
) -> tuple[discord.Embed, discord.ui.View]:
    """Tin nhắn cảnh báo khi task đã bù >= max_attempts (3 lần) chưa xong (SPEC 3.E)."""
    task = dict(esc_data.get("task") or {})
    attempts = int(esc_data.get("attempts") or 3)
    title = str(task.get("title") or "Công việc")
    embed = discord.Embed(
        title="⚠️ Cảnh báo xếp bù nhiều lần",
        description=f'**"{title}"** đã bù **{attempts} lần** chưa xong. Bạn muốn xử lý thế nào?',
        color=discord.Color.orange(),
    )
    sid = store.put_component("escalation", {"task": task, "attempts": attempts}, db_path=db_path)
    view = discord.ui.View(timeout=None)
    for act in ("split", "lower", "keep", "drop"):
        view.add_item(EscalationDynamicButton(action=act, short_id=sid))
    return embed, view


async def process_makeup_pick(
    interaction: discord.Interaction,
    short_id: str,
    owner_id: int | None = None,
    db_path: Path | str | None = None,
    notion: Any = None,
    gcal_service: Any = None,
    config: dict[str, Any] | None = None,
) -> str:
    """Xác nhận chọn 1 phương án giờ bù -> kiểm tra FreeBusy -> tạo sự kiện [Bù] -> cập nhật Notion."""
    if not await ensure_owner(interaction, owner_id=owner_id):
        return "denied"

    comp = store.get_component(short_id, db_path=db_path)
    if comp is None:
        await _reply_ephemeral(interaction, "Không tìm thấy đề xuất giờ bù này.")
        return "missing"

    await interaction.response.defer()
    if not store.consume_component(short_id, db_path=db_path):
        await interaction.followup.send("Đề xuất này đã được xử lý trước đó.", ephemeral=True)
        return "already_consumed"

    task = dict(comp["ref"].get("task") or {})
    raw_blocks = comp["ref"].get("blocks") or []
    blocks = [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in raw_blocks]

    eff_notion = notion if notion is not None else Client(auth=os.environ["NOTION_TOKEN"])
    res = await asyncio.to_thread(
        mk_engine.book_makeup_option,
        eff_notion,
        gcal_service,
        task,
        blocks,
        config,
    )

    if res.get("ok"):
        cancel_sid = store.put_component(
            "mk_cancel",
            {"page_id": task.get("id"), "event_ids": res.get("event_ids", []), "task": task},
            db_path=db_path,
        )
        cancel_view = discord.ui.View(timeout=None)
        cancel_view.add_item(MakeupActionDynamicButton(action="cancel", short_id=cancel_sid))
        upd_embed = discord.Embed(
            title="✅ Đã chốt lịch bù",
            description=res["message"],
            color=discord.Color.green(),
        )
        if interaction.message and hasattr(interaction.message, "edit"):
            await interaction.message.edit(embed=upd_embed, view=cancel_view)
        return "scheduled"

    if res.get("slot_taken"):
        err_embed = discord.Embed(
            title="⚠️ Khung giờ vừa hết trống",
            description=res["message"],
            color=discord.Color.orange(),
        )
        if interaction.message and hasattr(interaction.message, "edit"):
            await interaction.message.edit(embed=err_embed, view=None)
        return "slot_taken"

    err_embed = discord.Embed(title="⚠️ Không thể đặt lịch bù", description=res["message"], color=discord.Color.red())
    if interaction.message and hasattr(interaction.message, "edit"):
        await interaction.message.edit(embed=err_embed, view=None)
    return "error"


class MakeupPickDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mk:pick:(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, short_id: str, label: str = "Chọn khung giờ"):
        super().__init__(
            discord.ui.Button(
                label=label[:80],
                emoji="🗓️",
                style=discord.ButtonStyle.success,
                custom_id=f"mk:pick:{short_id}",
            )
        )
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        lbl = getattr(item, "label", None) or "Chọn khung giờ"
        return cls(short_id=match.group("short_id"), label=lbl)

    async def callback(self, interaction: discord.Interaction) -> None:
        await process_makeup_pick(interaction, self.short_id)


_MK_ACTION_SPEC = {
    "more": ("Gợi ý khác", "🔁", discord.ButtonStyle.primary),
    "later": ("Để 22:45 chốt", "⏭️", discord.ButtonStyle.secondary),
    "skip": ("Bỏ việc này", "🗑️", discord.ButtonStyle.danger),
    "cancel": ("Hủy lịch này", "↩️", discord.ButtonStyle.danger),
}


class MakeupActionDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mk:(?P<action>more|later|skip|cancel):(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, action: str, short_id: str):
        label, emoji, style = _MK_ACTION_SPEC[action]
        super().__init__(
            discord.ui.Button(
                label=label,
                emoji=emoji,
                style=style,
                custom_id=f"mk:{action}:{short_id}",
            )
        )
        self.action = action
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        return cls(action=match.group("action"), short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await ensure_owner(interaction):
            return
        comp = store.get_component(self.short_id)
        if not comp:
            await _reply_ephemeral(interaction, "Không tìm thấy thông tin thao tác.")
            return
        await interaction.response.defer()
        if not store.consume_component(self.short_id):
            await interaction.followup.send("Thao tác này đã được xử lý.", ephemeral=True)
            return

        ref = comp["ref"]
        if self.action == "later":
            await interaction.message.edit(
                embed=discord.Embed(title="⏭️ Đã hoãn tới chốt sổ 22:45", color=discord.Color.light_grey()),
                view=None,
            )
        elif self.action == "skip":
            task = ref.get("task") or {}
            if task.get("id") and os.getenv("NOTION_TOKEN"):
                notion = Client(auth=os.environ["NOTION_TOKEN"])
                await asyncio.to_thread(
                    notion.pages.update,
                    page_id=task["id"],
                    properties={"Makeup status": {"select": {"name": "Skipped"}}},
                )
            await interaction.message.edit(
                embed=discord.Embed(title="🗑️ Đã bỏ qua xếp bù cho việc này", color=discord.Color.dark_grey()),
                view=None,
            )
        elif self.action == "cancel":
            notion = Client(auth=os.environ["NOTION_TOKEN"])
            res = await asyncio.to_thread(
                mk_engine.cancel_scheduled_makeup,
                notion,
                None,
                str(ref.get("page_id") or ""),
                list(ref.get("event_ids") or []),
            )
            await interaction.message.edit(
                embed=discord.Embed(title="↩️ Đã hủy lịch bù", description=res["message"], color=discord.Color.orange()),
                view=None,
            )
        elif self.action == "more":
            from makeup import slots as mk_slots

            task = ref.get("task") or {}
            excl = [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in (ref.get("excluded_blocks") or [])]
            t_cur = common.now()
            busy, _ = await asyncio.to_thread(
                mk_slots.busy_intervals,
                t_cur,
                t_cur + common.timedelta(hours=72) if hasattr(common, "timedelta") else datetime.fromtimestamp(t_cur.timestamp() + 72 * 3600, tz=common.TZ),
                None,
            )
            prop = mk_engine.prepare_proposal_or_escalation(task, t_cur, busy, excluded_slots=excl)
            emb, vw = build_proposal_embed_and_view(prop)
            await interaction.message.edit(embed=emb, view=vw)


_ESC_SPEC = {
    "split": ("Chia nhỏ", "✂️", discord.ButtonStyle.primary),
    "lower": ("Hạ ưu tiên", "⬇️", discord.ButtonStyle.secondary),
    "keep": ("Vẫn xếp tiếp", "📅", discord.ButtonStyle.success),
    "drop": ("Bỏ", "🗑️", discord.ButtonStyle.danger),
}


class EscalationDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"esc:(?P<action>split|lower|keep|drop):(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, action: str, short_id: str):
        label, emoji, style = _ESC_SPEC[action]
        super().__init__(
            discord.ui.Button(
                label=label,
                emoji=emoji,
                style=style,
                custom_id=f"esc:{action}:{short_id}",
            )
        )
        self.action = action
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        return cls(action=match.group("action"), short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await ensure_owner(interaction):
            return
        comp = store.get_component(self.short_id)
        if not comp:
            await _reply_ephemeral(interaction, "Không tìm thấy thông tin việc này.")
            return
        task = comp["ref"].get("task") or {}
        if self.action == "drop":
            await interaction.response.defer()
            if store.consume_component(self.short_id) and task.get("id") and os.getenv("NOTION_TOKEN"):
                notion = Client(auth=os.environ["NOTION_TOKEN"])
                await asyncio.to_thread(
                    notion.pages.update,
                    page_id=task["id"],
                    properties={"Makeup status": {"select": {"name": "Skipped"}}},
                )
            await interaction.message.edit(
                embed=discord.Embed(title="🗑️ Đã bỏ việc bù quá 3 lần", color=discord.Color.dark_grey()),
                view=None,
            )
        elif self.action == "lower":
            await interaction.response.defer()
            if store.consume_component(self.short_id) and task.get("id") and os.getenv("NOTION_TOKEN"):
                notion = Client(auth=os.environ["NOTION_TOKEN"])
                await asyncio.to_thread(
                    notion.pages.update,
                    page_id=task["id"],
                    properties={"Priority": {"select": {"name": "Low"}}, "Makeup status": {"select": {"name": "Queued"}}},
                )
            await interaction.message.edit(
                embed=discord.Embed(title="⬇️ Đã hạ ưu tiên xuống Low", color=discord.Color.light_grey()),
                view=None,
            )
        elif self.action == "keep":
            await interaction.response.defer()
            store.consume_component(self.short_id)
            task_reset = dict(task, makeup_attempts=0)
            t_cur = common.now()
            from datetime import timedelta as _td
            from makeup import slots as mk_slots

            busy, _ = await asyncio.to_thread(mk_slots.busy_intervals, t_cur, t_cur + _td(hours=72), None)
            prop = mk_engine.prepare_proposal_or_escalation(task_reset, t_cur, busy)
            emb, vw = build_proposal_embed_and_view(prop)
            await interaction.message.edit(embed=emb, view=vw)
        elif self.action == "split":
            await _reply_ephemeral(
                interaction,
                "✂️ Hãy dùng nút `Xong 1 phần` hoặc gõ các phần nhỏ ở `#trợ-lý` để tách thành 2–3 việc nhỏ hơn.",
            )
