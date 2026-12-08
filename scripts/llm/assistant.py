"""Luồng điều phối hội thoại tiếng Việt tự nhiên ở #trợ-lý: parse -> dò task -> luôn xác nhận trước khi ghi."""
import asyncio
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
from typing import Any, Callable

import discord
from notion_client import Client

import common
import discord_views as dv
import eod_reconcile as eod
from llm import client as llm_client, prompts, schema
from makeup import engine as mk_engine, slots as mk_slots
import store

log = common.get_logger("llm_assistant")
FALLBACK_MESSAGE = "Mình chưa hiểu, bạn dùng nút hoặc `/xepbu` nhé."
MATCH_MIN = 0.55


def match_task_candidates(
    task_query: str,
    open_tasks: list[dict[str, Any]],
    category: str | None = None,
) -> list[tuple[float, dict[str, Any]]]:
    """Dò task đang mở bằng common.similarity >= 0.55."""
    q = (task_query or "").strip()
    if not q:
        return []
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, t in enumerate(open_tasks or []):
        sc = common.similarity(q, str(t.get("title") or ""))
        if category and t.get("category") == category and sc >= MATCH_MIN:
            sc = min(1.0, sc + 0.02)
        if sc >= MATCH_MIN:
            scored.append((sc, -idx, t))
    scored.sort(reverse=True)
    return [(sc, t) for sc, _, t in scored]


def _pick_preferred_blocks(
    task: dict[str, Any],
    preferred_time: str | None,
    minutes: int | None,
    t_now: datetime,
    busy: list[tuple],
    config: dict[str, Any],
) -> list[tuple[datetime, datetime]] | None:
    req_task = dict(task)
    if minutes is not None:
        req_task["remaining_minutes"] = int(minutes)
    options = mk_slots.propose(req_task, t_now, busy, n=5, config=config)
    if not options:
        return None
    if not preferred_time:
        return options[0]

    pref = preferred_time.strip().lower()
    today_d = t_now.date()
    tom_d = today_d + timedelta(days=1)

    for opt in options:
        s0 = opt[0][0]
        if pref == "today_evening" and s0.date() == today_d and s0.hour >= 18:
            return opt
        if pref == "tomorrow_morning" and s0.date() == tom_d and s0.hour < 12:
            return opt
        if pref == "tomorrow_afternoon" and s0.date() == tom_d and 12 <= s0.hour < 18:
            return opt
    return options[0]


def _answer_readonly_query(
    parsed: schema.ParsedIntent,
    open_tasks: list[dict[str, Any]],
    t_now: datetime,
    exam_dates: dict[str, str],
) -> str:
    today_iso = t_now.date().isoformat()
    if parsed.intent == "query_exam":
        lines = [f"📅 **Lịch thi từ hôm nay ({t_now:%d/%m/%Y}):**"]
        q_fold = common.normalize(parsed.task_query)
        seen = set()
        for subj, raw_d in sorted((exam_dates or {}).items(), key=lambda kv: kv[1]):
            if subj == "Blockchain" and "INT14135" in (exam_dates or {}):
                continue
            iso = eod._valid_iso_date(raw_d)
            if not iso or (subj, iso) in seen:
                continue
            if q_fold and q_fold not in common.normalize(subj):
                continue
            seen.add((subj, iso))
            diff = (date.fromisoformat(iso) - t_now.date()).days
            status_txt = "đã thi" if diff < 0 else ("thi hôm nay!" if diff == 0 else f"còn **{diff} ngày**")
            lines.append(f"• **{subj}**: `{iso}` ({status_txt})")
        return "\n".join(lines) if len(lines) > 1 else "Không tìm thấy mốc ngày thi phù hợp."

    if parsed.intent == "query_queue":
        items = list(open_tasks or [])
        if not items:
            return "🎉 Hàng đợi bù hiện đang trống!"
        lines = [f"📥 **Hiện có {len(items)} việc đang mở / chờ xếp bù:**"]
        for idx, it in enumerate(items[:10], 1):
            rem = it.get("remaining_minutes") or it.get("minutes") or 60
            lines.append(f"{idx}. `[{it.get('category', 'School')}]` {it.get('title', '')} ({rem}p)")
        return "\n".join(lines)

    # query_today
    due_today = [
        it for it in (open_tasks or [])
        if not it.get("due") or str(it.get("due"))[:10] <= today_iso
    ]
    if not due_today:
        return f"🎉 Hôm nay ({t_now:%d/%m}) không còn việc đến hạn nào đang mở."
    lines = [f"📋 **Việc cần xử lý hôm nay ({t_now:%d/%m}) — {len(due_today)} việc:**"]
    for idx, it in enumerate(due_today[:10], 1):
        lines.append(f"{idx}. `[{it.get('category', 'School')}]` {it.get('title', '')}")
    return "\n".join(lines)


def plan_assistant_turn(
    user_text: str,
    open_tasks: list[dict[str, Any]],
    t_now: datetime,
    llm_fn: Callable[[str], str] | None = None,
    busy: list[tuple] | None = None,
    db_path: Path | str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phân tích câu chat tiếng Việt và lập kế hoạch phản hồi. TUYỆT ĐỐI KHÔNG GHI Notion hay Google Calendar."""
    cfg = config if config is not None else common.CONFIG
    llm_cfg = cfg.get("llm") or {}
    max_calls = int(llm_cfg.get("max_calls_per_day") or 200)
    min_conf = float(llm_cfg.get("min_confidence") or 0.6)
    exam_dates = dict(cfg.get("EXAM_DATES") or eod.EXAM_DATES)

    allowed, used_calls = store.increment_llm_usage(
        t_now.date().isoformat(), max_calls=max_calls, db_path=db_path
    )
    if not allowed:
        log.warning("Vượt hạn mức LLM trong ngày (%d/%d).", used_calls, max_calls)
        return {"mode": "fallback", "reason": "quota_exceeded", "message": FALLBACK_MESSAGE}

    prompt = prompts.build_llm_prompt(
        user_text=user_text,
        now_iso=t_now.isoformat(timespec="seconds"),
        exam_dates=exam_dates,
        open_tasks=open_tasks,
    )

    caller = llm_fn if llm_fn is not None else (lambda p: llm_client.call_provider(p, config=cfg))
    try:
        raw_json = caller(prompt)
        parsed = schema.validate_intent_json(raw_json)
    except Exception as exc:
        log.warning("LLM parse/call thất bại -> fallback an toàn: %s", exc)
        return {"mode": "fallback", "reason": str(exc), "message": FALLBACK_MESSAGE}

    if parsed.intent == "unknown" or parsed.confidence < min_conf:
        return {
            "mode": "clarify",
            "intent": parsed.intent,
            "confidence": parsed.confidence,
            "message": "🤔 Mình chưa chắc ý bạn — bạn muốn đánh dấu **Đã xong**, **Xong 1 phần** hay **Xếp lịch bù** (`/xepbu`)?",
        }

    if parsed.intent in ("query_today", "query_queue", "query_exam"):
        ans = _answer_readonly_query(parsed, open_tasks, t_now, exam_dates)
        return {"mode": "query_reply", "intent": parsed.intent, "message": ans}

    cands = match_task_candidates(parsed.task_query, open_tasks, category=parsed.category)
    is_ambiguous = len(cands) >= 2 and cands[0][0] < 0.99 and (cands[0][0] - cands[1][0]) <= 0.08
    if is_ambiguous:
        return {
            "mode": "select_task",
            "intent": parsed.intent,
            "candidates": [c[1] for c in cands[:5]],
            "parsed": parsed.model_dump(),
            "message": "🔎 Có nhiều công việc gần khớp tên, bạn chọn đúng việc cần thao tác nhé:",
        }

    matched = cands[0][1] if cands else None
    eff_title = str((matched or {}).get("title") or parsed.task_query or user_text.strip()[:80])
    eff_cat = str((matched or {}).get("category") or parsed.category or "School")
    eff_page_id = (matched or {}).get("id")
    eff_minutes = int(
        parsed.minutes
        or (matched or {}).get("remaining_minutes")
        or (matched or {}).get("minutes")
        or cfg["eod"]["default_makeup_minutes"]
    )

    chosen_blocks: list[tuple[datetime, datetime]] | None = None
    if parsed.preferred_time or parsed.intent in ("schedule_makeup", "reschedule"):
        chosen_blocks = _pick_preferred_blocks(
            matched or {"title": eff_title, "category": eff_cat, "remaining_minutes": eff_minutes},
            parsed.preferred_time,
            eff_minutes,
            t_now,
            list(busy or []),
            cfg,
        )

    ser_blocks = [[s.isoformat(), e.isoformat()] for s, e in (chosen_blocks or [])]
    proposal_ref = {
        "intent": parsed.intent,
        "page_id": eff_page_id,
        "title": eff_title,
        "category": eff_cat,
        "done_note": parsed.done_note,
        "remaining": parsed.remaining,
        "minutes": eff_minutes,
        "deadline": parsed.deadline,
        "blocks": ser_blocks,
        "gcal_event_ids": list((matched or {}).get("gcal_event_ids") or []),
    }
    short_id = store.put_component("llm_proposal", proposal_ref, db_path=db_path)

    lines = ["Mình hiểu là:"]
    if parsed.intent == "complete":
        note_s = f" (ghi chú: {parsed.done_note})" if parsed.done_note else ""
        lines.append(f"• `[{eff_cat}]` **{eff_title}** → **Đã xong**{note_s}")
    elif parsed.intent == "partial":
        note_s = f" (đã làm: {parsed.done_note})" if parsed.done_note else ""
        lines.append(f"• `[{eff_cat}]` **{eff_title}** → **Xong 1 phần**{note_s}")
        if parsed.remaining:
            lines.append(f"• Task con: `[Tiếp tục] {parsed.remaining}` • {eff_minutes} phút")
    elif parsed.intent == "overdue":
        lines.append(f"• `[{eff_cat}]` **{eff_title}** → **Chưa xong – Xếp bù** ({eff_minutes} phút)")
    elif parsed.intent in ("schedule_makeup", "reschedule"):
        act_lbl = "Đặt lịch bù" if parsed.intent == "schedule_makeup" else "Dời lịch bù"
        lines.append(f"• `[{eff_cat}]` **{eff_title}** → **{act_lbl}** ({eff_minutes} phút)")
    elif parsed.intent == "cancel_makeup":
        lines.append(f"• `[{eff_cat}]` **{eff_title}** → **Hủy sự kiện `[Bù]` đã đặt**")

    if chosen_blocks:
        slot_s = ", ".join(f"{s:%d/%m %H:%M}–{e:%H:%M}" for s, e in chosen_blocks)
        lines.append(f"• Xếp bù: **{slot_s}**")

    return {
        "mode": "confirm_proposal",
        "intent": parsed.intent,
        "short_id": short_id,
        "proposal": proposal_ref,
        "message": "\n".join(lines),
    }


def build_llm_confirm_view(short_id: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(LlmDecisionDynamicButton(decision="ok", short_id=short_id))
    view.add_item(LlmDecisionDynamicButton(decision="edit", short_id=short_id))
    view.add_item(LlmDecisionDynamicButton(decision="no", short_id=short_id))
    return view


async def process_llm_decision(
    interaction: discord.Interaction,
    decision: str,
    short_id: str,
    owner_id: int | None = None,
    db_path: Path | str | None = None,
    notion: Any = None,
    gcal_service: Any = None,
    config: dict[str, Any] | None = None,
) -> str:
    """Xử lý 3 nút xác nhận đề xuất từ LLM: llm:ok:<sid>, llm:edit:<sid>, llm:no:<sid>."""
    if not await dv.ensure_owner(interaction, owner_id=owner_id):
        return "denied"

    comp = store.get_component(short_id, db_path=db_path)
    if comp is None:
        await dv._reply_ephemeral(interaction, "Không tìm thấy đề xuất này.")
        return "missing"

    ref = dict(comp["ref"] or {})

    if decision == "edit":
        ask_sid = store.put_component(
            "ask",
            {
                "event_key": f"llm|{short_id}",
                "title": ref.get("title") or "",
                "category": ref.get("category") or "School",
                "minutes": int(ref.get("minutes") or 60),
            },
            db_path=db_path,
        )
        modal = dv.PartialSubtaskModal(
            short_id=ask_sid,
            orig_message=interaction.message,
            owner_id=owner_id,
            db_path=db_path,
            default_minutes=int(ref.get("minutes") or 60),
            done_default=ref.get("done_note") or "",
            remaining_default=ref.get("remaining") or str(ref.get("title") or "")[:180],
            minutes_default=str(int(ref.get("minutes") or 60)),
            deadline_default=ref.get("deadline") or "",
        )
        await interaction.response.send_modal(modal)
        return "modal_edit"

    await interaction.response.defer()
    if not store.consume_component(short_id, db_path=db_path):
        await interaction.followup.send("Đề xuất này đã được xử lý trước đó.", ephemeral=True)
        return "already_consumed"

    if decision == "no":
        if interaction.message and hasattr(interaction.message, "edit"):
            await interaction.message.edit(content="❌ Đã hủy thao tác theo yêu cầu.", embed=None, view=None)
        return "cancelled"

    intent = str(ref.get("intent") or "")
    title = str(ref.get("title") or "")
    category = str(ref.get("category") or "School")
    minutes = int(ref.get("minutes") or 60)
    result_msg = "✅ Đã thực thi thao tác."

    if intent == "complete":
        ok = await asyncio.to_thread(
            common.run_complete_task,
            title,
            category,
            "completed",
            note=ref.get("done_note"),
        )
        result_msg = f"✅ Đã ghi nhận **Hoàn thành** cho `[{category}] {title}`." if ok else f"⚠️ Lỗi ghi Notion cho `{title}`."
    elif intent == "partial":
        ok = await asyncio.to_thread(
            common.run_complete_task,
            title,
            category,
            "partial",
            note=ref.get("done_note"),
            next_task=ref.get("remaining"),
            remaining_minutes=minutes,
            deadline=ref.get("deadline"),
        )
        result_msg = f"🔄 Đã ghi **Xong 1 phần** cho `[{category}] {title}`." if ok else f"⚠️ Lỗi ghi Notion cho `{title}`."
    elif intent == "overdue":
        ok = await asyncio.to_thread(
            common.run_complete_task,
            title,
            category,
            "overdue",
            minutes=minutes,
        )
        result_msg = f"⏳ Đã đưa `[{category}] {title}` ({minutes}p) vào hàng đợi bù." if ok else f"⚠️ Lỗi ghi Notion cho `{title}`."
    elif intent in ("schedule_makeup", "reschedule"):
        eff_notion = notion if notion is not None else Client(auth=os.environ["NOTION_TOKEN"])
        if intent == "reschedule" and ref.get("gcal_event_ids") and ref.get("page_id"):
            await asyncio.to_thread(
                mk_engine.cancel_scheduled_makeup,
                eff_notion,
                gcal_service,
                str(ref["page_id"]),
                list(ref["gcal_event_ids"]),
                config,
            )
        blocks = [(datetime.fromisoformat(s), datetime.fromisoformat(e)) for s, e in (ref.get("blocks") or [])]
        bk = await asyncio.to_thread(
            mk_engine.book_makeup_option,
            eff_notion,
            gcal_service,
            {"id": ref.get("page_id") or "pending", "title": title, "category": category},
            blocks,
            config,
        )
        result_msg = bk["message"]
    elif intent == "cancel_makeup":
        eff_notion = notion if notion is not None else Client(auth=os.environ["NOTION_TOKEN"])
        cn = await asyncio.to_thread(
            mk_engine.cancel_scheduled_makeup,
            eff_notion,
            gcal_service,
            str(ref.get("page_id") or ""),
            list(ref.get("gcal_event_ids") or []),
            config,
        )
        result_msg = cn["message"]

    if interaction.message and hasattr(interaction.message, "edit"):
        await interaction.message.edit(content=result_msg, embed=None, view=None)
    return "executed"


_LLM_BTN_SPEC = {
    "ok": ("Đúng, làm đi", "✅", discord.ButtonStyle.success),
    "edit": ("Sửa", "✏️", discord.ButtonStyle.primary),
    "no": ("Hủy", "❌", discord.ButtonStyle.secondary),
}


class LlmDecisionDynamicButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"llm:(?P<decision>ok|edit|no):(?P<short_id>[a-z2-7]{10})",
):
    def __init__(self, decision: str, short_id: str):
        label, emoji, style = _LLM_BTN_SPEC[decision]
        super().__init__(
            discord.ui.Button(
                label=label,
                emoji=emoji,
                style=style,
                custom_id=f"llm:{decision}:{short_id}",
            )
        )
        self.decision = decision
        self.short_id = short_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Item[Any], match: re.Match[str], /):
        return cls(decision=match.group("decision"), short_id=match.group("short_id"))

    async def callback(self, interaction: discord.Interaction) -> None:
        await process_llm_decision(interaction, self.decision, self.short_id)
