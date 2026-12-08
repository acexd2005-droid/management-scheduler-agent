"""Lớp nghiệp vụ dùng chung xử lý phản hồi hậu kiểm (không phụ thuộc kênh Discord / ntfy / Mac)."""
from datetime import timedelta
from typing import Any

import common

log = common.get_logger("actions")
PENDING_NOTE_TTL_MINUTES = 15


def _fmt_ddmm(iso_date: str | None) -> str:
    if not iso_date or len(iso_date) < 10:
        return ""
    parts = iso_date[:10].split("-")
    return f"{parts[2]}/{parts[1]}" if len(parts) == 3 else iso_date


def handle_status(
    event_key: str,
    action: str,
    note: str | None = None,
    next_task: str | None = None,
    minutes: int | None = None,
    source: str = "discord",
    set_pending_note: bool = False,
    remaining_minutes: int | None = None,
    deadline: str | None = None,
) -> dict[str, Any]:
    """Xử lý trạng thái hậu kiểm (completed | partial | overdue) một cách idempotent qua state.json."""
    if action not in ("completed", "partial", "overdue") or not event_key:
        return {
            "ok": False,
            "invalid": True,
            "already_resolved": False,
            "message": f"Thao tác không hợp lệ ({action!r})",
        }

    with common.state_lock():
        st = common.load_state()
        if common.is_event_resolved(st, event_key):
            cur_status = (
                st.get("events", {}).get(event_key, {}).get("status")
                or st.get("asks", {}).get(event_key, {}).get("status")
                or "đã chốt"
            )
            log.info("Bỏ qua key=%s từ %s vì đã resolved trước đó (%s).", event_key, source, cur_status)
            return {
                "ok": False,
                "already_resolved": True,
                "resolved_status": cur_status,
                "message": f"Việc này đã được xử lý ({cur_status})",
            }
        meta = st.get("asks", {}).get(event_key) or st.get("events", {}).get(event_key)

    if not meta:
        log.warning("Không tìm thấy metadata cho key=%s (nguồn=%s)", event_key, source)
        return {
            "ok": False,
            "already_resolved": False,
            "missing_meta": True,
            "message": "Không tìm thấy thông tin công việc trong state.",
        }

    title = str(meta["title"])
    category = str(meta["category"])
    default_min = int(common.CONFIG["eod"]["default_makeup_minutes"])
    eff_minutes = int(minutes if minutes is not None else (meta.get("minutes") or default_min))
    is_dry = bool(meta.get("dry_run"))
    clean_note = note.strip() if (note and note.strip()) else None
    clean_next = next_task.strip() if (next_task and next_task.strip()) else None

    log.info(
        "Xử lý hậu kiểm [%s]: action=%s category=%s title=%r dry_run=%s",
        source,
        action,
        category,
        title,
        is_dry,
    )

    extra_kw: dict[str, Any] = {}
    if remaining_minutes is not None:
        extra_kw["remaining_minutes"] = int(remaining_minutes)
    if deadline is not None:
        extra_kw["deadline"] = str(deadline)

    ok = common.run_complete_task(
        title,
        category,
        action,
        minutes=eff_minutes if action == "overdue" else None,
        key=event_key,
        note=clean_note,
        next_task=clean_next,
        dry_run=is_dry,
        **extra_kw,
    )

    t_now = common.now()
    ts_iso = t_now.isoformat(timespec="seconds")
    ts_hm = t_now.strftime("%H:%M")

    with common.state_lock():
        st_after = common.load_state()
        if ok:
            st_after.setdefault("events", {}).setdefault(event_key, {}).update({
                "title": title,
                "category": category,
                "status": action,
                "resolved": True,
                "auto_fallback": False,
                "updated": ts_iso,
            })
            if event_key in st_after.get("asks", {}):
                st_after["asks"][event_key].update({
                    "status": action,
                    "resolved": True,
                    "auto_fallback": False,
                    "updated": ts_iso,
                })
            if action == "partial" and set_pending_note:
                st_after["pending_note"] = {
                    "event_key": event_key,
                    "title": title,
                    "category": category,
                    "expires_at": (t_now + timedelta(minutes=PENDING_NOTE_TTL_MINUTES)).isoformat(timespec="seconds"),
                    "dry_run": is_dry,
                }
            elif st_after.get("pending_note", {}).get("event_key") == event_key:
                st_after.pop("pending_note", None)
            common.save_state(st_after)

    if ok and action == "completed":
        note_tail = f" • 📝 {clean_note}" if clean_note else ""
        msg = f"✅ Đã ghi Done lúc {ts_hm}{note_tail}"
    elif ok and action == "partial":
        if remaining_minutes is not None or deadline is not None:
            rem_min = int(remaining_minutes if remaining_minutes is not None else default_min)
            dl_txt = f" • hạn {_fmt_ddmm(deadline)}" if deadline else ""
            parts = [f'🔄 Đã ghi "Xong 1 phần" • [{category}] {title}']
            if clean_note:
                parts.append(f"📝 Đã làm: {clean_note}")
            if clean_next:
                parts.append(f"➡️ Task con: [Tiếp tục] {clean_next} • {rem_min} phút{dl_txt}")
            parts.append("📥 Đã vào hàng đợi bù (đề xuất giờ sẽ có ở bản cập nhật sau)")
        else:
            parts = [f"🔄 Đã ghi Xong 1 phần lúc {ts_hm}"]
            if clean_note:
                parts.append(f"📝 Đã làm: {clean_note}")
            if clean_next:
                parts.append(f"➡️ Còn lại: [Tiếp tục] {clean_next}")
        msg = "\n".join(parts)
    elif ok and action == "overdue":
        msg = f"⏳ Đã đưa vào danh sách xếp bù ({eff_minutes} phút) lúc {ts_hm}"
    else:
        msg = f"⚠️ Lỗi Notion: Chưa ghi được '{action}' cho {title}"

    return {
        "ok": bool(ok),
        "already_resolved": False,
        "action": action,
        "title": title,
        "category": category,
        "minutes": eff_minutes,
        "is_dry": is_dry,
        "ts_hm": ts_hm,
        "message": msg,
    }
