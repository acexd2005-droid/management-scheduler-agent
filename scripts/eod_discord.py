"""Bảng điều khiển Chốt sổ 22:45 tương tác theo Thread trên Discord (#chốt-sổ) & Tóm tắt sáng 07:45."""
import asyncio
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
from typing import Any

import discord
from notion_client import Client

import common
import discord_views as dv
import eod_reconcile as eod
from makeup import engine as mk_engine, slots as mk_slots
import store

log = common.get_logger("eod_discord")


async def get_or_create_eod_thread(
    eod_channel: Any,
    day_iso: str,
    thread_name: str,
    db_path: Path | str | None = None,
) -> tuple[Any, bool]:
    """Lấy hoặc tạo thread 'Chốt sổ dd/mm' cho ngày day_iso (dedupe khi chạy lại --force)."""
    saved_tid = store.get_eod_thread(day_iso, db_path=db_path)
    if saved_tid:
        guild = getattr(eod_channel, "guild", None)
        if guild is not None and hasattr(guild, "get_thread") and saved_tid.isdigit():
            found = guild.get_thread(int(saved_tid))
            if found is not None:
                return found, False
        for th in (getattr(eod_channel, "threads", None) or []):
            if str(getattr(th, "id", "")) == str(saved_tid):
                return th, False

    for th in (getattr(eod_channel, "threads", None) or []):
        if getattr(th, "name", None) == thread_name:
            store.save_eod_thread(day_iso, str(th.id), db_path=db_path)
            return th, False

    try:
        starter = await eod_channel.send(f"📋 **{thread_name}** — Bảng điều khiển đối soát cuối ngày")
        thread = await starter.create_thread(name=thread_name)
        store.save_eod_thread(day_iso, str(thread.id), db_path=db_path)
        return thread, True
    except Exception as exc:
        log.warning("Không tạo được thread '%s', gửi trực tiếp vào kênh #chốt-sổ: %s", thread_name, exc)
        return eod_channel, False


def build_overview_embed(bundle: dict[str, Any]) -> discord.Embed:
    ov = bundle.get("overview") or {}
    lines = [
        f"• **Tầng 1 (ưu tiên xếp bù ngay):** `{ov.get('tier1_count', 0)}` việc",
        f"• **Tầng 2 (ngăn kéo dự phòng):** `{ov.get('tier2_count', 0)}` việc",
        f"• **Chưa xác nhận (`pending_check`):** `{ov.get('pending_check_count', 0)}` việc",
        f"• **Đã hoàn thành hôm nay:** `{ov.get('completed_today_count', 0)}` việc",
        f"• **Cân đối 48h tới:** cần bù **{ov.get('needed_minutes_48h', 0)} phút** / trống **{ov.get('free_minutes_48h', 0)} phút**",
    ]
    errs = ov.get("errors") or []
    if errs:
        lines.append(f"⚠️ **Lỗi nguồn dữ liệu:** {'; '.join(errs)[:250]}")
    return discord.Embed(
        title=f"📊 Tổng quan {bundle.get('thread_name', 'Chốt sổ')}",
        description="\n".join(lines),
        color=discord.Color.blue(),
    )


async def process_eod_all_preview(
    interaction: discord.Interaction,
    short_id: str,
    owner_id: int | None = None,
    db_path: Path | str | None = None,
) -> str | None:
    """Bước 1 của 'Chốt tất cả gợi ý': chỉ hiển thị danh sách sự kiện sẽ tạo, TUYỆT ĐỐI chưa ghi Calendar."""
    if not await dv.ensure_owner(interaction, owner_id=owner_id):
        return None
    comp = store.get_component(short_id, db_path=db_path)
    if comp is None:
        await dv._reply_ephemeral(interaction, "Không tìm thấy gói gợi ý chốt sổ.")
        return None

    plan = list(comp["ref"].get("plan") or [])
    if not plan:
        await dv._reply_ephemeral(interaction, "Không có khung giờ gợi ý nào để chốt.")
        return None

    confirm_sid = store.put_component("eod_confirm", {"plan": plan}, db_path=db_path)
    total_events = sum(len(item.get("blocks") or []) for item in plan)

    lines = [f"Bạn sắp tạo **{total_events} sự kiện `[Bù]`** cho **{len(plan)} công việc Tầng 1**:"]
    for idx, item in enumerate(plan, 1):
        task = item.get("task") or {}
        spans = ", ".join(
            f"{datetime.fromisoformat(s):%d/%m %H:%M}–{datetime.fromisoformat(e):%H:%M}"
            for s, e in (item.get("blocks") or [])
        )
        lines.append(f"{idx}. **[{task.get('category', 'School')}] {task.get('title', '')}** → {spans}")

    preview_embed = discord.Embed(
        title="🔎 Xác nhận chốt tất cả gợi ý",
        description="\n".join(lines)[:4000],
        color=discord.Color.gold(),
    )
    view = discord.ui.View(timeout=None)
    view.add_item(EodConfirmDynamicButton(action="confirm", short_id=confirm_sid, count=total_events))
    view.add_item(EodConfirmDynamicButton(action="cancel", short_id=confirm_sid))
    await interaction.response.send_message(embed=preview_embed, view=view, ephemeral=True)
    return confirm_sid


async def process_eod_all_confirm(
    interaction: discord.Interaction,
    confirm_sid: str,
    owner_id: int | None = None,
    db_path: Path | str | None = None,
    notion: Any = None,
    gcal_service: Any = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bước 2 của 'Chốt tất cả': tạo sự kiện sau xác nhận lần 2; bỏ qua khung hết trống giữa chừng và báo rõ."""
    if not await dv.ensure_owner(interaction, owner_id=owner_id):
        return {"status": "denied", "created": [], "skipped_busy": [], "errors": []}

    comp = store.get_component(confirm_sid, db_path=db_path)
    if comp is None:
        await dv._reply_ephemeral(interaction, "Không tìm thấy yêu cầu xác nhận này.")
        return {"status": "missing", "created": [], "skipped_busy": [], "errors": []}

    await interaction.response.defer(ephemeral=True)
    if not store.consume_component(confirm_sid, db_path=db_path):
        await interaction.followup.send("Gói gợi ý này đã được chốt trước đó.", ephemeral=True)
        return {"status": "already_consumed", "created": [], "skipped_busy": [], "errors": []}

    plan = list(comp["ref"].get("plan") or [])
    if not plan:
        msg = "Không có sự kiện nào trong danh sách cần tạo."
        await interaction.followup.send(msg, ephemeral=True)
        return {"status": "ok", "created": [], "skipped_busy": [], "errors": [], "message": msg}

    eff_notion = notion if notion is not None else Client(auth=os.environ["NOTION_TOKEN"])
    created: list[dict[str, Any]] = []
    skipped_busy: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for item in plan:
        task = dict(item.get("task") or {})
        blocks = [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in (item.get("blocks") or [])]
        res = await asyncio.to_thread(
            mk_engine.book_makeup_option,
            eff_notion,
            gcal_service,
            task,
            blocks,
            config,
        )
        if res.get("ok"):
            created.append({
                "page_id": task.get("id"),
                "title": task.get("title"),
                "event_ids": res.get("event_ids", []),
            })
        elif res.get("slot_taken"):
            skipped_busy.append({
                "page_id": task.get("id"),
                "title": task.get("title"),
                "reason": res.get("message"),
            })
        else:
            errors.append({
                "page_id": task.get("id"),
                "title": task.get("title"),
                "reason": res.get("message"),
            })

    msg_lines = [f"✅ Đã tạo lịch bù cho **{len(created)}/{len(plan)}** việc Tầng 1."]
    if skipped_busy:
        msg_lines.append("⚠️ **Đã bỏ qua do khung giờ vừa hết trống:**")
        for sb in skipped_busy:
            msg_lines.append(f"  • {sb['title']} ({sb['reason']})")
    if errors:
        msg_lines.append("⚠️ **Lỗi khi đặt lịch:**")
        for er in errors:
            msg_lines.append(f"  • {er['title']}: {er['reason']}")

    summary_msg = "\n".join(msg_lines)
    await interaction.followup.send(summary_msg, ephemeral=True)
    return {
        "status": "ok",
        "created": created,
        "skipped_busy": skipped_busy,
        "errors": errors,
        "message": summary_msg,
    }


class Tier2TaskSelect(discord.ui.Select):
    def __init__(self, items_by_id: dict[str, dict[str, Any]], db_path: Path | str | None = None):
        self.items_by_id = items_by_id
        self.db_path = db_path
        options = [
            discord.SelectOption(
                label=f"[{it.get('category', 'School')}] {it.get('title', '')}"[:100],
                value=str(pid),
                description=f"Thời lượng: {it.get('minutes', 60)}p • Hạn: {str(it.get('due') or '—')[:10]}"[:100],
            )
            for pid, it in list(items_by_id.items())[:25]
        ]
        super().__init__(
            placeholder="Xin đề xuất cho 1 việc…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await dv.ensure_owner(interaction):
            return
        chosen_id = self.values[0]
        task = self.items_by_id.get(chosen_id)
        if not task:
            await dv._reply_ephemeral(interaction, "Không tìm thấy việc đã chọn.")
            return
        await interaction.response.defer(ephemeral=True)
        t_cur = common.now()
        busy, _ = await asyncio.to_thread(mk_slots.busy_intervals, t_cur, t_cur + timedelta(hours=72), None)
        prop = mk_engine.prepare_proposal_or_escalation(task, t_cur, busy, db_path=self.db_path)
        if prop["kind"] == "escalation":
            emb, vw = dv.build_escalation_embed_and_view(prop, db_path=self.db_path)
        else:
            emb, vw = dv.build_proposal_embed_and_view(prop, db_path=self.db_path)
        await interaction.followup.send(embed=emb, view=vw, ephemeral=True)


def build_tier2_embed_and_view(
    tier2_items: list[dict[str, Any]],
    db_path: Path | str | None = None,
) -> tuple[discord.Embed, discord.ui.View]:
    """Tầng 2: một embed danh sách (không có nút slot cho từng việc) kèm Select Menu xin đề xuất 1 việc."""
    lines = []
    items_by_id: dict[str, dict[str, Any]] = {}
    for idx, it in enumerate(tier2_items[:25], 1):
        pid = str(it.get("id") or f"t2-{idx}")
        items_by_id[pid] = it
        due_s = str(it.get("due") or "—")[:10]
        lines.append(f"{idx}. `[{it.get('category', 'School')}]` **{it.get('title', '')}** ({it.get('minutes', 60)}p • Due {due_s})")

    embed = discord.Embed(
        title=f"📦 Tầng 2 — {eod.BACKLOG_LABEL}",
        description="\n".join(lines)[:4000] if lines else "Không có việc Tầng 2 tồn đọng.",
        color=discord.Color.light_grey(),
    )
    view = discord.ui.View(timeout=None)
    if items_by_id:
        view.add_item(Tier2TaskSelect(items_by_id, db_path=db_path))
    return embed, view


async def deliver_interactive_eod(
    eod_channel: Any,
    bundle: dict[str, Any],
    db_path: Path | str | None = None,
) -> Any:
    """Đăng trọn bộ bảng điều khiển Chốt sổ 22:45 vào thread của ngày hôm đó trên #chốt-sổ."""
    day_iso = str(bundle.get("date") or common.now().date().isoformat())
    thread_name = str(bundle.get("thread_name") or f"Chốt sổ {day_iso[8:10]}/{day_iso[5:7]}")
    target, _ = await get_or_create_eod_thread(eod_channel, day_iso, thread_name, db_path=db_path)

    # 1) Tổng quan
    await target.send(embed=build_overview_embed(bundle))

    # 2) Chưa xác nhận (pending_check)
    for chk in (bundle.get("pending_checks") or []):
        ev_key = str(chk.get("event_key") or f"eodchk|{chk.get('id', 'x')}")
        emb, vw, _ = dv.build_followup_embed_and_view(
            {
                "title": chk.get("title"),
                "meta": {
                    "event_key": ev_key,
                    "title": chk.get("title"),
                    "category": chk.get("category", "School"),
                    "minutes": chk.get("minutes") or 60,
                },
            },
            db_path=db_path,
        )
        await target.send(embed=emb, view=vw)

    # 3) Tầng 1 + nút tổng 'Chốt tất cả gợi ý'
    for entry in (bundle.get("tier1_entries") or []):
        task = entry.get("task") or {}
        opts = []
        if entry.get("blocks"):
            opts.append([(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in entry["blocks"]])
        emb, vw = dv.build_proposal_embed_and_view({"task": task, "options": opts}, db_path=db_path)
        await target.send(embed=emb, view=vw)

    batch_plan = bundle.get("batch_plan") or []
    if batch_plan:
        all_sid = store.put_component("eod_all", {"plan": batch_plan}, db_path=db_path)
        all_view = discord.ui.View(timeout=None)
        all_view.add_item(EodAllDynamicButton(short_id=all_sid))
        await target.send(
            embed=discord.Embed(
                title="⚡ Chốt nhanh toàn bộ Tầng 1",
                description=f"Có **{len(batch_plan)}** việc Tầng 1 đã tìm được khung giờ gợi ý tốt nhất.",
                color=discord.Color.green(),
            ),
            view=all_view,
        )

    # 4) Tầng 2
    tier2_items = bundle.get("tier2_items") or []
    if tier2_items:
        t2_emb, t2_vw = build_tier2_embed_and_view(tier2_items, db_path=db_path)
        await target.send(embed=t2_emb, view=t2_vw)

    return target


def format_morning_digest(
    t_now: datetime,
    makeup_events_today: list[dict[str, Any]],
    queued_tier1: list[dict[str, Any]],
    exam_dates: dict[str, str] | None = None,
) -> str:
    """Định dạng bản tin tóm tắt buổi sáng 07:45 (tùy chọn bật qua config.morning_digest.enabled)."""
    today_d = t_now.date()
    exams = exam_dates if exam_dates is not None else eod.EXAM_DATES
    upcoming: list[tuple[int, str, str]] = []
    for subj, raw_d in (exams or {}).items():
        if subj == "Blockchain" and "INT14135" in (exams or {}):
            continue
        iso = eod._valid_iso_date(raw_d)
        if not iso:
            continue
        diff = (date.fromisoformat(iso) - today_d).days
        if diff >= 0:
            upcoming.append((diff, subj, iso))
    upcoming.sort()

    lines = [f"🌅 **Tóm tắt buổi sáng ({t_now:%d/%m/%Y})**"]
    if upcoming:
        d_left, nearest_subj, ex_iso = upcoming[0]
        when_txt = "hôm nay!" if d_left == 0 else f"còn {d_left} ngày ({ex_iso})"
        lines.append(f"🎯 **Môn thi gần nhất:** `{nearest_subj}` — {when_txt}")
    if makeup_events_today:
        lines.append(f"📅 **Khối `[Bù]` đã chốt hôm nay ({len(makeup_events_today)}):**")
        for ev in makeup_events_today:
            lines.append(f"  • `{ev.get('start_hm', '')}–{ev.get('end_hm', '')}` {ev.get('title', '')}")
    else:
        lines.append("📅 Hôm nay chưa có khối `[Bù]` nào đã đặt trên lịch.")

    if queued_tier1:
        lines.append(f"📥 **Việc Tầng 1 còn đang `Queued` ({len(queued_tier1)}):**")
        for qt in queued_tier1[:5]:
            lines.append(f"  • {qt.get('title', '')} ({qt.get('minutes', 60)} phút)")
    return "\n".join(lines)


class EodAllDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"eod:all:(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, short_id: str):
        super().__init__(
            discord.ui.Button(
                label="Chốt tất cả gợi ý",
                emoji="✅",
                style=discord.ButtonStyle.success,
                custom_id=f"eod:all:{short_id}",
            )
        )
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        return cls(short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        await process_eod_all_preview(interaction, self.short_id)


class EodConfirmDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"eod:(?P<action>confirm|cancel):(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, action: str, short_id: str, count: int = 0):
        if action == "confirm":
            lbl = f"Xác nhận tạo {count} sự kiện" if count > 0 else "Xác nhận tạo sự kiện"
            btn = discord.ui.Button(label=lbl[:80], emoji="✅", style=discord.ButtonStyle.success, custom_id=f"eod:confirm:{short_id}")
        else:
            btn = discord.ui.Button(label="Hủy", emoji="❌", style=discord.ButtonStyle.secondary, custom_id=f"eod:cancel:{short_id}")
        super().__init__(btn)
        self.action = action
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        return cls(action=match.group("action"), short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.action == "cancel":
            if not await dv.ensure_owner(interaction):
                return
            store.consume_component(self.short_id)
            await interaction.response.send_message("❌ Đã hủy chốt hàng loạt.", ephemeral=True)
            return
        await process_eod_all_confirm(interaction, self.short_id)
