#!/usr/bin/env python3
"""Daemon lắng nghe phản hồi 3 nút bấm & tin nhắn ghi chú tiến độ qua ntfy.sh/<NTFY_TOPIC>-reply/json."""
from datetime import datetime, timedelta
import fcntl
import json
import os
import signal
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from common import (CONFIG, LOGS, NTFY_SERVER, TZ, get_logger, is_event_resolved,  # noqa: E402
                    load_state, now, ntfy_publish, ntfy_topic,
                    parse_progress_input, run_complete_task, save_state, state_lock)

log = get_logger("ntfy_listener")
RUNNING = True
PENDING_NOTE_TTL_MINUTES = 15


def _stop(signum, _frame):
    global RUNNING
    log.info("Nhận tín hiệu %s, đang dừng listener...", signum)
    RUNNING = False


signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)


def _mark_seen_and_save_cursor(st: dict, msg_id: str | None):
    if not msg_id:
        return
    st["ntfy_last_id"] = msg_id
    seen = st.setdefault("ntfy_seen_ids", [])
    if msg_id not in seen:
        seen.append(msg_id)
        if len(seen) > 100:
            del seen[:-100]


def _save_cursor(msg_id: str | None):
    if not msg_id:
        return
    with state_lock():
        st = load_state()
        _mark_seen_and_save_cursor(st, msg_id)
        save_state(st)


def _is_seen(msg_id: str | None) -> bool:
    if not msg_id:
        return False
    with state_lock():
        st = load_state()
        return msg_id in st.get("ntfy_seen_ids", [])


def _parse_button_payload(raw_msg: str) -> dict | None:
    if not raw_msg.startswith("{"):
        return None
    try:
        obj = json.loads(raw_msg)
        if isinstance(obj, dict) and "action" in obj:
            return obj
    except json.JSONDecodeError:
        pass
    return None


def _handle_text_note(msg_id: str | None, raw_msg: str):
    t_now = now()
    with state_lock():
        st = load_state()
        pn = st.get("pending_note")
        if not isinstance(pn, dict) or not pn.get("expires_at"):
            log.info("Bỏ qua tin nhắn text (không có pending_note đang chờ, id=%s): %r", msg_id, raw_msg[:120])
            _mark_seen_and_save_cursor(st, msg_id)
            save_state(st)
            return
        exp_raw = datetime.fromisoformat(pn["expires_at"])
        exp = exp_raw.astimezone(TZ) if exp_raw.tzinfo else exp_raw.replace(tzinfo=TZ)
        if t_now > exp:
            log.info("pending_note của '%s' đã quá hạn 15 phút, xóa và bỏ qua text.", pn.get("title"))
            st.pop("pending_note", None)
            _mark_seen_and_save_cursor(st, msg_id)
            save_state(st)
            return

    note, next_task = parse_progress_input(raw_msg)
    if not note and not next_task:
        _save_cursor(msg_id)
        return

    title = pn["title"]
    category = pn["category"]
    ev_key = pn.get("event_key")
    is_dry = bool(pn.get("dry_run"))
    log.info("Nhận ghi chú tiến độ cho '%s': note=%r next_task=%r dry_run=%s", title, note, next_task, is_dry)

    ok = run_complete_task(
        title,
        category,
        "partial",
        key=ev_key,
        note=note or None,
        next_task=next_task or None,
        dry_run=is_dry,
    )
    with state_lock():
        st = load_state()
        st.pop("pending_note", None)
        _mark_seen_and_save_cursor(st, msg_id)
        save_state(st)

    if ok:
        lines = [f"[{category}] {title}"]
        if note:
            lines.append(f"📝 Tiến độ: {note}")
        if next_task:
            lines.append(f"➡️ Task phụ (Due ngày mai): [Tiếp tục] {next_task}")
        ntfy_publish("✅ Đã lưu note & tạo task phụ", "\n".join(lines), priority=3, tags=["memo"])
    else:
        ntfy_publish("⚠️ Lỗi lưu ghi chú Notion", f"Chưa ghi được note cho: {title}", priority=4, tags=["warning"])


def handle_reply(outer: dict):
    msg_id = outer.get("id")
    if _is_seen(msg_id):
        return
    raw_msg = (outer.get("message") or "").strip()
    if not raw_msg:
        _save_cursor(msg_id)
        return

    payload = _parse_button_payload(raw_msg)
    if payload is None:
        _handle_text_note(msg_id, raw_msg)
        return

    action = payload.get("action")
    key = payload.get("key")
    if action not in ("completed", "overdue", "partial") or not key:
        log.warning("Payload không hợp lệ (id=%s): %r", msg_id, payload)
        _save_cursor(msg_id)
        return

    with state_lock():
        st = load_state()
        if is_event_resolved(st, key):
            cur_status = st.get("events", {}).get(key, {}).get("status")
            log.info("Bỏ qua key=%s vì đã resolved trước đó (%s).", key, cur_status)
            _mark_seen_and_save_cursor(st, msg_id)
            save_state(st)
            return
        meta = st.get("asks", {}).get(key) or st.get("events", {}).get(key)

    if not meta:
        log.warning("Không tìm thấy metadata cho key=%s (bỏ qua)", key)
        _save_cursor(msg_id)
        return

    title = meta["title"]
    category = meta["category"]
    minutes = int(meta.get("minutes") or CONFIG["eod"]["default_makeup_minutes"])
    is_dry = bool(meta.get("dry_run"))
    log.info("Nhận phản hồi ntfy: action=%s category=%s title=%r dry_run=%s", action, category, title, is_dry)

    ok = run_complete_task(
        title,
        category,
        action,
        minutes=minutes if action == "overdue" else None,
        key=key,
        dry_run=is_dry,
    )
    t_now = now()
    ts_iso = t_now.isoformat(timespec="seconds")

    with state_lock():
        st = load_state()
        if ok:
            st["events"].setdefault(key, {}).update({
                "title": title,
                "category": category,
                "status": action,
                "resolved": True,
                "auto_fallback": False,
                "updated": ts_iso,
            })
            if key in st.get("asks", {}):
                st["asks"][key].update({
                    "status": action,
                    "resolved": True,
                    "auto_fallback": False,
                    "updated": ts_iso,
                })
            if action == "partial":
                st["pending_note"] = {
                    "event_key": key,
                    "title": title,
                    "category": category,
                    "expires_at": (t_now + timedelta(minutes=PENDING_NOTE_TTL_MINUTES)).isoformat(timespec="seconds"),
                    "dry_run": is_dry,
                }
            elif st.get("pending_note", {}).get("event_key") == key:
                st.pop("pending_note", None)
        _mark_seen_and_save_cursor(st, msg_id)
        save_state(st)

    if ok and action == "completed":
        ntfy_publish("✅ Đã ghi nhận Hoàn thành", f"[{category}] {title}", priority=3, tags=["white_check_mark"])
    elif ok and action == "partial":
        ntfy_publish(
            f"🔄 Đã chuyển In Progress • [{category}]",
            "Đã chuyển In Progress. Nhắn vào topic reply theo cú pháp: Tiến độ | Việc còn lại (trong 15p) để lưu note & tạo task phụ.",
            priority=3,
            tags=["pencil"],
        )
    elif ok and action == "overdue":
        ntfy_publish("⏳ Đã đưa vào danh sách xếp bù", f"[{category}] {title} (thiếu {minutes} phút)",
                     priority=3, tags=["hourglass"])
    else:
        ntfy_publish("⚠️ Lỗi cập nhật Notion", f"Chưa ghi được '{action}' cho: {title}", priority=4, tags=["warning"])


def stream_loop():
    topic = ntfy_topic()
    if not topic:
        log.error("Chưa cấu hình NTFY_TOPIC trong .env, ngủ 60s...")
        time.sleep(60)
        return

    backoff = 2
    while RUNNING:
        last_id = load_state().get("ntfy_last_id")
        since = last_id if last_id else "15m"
        url = f"{NTFY_SERVER}/{topic}-reply/json?since={since}"
        log.info("Đang kết nối luồng phản hồi: %s-reply (since=%s)", topic, since)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "work-study-ntfy-listener/1.0"})
            with urllib.request.urlopen(req, timeout=110) as resp:
                backoff = 2
                while RUNNING:
                    raw_line = resp.readline()
                    if not raw_line:
                        log.info("Luồng ntfy đóng từ phía server, chuẩn bị kết nối lại...")
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    etype = evt.get("event")
                    if etype in ("open", "keepalive"):
                        backoff = 2
                        continue
                    if etype == "message":
                        handle_reply(evt)
        except Exception as e:  # noqa
            if not RUNNING:
                break
            log.warning("Mất kết nối luồng ntfy (%s) — thử lại sau %ds...", e, backoff)
            sleep_end = time.time() + backoff
            while RUNNING and time.time() < sleep_end:
                time.sleep(0.5)
            backoff = min(backoff * 2, 60)


def main():
    lock_file = open(LOGS / ".ntfy_listener.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("Một tiến trình ntfy_listener khác đang chạy, thoát.")
        return
    stream_loop()


if __name__ == "__main__":
    main()
