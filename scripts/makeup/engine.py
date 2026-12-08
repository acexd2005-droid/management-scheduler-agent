"""Bộ máy điều phối đề xuất, đặt lịch [Bù] (có rollback), hủy lịch, khép vòng hậu kiểm & escalation >=3 lần."""
from datetime import datetime
from pathlib import Path
from typing import Any

import common
import complete_task as ct
import eod_reconcile as eod
import gcal_writer as gw
from makeup import scoring, slots
import store

log = common.get_logger("makeup_engine")


def format_makeup_event_title(task: dict[str, Any], config: dict[str, Any] | None = None) -> str:
    """Sinh tiêu đề sự kiện '[Bù][P1 - <môn>] <tên task>' giữ tag [P1] để reminder_daemon hậu kiểm."""
    cfg = config if config is not None else common.CONFIG
    prefix = str(((cfg.get("makeup") or {}).get("event_prefix")) or "[Bù]").strip()
    raw_title = str(task.get("title") or "").strip()
    if raw_title.startswith(prefix):
        raw_title = raw_title[len(prefix):].strip()

    is_p1_or_tier1 = (task.get("tier") == "active_window") or eod._is_urgent_p1(raw_title)
    subj = task.get("subject")
    if is_p1_or_tier1 and not eod._is_urgent_p1(raw_title):
        p1_tag = f"[P1 - {subj}]" if subj else "[P1]"
        return f"{prefix}{p1_tag} {raw_title}"
    return f"{prefix} {raw_title}"


def prepare_proposal_or_escalation(
    task: dict[str, Any],
    t_now: datetime,
    busy: list[tuple],
    db_path: Path | str | None = None,
    excluded_slots: list[tuple[datetime, datetime]] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Chuẩn bị đề xuất khung giờ bù (hoặc cảnh báo escalation khi attempts >= max_attempts). Tuyệt đối không tạo event."""
    cfg = config if config is not None else common.CONFIG
    mk_cfg = cfg.get("makeup") or {}
    max_attempts = int(mk_cfg.get("max_attempts", 3))
    attempts = int(task.get("makeup_attempts") or 0)

    scored = scoring.score_task(task, t_now.date().isoformat())
    if attempts >= max_attempts:
        return {
            "kind": "escalation",
            "task": scored,
            "attempts": attempts,
            "max_attempts": max_attempts,
        }

    other_proposed = store.list_active_proposed_slots(
        now_dt=t_now,
        exclude_page_id=str(scored.get("id") or ""),
        db_path=db_path,
    )
    options = slots.propose(
        scored,
        t_now,
        busy,
        proposed_slots=other_proposed,
        excluded_slots=excluded_slots,
        config=cfg,
    )
    if options and scored.get("id"):
        store.save_proposal(
            page_id=str(scored["id"]),
            task_title=str(scored.get("title") or ""),
            category=str(scored.get("category") or "School"),
            options=options,
            now_dt=t_now,
            db_path=db_path,
        )
    return {
        "kind": "proposal",
        "task": scored,
        "options": options,
        "attempts": attempts,
    }


def book_makeup_option(
    notion: Any,
    gcal_service: Any,
    task: dict[str, Any],
    blocks: list[tuple[datetime, datetime]],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Đặt sự kiện [Bù] lên Google Calendar rồi cập nhật Notion; nếu Notion lỗi -> xóa ngay các sự kiện vừa tạo."""
    cfg = config if config is not None else common.CONFIG
    if not blocks:
        return {"ok": False, "message": "Không có khung giờ hợp lệ để đặt lịch."}

    page_id = str(task.get("id") or "")
    category = str(task.get("category") or "School")
    next_attempt = int(task.get("makeup_attempts") or 0) + 1
    ev_title = format_makeup_event_title(task, config=cfg)

    created_ids: list[str] = []
    try:
        for idx, (s, e) in enumerate(blocks, 1):
            part_suffix = f" ({idx}/{len(blocks)})" if len(blocks) > 1 else ""
            ev = gw.create_event(
                (s, e),
                f"{ev_title}{part_suffix}",
                description=f"Lịch bù tự động (lần {next_attempt}) cho Notion page_id={page_id}",
                private_props={
                    "makeup_page_id": page_id,
                    "category": category,
                    "attempt": str(next_attempt),
                },
                service=gcal_service,
                config=cfg,
            )
            created_ids.append(str(ev["id"]))
    except gw.SlotTakenError as exc:
        for eid in created_ids:
            try:
                gw.delete_event(eid, service=gcal_service, config=cfg)
            except Exception:
                pass
        return {
            "ok": False,
            "slot_taken": True,
            "rolled_back": created_ids,
            "message": f"⚠️ {exc}",
        }
    except Exception as exc:
        for eid in created_ids:
            try:
                gw.delete_event(eid, service=gcal_service, config=cfg)
            except Exception:
                pass
        return {
            "ok": False,
            "gcal_error": str(exc),
            "rolled_back": created_ids,
            "message": f"⚠️ Lỗi tạo sự kiện Google Calendar: {exc}",
        }

    first_start = blocks[0][0]
    last_end = blocks[-1][1]
    gcal_id_str = ",".join(created_ids)
    notion_props = {
        "Makeup status": {"select": {"name": "Scheduled"}},
        "Makeup slot": {"date": {"start": first_start.isoformat(), "end": last_end.isoformat()}},
        "GCal event ID": {"rich_text": [{"type": "text", "text": {"content": gcal_id_str}}]},
        "Makeup attempts": {"number": next_attempt},
        "Due": {"date": {"start": first_start.date().isoformat()}},
    }

    try:
        notion.pages.update(page_id=page_id, properties=notion_props)
        ct._record_notion_change(notion, "update", page_id, None, notion_props)
    except Exception as exc:
        log.error("Ghi Notion lỗi sau khi tạo GCal event (%s) -> tiến hành rollback xóa event: %s", created_ids, exc)
        for eid in created_ids:
            try:
                gw.delete_event(eid, service=gcal_service, config=cfg)
            except Exception as del_exc:
                log.error("Không xóa được GCal event %s khi rollback: %s", eid, del_exc)
        return {
            "ok": False,
            "notion_error": str(exc),
            "rolled_back": list(created_ids),
            "message": f"⚠️ Lỗi cập nhật Notion (đã tự động xóa sự kiện Calendar vừa tạo): {exc}",
        }

    slot_txt = ", ".join(f"{s:%d/%m %H:%M}–{e:%H:%M}" for s, e in blocks)
    return {
        "ok": True,
        "event_ids": created_ids,
        "page_id": page_id,
        "attempt": next_attempt,
        "message": f"✅ Đã đặt lịch bù: **{slot_txt}** (`{ev_title}`)",
    }


def cancel_scheduled_makeup(
    notion: Any,
    gcal_service: Any,
    page_id: str,
    event_ids: list[str],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hủy sự kiện [Bù] đã đặt: xóa trên Google Calendar, đưa Makeup status về Queued (KHÔNG giảm attempts)."""
    cfg = config if config is not None else common.CONFIG
    for eid in (event_ids or []):
        if eid:
            gw.delete_event(eid, service=gcal_service, config=cfg)

    props = {
        "Makeup status": {"select": {"name": "Queued"}},
        "Makeup slot": {"date": None},
        "GCal event ID": {"rich_text": []},
    }
    notion.pages.update(page_id=page_id, properties=props)
    ct._record_notion_change(notion, "update", page_id, None, props)
    return {
        "ok": True,
        "page_id": page_id,
        "deleted_event_ids": list(event_ids or []),
        "message": "↩️ Đã hủy sự kiện `[Bù]` và đưa việc quay lại hàng đợi `Queued`.",
    }


def _find_page_by_gcal_id(notion: Any, category: str, gcal_event_id: str) -> dict[str, Any] | None:
    ds_id = ct.CAT_TASK_DS.get(category)
    if not ds_id or not gcal_event_id:
        return None
    rows = ct.query_all(notion, ds_id, filter={"property": "Status", "status": {"does_not_equal": "Done"}})
    for r in rows:
        rt = ((r.get("properties") or {}).get("GCal event ID") or {}).get("rich_text") or []
        val = ct.plain(rt)
        if gcal_event_id in [x.strip() for x in val.split(",") if x.strip()]:
            return r
    return None


def handle_makeup_followup(
    notion: Any,
    action: str,
    page_id: str | None = None,
    gcal_event_id: str | None = None,
    category: str = "School",
    remaining_minutes: int | None = None,
    note: str | None = None,
    max_attempts: int | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Khép vòng sự kiện [Bù]: cập nhật thẳng task con theo page_id (hoặc GCal event ID), không dò tên mờ."""
    cfg = config if config is not None else common.CONFIG
    eff_max = int(max_attempts if max_attempts is not None else ((cfg.get("makeup") or {}).get("max_attempts", 3)))

    page = None
    if page_id:
        page = notion.pages.retrieve(page_id=page_id)
    elif gcal_event_id:
        page = _find_page_by_gcal_id(notion, category, gcal_event_id)
    if not page or not page.get("id"):
        return {"ok": False, "message": "Không tìm thấy task con tương ứng với sự kiện [Bù]."}

    target_id = str(page["id"])
    pprops = page.get("properties") or {}
    parent_rels = ((pprops.get("Parent") or {}).get("relation")) or []
    parent_id = parent_rels[0]["id"] if (parent_rels and parent_rels[0].get("id")) else None
    attempts = int(((pprops.get("Makeup attempts") or {}).get("number")) or 0)
    today_iso = common.now().date().isoformat()
    ts_short = common.now().strftime("%d/%m %H:%M")

    if action == "completed":
        upd = {
            "Status": {"status": {"name": "Done"}},
            "Makeup status": {"select": {"name": "Done"}},
            "Completed on": {"date": {"start": today_iso}},
        }
        notion.pages.update(page_id=target_id, properties=upd)
        ct._record_notion_change(notion, "update", target_id, page, upd)
        if note and note.strip():
            ct.append_progress_note(notion, target_id, ts_short, note.strip())

        suggest_parent = False
        if parent_id and category in ct.CAT_TASK_DS:
            open_rows = ct.query_all(
                notion,
                ct.CAT_TASK_DS[category],
                filter={"property": "Status", "status": {"does_not_equal": "Done"}},
            )
            open_siblings = [
                r
                for r in open_rows
                if r.get("id") != target_id
                and any(
                    rel.get("id") == parent_id
                    for rel in (((r.get("properties") or {}).get("Parent") or {}).get("relation") or [])
                )
            ]
            suggest_parent = len(open_siblings) == 0

        return {
            "ok": True,
            "page_id": target_id,
            "action": "completed",
            "suggest_parent_done": suggest_parent,
            "parent_page_id": parent_id,
            "message": "✅ Đã đánh dấu hoàn thành phần việc bù.",
        }

    if action == "partial":
        upd = {
            "Status": {"status": {"name": "In Progress"}},
            "Makeup status": {"select": {"name": "Queued"}},
        }
        if remaining_minutes is not None:
            upd["Remaining (min)"] = {"number": int(remaining_minutes)}
        notion.pages.update(page_id=target_id, properties=upd)
        ct._record_notion_change(notion, "update", target_id, page, upd)
        if note and note.strip():
            ct.append_progress_note(notion, target_id, ts_short, note.strip())
        return {
            "ok": True,
            "page_id": target_id,
            "action": "partial",
            "escalate": attempts >= eff_max,
            "message": "🔄 Đã cập nhật thời lượng còn lại cho phần việc bù và đưa lại vào hàng đợi `Queued`.",
        }

    if action == "overdue":
        upd = {
            "Status": {"status": {"name": "In Progress"}},
            "Makeup status": {"select": {"name": "Queued"}},
        }
        notion.pages.update(page_id=target_id, properties=upd)
        ct._record_notion_change(notion, "update", target_id, page, upd)
        return {
            "ok": True,
            "page_id": target_id,
            "action": "overdue",
            "escalate": attempts >= eff_max,
            "message": "⏳ Chưa xong sự kiện `[Bù]` → đã đưa lại vào hàng đợi `Queued`.",
        }

    return {"ok": False, "message": f"Action không hợp lệ: {action}"}
