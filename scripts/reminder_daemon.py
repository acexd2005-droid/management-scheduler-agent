#!/usr/bin/env python3
"""Daemon nhắc lịch (chạy mỗi 15 phút bởi launchd).

- Trước sự kiện 30' / 15': banner thông báo macOS.
- Sau khi sự kiện [P1] kết thúc 5': hỏi 'Đã xong / Chưa xong - Xếp bù'; timeout -> pending_check (rà lại 22:45).
"""
import argparse
import fcntl
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
from calendar_source import get_events  # noqa: E402
import channels  # noqa: E402
from channels.base import MsgKind, OutMessage  # noqa: E402
from common import (CONFIG, LOGS, TZ, ask_completion_note, ask_partial_input, ask_task_status,  # noqa: E402
                    get_logger, is_active_hours, is_event_resolved, load_state, notify, now,
                    parse_progress_input, run_complete_task, save_state, send_ask_ntfy, state_lock)

log = get_logger("reminder")
R = CONFIG["reminder"]


def hhmm(dt):
    return dt.strftime("%H:%M")


def handle_notifications(events, t, st, dry):
    sent = 0
    for ev in events:
        title = (ev.title or "").strip()
        if not title:
            continue
        mins = (ev.start - t).total_seconds() / 60
        if not (0 < mins <= max(R["notify_minutes_before"])):
            continue
        k15, k30 = f"{ev.key}|15", f"{ev.key}|30"
        label = None
        if mins <= 15 and k15 not in st["notified"]:
            label, mark = "15", [k15, k30]
        elif 15 < mins <= 30 and k30 not in st["notified"]:
            label, mark = "30", [k30]
        if not label:
            continue
        msg = f"{hhmm(ev.start)}–{hhmm(ev.end)} • {title}"
        log.info("Nhắc %s' [%s] %s", label, ev.cal, msg)
        if not dry and msg.strip():
            rem_title = f"⏰ Còn ~{int(mins)} phút • {ev.cal}"
            notify(rem_title, msg, push=False)
            channels.dispatch(
                OutMessage(
                    kind=MsgKind.REMINDER,
                    channel_key="reminders",
                    title=rem_title,
                    body=msg,
                    priority=3,
                    dedupe_key=f"rem|{ev.key}|{label}",
                    meta={
                        "event_key": ev.key,
                        "cal": ev.cal,
                        "category": ev.category,
                        "title": title,
                        "start_hm": hhmm(ev.start),
                        "end_hm": hhmm(ev.end),
                        "mins_before": int(mins),
                    },
                )
            )
            sent += 1
        for m in mark:
            st["notified"][m] = t.isoformat()
    return sent


def _sync_state_flag(key: str, title: str, category: str, status: str, resolved: bool, auto_fallback: bool):
    with state_lock():
        st = load_state()
        if not resolved and is_event_resolved(st, key):
            return
        ts = now().isoformat(timespec="seconds")
        st["events"].setdefault(key, {}).update({
            "title": title,
            "category": category,
            "status": status,
            "resolved": resolved,
            "auto_fallback": auto_fallback,
            "updated": ts,
        })
        if key in st.get("asks", {}):
            st["asks"][key].update({
                "status": status,
                "resolved": resolved,
                "auto_fallback": auto_fallback,
                "updated": ts,
            })
        save_state(st)


def handle_followups(events, t, st, dry):
    tag = re.compile(R["followup_tag_regex"])
    asked = 0
    for ev in events:
        title = (ev.title or "").strip()
        if not title or not tag.search(title):
            continue
        since_end = (t - ev.end).total_seconds() / 60
        if not (R["followup_minutes_after_end"] <= since_end <= R["followup_max_minutes_after_end"]):
            continue
        if is_event_resolved(st, ev.key) or ev.key in st["asked"]:
            continue
        log.info("Hỏi trạng thái: %s", title)
        if dry:
            print(f"[DRY-RUN] sẽ hỏi (macOS + ntfy 3 nút): {title} (kết thúc {since_end:.0f} phút trước)")
            continue
        with state_lock():
            cur = load_state()
            cur["asked"][ev.key] = t.isoformat()
            ev_rec = cur["events"].setdefault(ev.key, {})
            ev_rec.setdefault("title", title)
            ev_rec.setdefault("category", ev.category)
            ev_rec.setdefault("resolved", False)
            ev_rec.setdefault("auto_fallback", False)
            save_state(cur)
        # Đẩy thông báo 3 nút ra kênh chính (Discord outbox / ntfy) ngay trước khi chờ hộp thoại macOS (60s)
        channels.dispatch(
            OutMessage(
                kind=MsgKind.ASK,
                channel_key="followup",
                title=title,
                body=f"{title}   ({hhmm(ev.start)}–{hhmm(ev.end)}, {ev.minutes} phút)\nBạn đã hoàn thành chưa?",
                priority=4,
                dedupe_key=f"ask|{ev.key}",
                meta={
                    "event_key": ev.key,
                    "title": title,
                    "category": ev.category,
                    "minutes": ev.minutes,
                    "start_hm": hhmm(ev.start),
                    "end_hm": hhmm(ev.end),
                },
            )
        )
        asked += 1
        if not CONFIG.get("channels", {}).get("mac_dialog", True):
            st.update(load_state())
            continue
        choice = ask_task_status(title)

        with state_lock():
            cur_after = load_state()
            phone_resolved = is_event_resolved(cur_after, ev.key)
            phone_status = cur_after.get("events", {}).get(ev.key, {}).get("status")

        if phone_resolved:
            log.info("Đã resolved qua ntfy (%s) cho '%s', bỏ qua kết quả hộp thoại (%s).",
                     phone_status, title, choice)
        elif choice == "completed":
            note = ask_completion_note(title).strip()
            run_complete_task(title, ev.category, "completed", key=ev.key, note=note or None)
            _sync_state_flag(ev.key, title, ev.category, "completed", resolved=True, auto_fallback=False)
        elif choice == "partial":
            raw_in = ask_partial_input(title)
            note, next_task = parse_progress_input(raw_in)
            run_complete_task(title, ev.category, "partial", key=ev.key,
                              note=note or None, next_task=next_task or None)
            _sync_state_flag(ev.key, title, ev.category, "partial", resolved=True, auto_fallback=False)
        elif choice == "overdue":
            run_complete_task(title, ev.category, "overdue", minutes=ev.minutes, key=ev.key)
            _sync_state_flag(ev.key, title, ev.category, "overdue", resolved=True, auto_fallback=False)
        else:
            # Timeout (gave up:true) hoặc đóng/Esc (returncode != 0)
            with state_lock():
                st_chk = load_state()
                already_res = is_event_resolved(st_chk, ev.key)
            if already_res:
                log.info("Đã resolved qua điện thoại trước fallback cho '%s', bỏ qua.", title)
            else:
                run_complete_task(
                    title,
                    ev.category,
                    "partial",
                    minutes=ev.minutes,
                    key=ev.key,
                    note="Chưa phản hồi popup hậu kiểm (timeout/đóng)",
                    auto_fallback=True,
                )
                _sync_state_flag(ev.key, title, ev.category, "partial", resolved=False, auto_fallback=True)
                notify(
                    "Work & Study Manager",
                    f"Chưa trả lời '{title}' trên Mac → đã chuyển In Progress (vẫn có thể bấm trên điện thoại hoặc rà lại lúc {CONFIG['eod']['time']})",
                    "Basso",
                    push=False,
                )
        st.update(load_state())  # đồng bộ lại bản state mới nhất
    return asked


def prune(st, t):
    cut = (t - timedelta(days=10)).isoformat()
    for bucket in ("notified", "asked"):
        st[bucket] = {k: v for k, v in st[bucket].items() if v >= cut}
    st["asks"] = {k: v for k, v in st.get("asks", {}).items() if v.get("ts", "") >= cut}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", help="giả lập thời điểm hiện tại (ISO, +07:00)")
    ap.add_argument("--source", choices=["ics", "gcalendar"])
    a = ap.parse_args(argv)

    if a.now:
        s = a.now.strip()
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        raw_t = datetime.fromisoformat(s)
        aware = raw_t.tzinfo is not None and raw_t.tzinfo.utcoffset(raw_t) is not None
        t = raw_t.astimezone(TZ) if aware else raw_t.replace(tzinfo=TZ)
    else:
        t = now().astimezone(TZ)

    if not is_active_hours(t):
        log.info("Ngoài khung giờ hoạt động 07:30–23:30 (%s), thoát sớm.", t.strftime("%H:%M"))
        return 0

    lock = open(LOGS / ".reminder.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("Một tiến trình reminder khác đang chạy, bỏ qua.")
        return 0

    events, errors = get_events(t - timedelta(hours=R["followup_max_minutes_after_end"] / 60 + 6),
                                t + timedelta(hours=1), a.source)
    if errors and not events and not a.dry_run:
        with state_lock():  # chỉ báo banner nội bộ trên Mac 1 lần/ngày, KHÔNG đẩy sang ntfy
            cur = load_state()
            k = f"calerr|{t.date().isoformat()}"
            if k not in cur["notified"]:
                cur["notified"][k] = t.isoformat()
                save_state(cur)
                notify("Work & Study Manager", "Không đọc được lịch: " + "; ".join(errors)[:150], "Basso", push=False)
    log.info("Đọc %d sự kiện (%d lỗi nguồn)", len(events), len(errors))

    with state_lock():
        st = load_state()
    handle_notifications(events, t, st, a.dry_run)
    if not a.dry_run:
        with state_lock():
            cur = load_state()
            cur["notified"].update(st["notified"])
            prune(cur, t)
            save_state(cur)
            st = cur
    handle_followups(events, t, st, a.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
