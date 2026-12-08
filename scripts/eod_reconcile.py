#!/usr/bin/env python3
"""Đối soát cuối ngày (22:45): rà pending_check, đọc trực tiếp Tasks DB quá hạn trên Notion, gợi ý giờ bù 48h."""
import argparse
from dataclasses import dataclass, field
import os
import re
import sys
from typing import Any
import unicodedata
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
from notion_client import Client  # noqa: E402

from calendar_source import get_events  # noqa: E402
import channels  # noqa: E402
from channels.base import MsgKind, OutMessage  # noqa: E402
from common import (CONFIG, LOGS, ROOT, TZ, ask_completion_note, ask_partial_input, ask_task_status,  # noqa: E402
                    get_logger, is_event_resolved, load_state, notify, now, ntfy_publish,
                    parse_progress_input, run_complete_task, save_state, similarity, state_lock)

log = get_logger("eod")
E = CONFIG["eod"]
DS = CONFIG["notion_data_sources"]
TASK_DS_BY_CAT = (("School", DS["School_Tasks"]), ("Workspace", DS["Workspace_Tasks"]))
PROJ_DS_BY_CAT = {"School": DS.get("School_Projects"), "Workspace": DS.get("Workspace_Projects")}

DEFAULT_EXAM_DATES = {
    "SKD1108": "2026-12-08",
    "INT14135": "2026-12-10",
    "Blockchain": "2026-12-10",
    "ATBMHTTT": "2026-12-21",
    "QLDL Tài chính": "2026-12-25",
    "QTRR": "2026-12-28",
}
EXAM_DATES: dict[str, str] = dict(CONFIG.get("EXAM_DATES") or CONFIG.get("exam_dates") or DEFAULT_EXAM_DATES)
SLIDING_WINDOW_DAYS: int = int(E.get("sliding_window_days", 5))
IGNORE_KEYWORDS: tuple[str, ...] = tuple(E.get("ignore_keywords") or ("Nghỉ phép", "Nghỉ lễ", "Tạm nghỉ"))
BACKLOG_LABEL = "Dự phòng — Chỉ lấy làm nếu xong sớm toàn bộ Tầng 1"

SUBJECT_ALIAS_RULES = (
    (("skd1108", "ppl nckh", "phuong phap luan nckh"), "SKD1108", ("SKD1108",)),
    (("int14135", "blockchain", "tien so"), "INT14135", ("INT14135", "Blockchain")),
    (("atbmhttt", "an toan va bao mat httt", "an toan bao mat httt"), "ATBMHTTT", ("ATBMHTTT",)),
    (("qldl tai chinh", "quan ly du lieu tai chinh", "qldl"), "QLDL Tài chính", ("QLDL Tài chính",)),
    (("qtrr", "quan tri rui ro"), "QTRR", ("QTRR",)),
)


def _fold_text(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _valid_iso_date(val: str | None) -> str | None:
    if not val or not isinstance(val, str):
        return None
    raw = val.strip()[:10]
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def detect_exam_subject(
    item: dict | str,
    exam_dates: dict[str, str] | None = None,
    today_iso: str | None = None,
) -> tuple[str | None, str | None]:
    """Nhận diện môn thi & mốc ngày thi (YYYY-MM-DD) từ tiêu đề task hoặc tên Project liên kết."""
    exam_map = exam_dates if exam_dates is not None else EXAM_DATES
    if not exam_map:
        return None, None

    if isinstance(item, dict):
        texts = [item.get("title") or ""]
        if item.get("project_title"):
            texts.append(str(item["project_title"]))
        texts.extend(str(x) for x in (item.get("project_titles") or []) if x)
    else:
        texts = [str(item or "")]

    padded_texts = [f" {f} " for f in (_fold_text(t) for t in texts) if f]
    if not padded_texts:
        return None, None

    matches: dict[str, str] = {}
    # 1) Nhận diện theo bảng từ khóa chuẩn & bí danh môn thi
    for keywords, canonical, lookup_keys in SUBJECT_ALIAS_RULES:
        ex_iso = None
        for lk in lookup_keys:
            if lk in exam_map:
                ex_iso = _valid_iso_date(exam_map[lk])
                if ex_iso:
                    break
        if not ex_iso:
            continue
        if any(f" {kw} " in pt for pt in padded_texts for kw in keywords):
            matches[canonical] = ex_iso

    # 2) Hỗ trợ khóa tùy chỉnh bất kỳ trong exam_dates
    for raw_key, raw_date in exam_map.items():
        ex_iso = _valid_iso_date(raw_date)
        if not ex_iso:
            continue
        fk = _fold_text(raw_key)
        if not fk:
            continue
        if any(f" {fk} " in pt for pt in padded_texts):
            canon = "INT14135" if fk == "blockchain" and "INT14135" in exam_map else raw_key
            matches.setdefault(canon, ex_iso)

    if not matches:
        return None, None

    candidates = [(ex_iso, subj) for subj, ex_iso in matches.items()]
    ref_today = _valid_iso_date(today_iso)
    if ref_today:
        upcoming = [c for c in candidates if c[0] >= ref_today]
        if upcoming:
            upcoming.sort()
            return upcoming[0][1], upcoming[0][0]
    candidates.sort()
    return candidates[0][1], candidates[0][0]


def _is_urgent_p1(title: str) -> bool:
    tag_re = CONFIG.get("reminder", {}).get("followup_tag_regex") or r"\[[^\]]*P1[^\]]*\]"
    return bool(re.search(tag_re, title or "", flags=re.IGNORECASE))


def is_ignored_notice_task(
    item: dict | str,
    ignore_keywords: list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Kiểm tra thẻ thông báo / nghỉ phép / sự kiện dài ngày cần bỏ qua khi xếp giờ bù."""
    title = (item.get("title") or "") if isinstance(item, dict) else str(item or "")
    if not title.strip():
        return True

    if re.search(r"^\s*\[\s*th(?:ô|o)ng\s*b(?:á|a)o\b", title, flags=re.IGNORECASE):
        return True

    folded = _fold_text(title)
    if not folded:
        return True
    padded = f" {folded} "
    kws = ignore_keywords if ignore_keywords is not None else IGNORE_KEYWORDS
    for kw in kws:
        fkw = _fold_text(kw)
        if fkw and f" {fkw} " in padded:
            return True

    if isinstance(item, dict):
        d_start = _valid_iso_date(item.get("due"))
        d_end = _valid_iso_date(item.get("due_end"))
        if d_start and d_end:
            span_days = (date.fromisoformat(d_end) - date.fromisoformat(d_start)).days
            if span_days >= 14 and not _is_urgent_p1(title) and detect_exam_subject(item)[0] is None:
                return True
    return False


def partition_overdue_tasks(
    items: list[dict],
    today_iso: str,
    exam_dates: dict[str, str] | None = None,
    window_days: int | None = None,
    ignore_keywords: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Phân tách overdue thành (Tầng 1 active_window, Tầng 2 backlog_deferred, ignored_items)."""
    ref_iso = _valid_iso_date(today_iso) or now().date().isoformat()
    ref_date = date.fromisoformat(ref_iso)
    win = SLIDING_WINDOW_DAYS if window_days is None else int(window_days)
    exam_map = exam_dates if exam_dates is not None else EXAM_DATES

    active_window: list[dict] = []
    backlog_deferred: list[dict] = []
    ignored_items: list[dict] = []

    for it in items or []:
        entry = dict(it)
        if is_ignored_notice_task(entry, ignore_keywords=ignore_keywords):
            entry["tier"] = "ignored"
            ignored_items.append(entry)
            continue

        subj, ex_iso = detect_exam_subject(entry, exam_dates=exam_map, today_iso=ref_iso)
        entry["subject"] = subj
        entry["exam_date"] = ex_iso
        if subj and ex_iso:
            days_left = (date.fromisoformat(ex_iso) - ref_date).days
            entry["days_until_exam"] = days_left
            if 0 <= days_left <= win:
                entry["tier"] = "active_window"
                active_window.append(entry)
            else:
                entry["tier"] = "backlog_deferred"
                backlog_deferred.append(entry)
        else:
            entry["days_until_exam"] = None
            if _is_urgent_p1(entry.get("title", "")):
                entry["tier"] = "active_window"
                active_window.append(entry)
            else:
                entry["tier"] = "backlog_deferred"
                backlog_deferred.append(entry)

    active_window.sort(
        key=lambda x: (
            x.get("exam_date") or "9999-12-31",
            (x.get("due") or "9999-12-31")[:10],
            x.get("due") or "",
            str(x.get("id", "")),
        )
    )
    backlog_deferred.sort(
        key=lambda x: (
            0 if (x.get("exam_date") and (x.get("days_until_exam") or 0) >= 0) else 1,
            x.get("exam_date") if (x.get("exam_date") and (x.get("days_until_exam") or 0) >= 0) else "9999-12-31",
            (x.get("due") or "9999-12-31")[:10],
            str(x.get("id", "")),
        )
    )
    return active_window, backlog_deferred, ignored_items


def _plain(rt) -> str:
    return "".join(x.get("plain_text", "") for x in (rt or []))


def _query_open_tasks(notion, ds_id: str) -> list[dict]:
    rows, cursor = [], None
    flt = {
        "and": [
            {"property": "Status", "status": {"does_not_equal": "Done"}},
            {"property": "Status", "status": {"does_not_equal": "Archived"}},
        ]
    }
    while True:
        q = notion.data_sources.query(data_source_id=ds_id, start_cursor=cursor, page_size=100, filter=flt)
        rows.extend(q.get("results", []))
        if not q.get("has_more"):
            return rows
        cursor = q.get("next_cursor")


def _lookup_minutes(title: str, category: str, state_pending: list[dict] | None, default_minutes: int) -> int:
    best_min, best_score = None, 0.0
    for p in state_pending or []:
        if p.get("status") != "overdue" or p.get("category") != category:
            continue
        sc = similarity(p.get("title", ""), title)
        if sc >= 0.85 and sc > best_score and p.get("minutes"):
            best_score = sc
            best_min = int(p["minutes"])
    return best_min if best_min is not None else default_minutes


def _load_project_title_map(notion, proj_ds_id: str | None) -> dict[str, str]:
    if not notion or not proj_ds_id:
        return {}
    try:
        rows, cursor = [], None
        while True:
            q = notion.data_sources.query(data_source_id=proj_ds_id, start_cursor=cursor, page_size=100)
            rows.extend(q.get("results", []))
            if not q.get("has_more"):
                break
            cursor = q.get("next_cursor")
        out: dict[str, str] = {}
        for r in rows:
            for pv in (r.get("properties") or {}).values():
                if pv.get("type") == "title":
                    ptitle = _plain(pv.get("title")).strip()
                    if r.get("id") and ptitle:
                        out[r["id"]] = ptitle
                    break
        return out
    except Exception as e:
        log.warning("Bỏ qua đọc bảng Projects (%s) khi đối soát EOD: %s", proj_ds_id, e)
        return {}


def fetch_notion_overdue_tasks(
    notion,
    today_iso: str,
    state_pending: list[dict] | None = None,
    default_minutes: int | None = None,
) -> list[dict]:
    """Đọc các Task có Status != Done (và != Archived) & Due <= today_iso trực tiếp từ School_Tasks / Workspace_Tasks."""
    def_min = int(default_minutes or E["default_makeup_minutes"])
    out = []
    for category, ds_id in TASK_DS_BY_CAT:
        rows = _query_open_tasks(notion, ds_id)
        has_proj_rel = any(((r.get("properties") or {}).get("Project") or {}).get("relation") for r in rows)
        proj_map = _load_project_title_map(notion, PROJ_DS_BY_CAT.get(category)) if has_proj_rel else {}
        cat_items = []
        for r in rows:
            props = r.get("properties") or {}
            st_name = ((props.get("Status") or {}).get("status") or {}).get("name")
            if st_name in ("Done", "Archived"):
                continue
            due_obj = (props.get("Due") or {}).get("date")
            due_start = (due_obj or {}).get("start")
            if not due_start or due_start[:10] > today_iso:
                continue
            title = _plain((props.get("Task name") or {}).get("title")).strip()
            if not title:
                continue
            due_end = (due_obj or {}).get("end")
            rel_list = ((props.get("Project") or {}).get("relation") or [])
            proj_ids = [x["id"] for x in rel_list if x.get("id")]
            proj_titles = [proj_map[pid] for pid in proj_ids if pid in proj_map]
            mins = _lookup_minutes(title, category, state_pending, def_min)
            cat_items.append({
                "id": r["id"],
                "notion_id": r["id"],
                "title": title,
                "category": category,
                "status": "overdue",
                "notion_status": st_name,
                "due": due_start,
                "due_end": due_end,
                "project_ids": proj_ids,
                "project_titles": proj_titles,
                "minutes": mins,
            })
        cat_items.sort(key=lambda x: (x["due"][:10], x["due"], x["id"]))
        out.extend(cat_items)
    return out


def load_eod_overdue_items(today_iso: str, st: dict, notion=None) -> tuple[list[dict], str | None]:
    """Lấy danh sách overdue từ Notion Tasks DB (+ Habit trong state); fallback về state nếu lỗi kết nối."""
    pending_list = st.get("pending", [])
    try:
        if notion is None:
            token = os.getenv("NOTION_TOKEN", "").strip()
            if not token:
                raise RuntimeError("Thiếu NOTION_TOKEN")
            notion = Client(auth=token)
        notion_items = fetch_notion_overdue_tasks(notion, today_iso, state_pending=pending_list)
        habit_items = [
            p for p in pending_list
            if p.get("status") == "overdue" and p.get("category") == "Habit"
        ]
        return notion_items + habit_items, None
    except Exception as e:
        log.warning("Không đọc được Notion Tasks DB khi đối soát EOD, dùng state cục bộ: %s", e)
        fallback = [p for p in pending_list if p.get("status") == "overdue"]
        return fallback, f"Notion Tasks DB: {e}"


from makeup.slots import busy_intervals, free_slots, parse_hm  # noqa: E402


def suggest(items, slots):
    slots = [list(s) for s in slots]
    cap = timedelta(minutes=E["max_slot_minutes"])
    result = {}
    for it in items:
        need = timedelta(minutes=int(it.get("minutes") or E["default_makeup_minutes"]))
        got = []
        for sl in slots:
            if need <= timedelta(0):
                break
            length = min(sl[1] - sl[0], cap, need)
            if length < timedelta(minutes=30) and length < need:
                continue
            got.append((sl[0], sl[0] + length))
            sl[0] += length + timedelta(minutes=E["buffer_minutes"])
            need -= length
        result[it["id"]] = (got, need)
    return result


def fmt(s, e):
    return f"{s:%a %d/%m %H:%M}–{e:%H:%M}"


def _esc_md_cell(val: str) -> str:
    return " ".join(str(val or "").splitlines()).replace("|", r"\|").strip()


def render_eod_report(
    t: datetime,
    active_window: list[dict],
    backlog_deferred: list[dict],
    sug: dict,
    checks: list[dict],
    errors: list[str] | None = None,
    ignored_items: list[dict] | None = None,
) -> str:
    """Render báo cáo đối soát cuối ngày phân tách Tầng 1 (48h slots) và bảng Tầng 2 (Dự phòng)."""
    errors = list(errors or [])
    ignored_items = list(ignored_items or [])
    has_any = bool(active_window or backlog_deferred or checks)

    lines = [f"# Đối soát cuối ngày {t:%d/%m/%Y %H:%M}", ""]
    lines.append(
        f"- Tầng 1 — Ưu tiên xếp bù ngay (<= {SLIDING_WINDOW_DAYS} ngày trước thi / `[P1]` gấp): **{len(active_window)}**"
    )
    lines.append(
        f"- Tầng 2 — Ngăn kéo dự phòng (> {SLIDING_WINDOW_DAYS} ngày / `[P3]` chưa gấp): **{len(backlog_deferred)}**"
    )
    lines.append(f"- Chưa xác nhận (pending_check): **{len(checks)}**")
    if ignored_items:
        lines.append(f"- Đã bỏ qua thẻ thông báo/sự kiện dài ngày: **{len(ignored_items)}**")
    if errors:
        lines.append(f"- ⚠️ Nguồn dữ liệu lỗi: {'; '.join(errors)}")
    lines.append("")

    if active_window:
        lines.append(
            f"## Tầng 1 — Gợi ý giờ bù 48h tới (<= {SLIDING_WINDOW_DAYS} ngày trước thi & [P1] gấp, tránh ca dạy cố định & đá bóng T6)"
        )
        for p in active_window:
            default_need = timedelta(minutes=int(p.get("minutes") or E["default_makeup_minutes"]))
            got, rest = sug.get(p["id"], ([], default_need))
            exam_tag = ""
            if p.get("subject") and p.get("exam_date"):
                d_left = p.get("days_until_exam")
                d_txt = "thi hôm nay" if d_left == 0 else f"còn {d_left} ngày"
                exam_tag = f" • Thi {p['subject']}: {p['exam_date']} ({d_txt})"
            due_tag = f" • Due: {p['due'][:10]}" if p.get("due") else ""
            lines.append(f"- **[{p['category']}] {p['title']}**{exam_tag}{due_tag} — thiếu {p.get('minutes')} phút")
            for s, e in got:
                lines.append(f"  - 👉 {fmt(s, e)}")
            if not got:
                lines.append("  - (không còn khoảng trống phù hợp trong 48h)")
            elif rest > timedelta(0):
                lines.append(f"  - còn thiếu ~{int(rest.total_seconds() // 60)} phút chưa xếp được")
    elif backlog_deferred:
        lines.append(f"*(Không có việc Tầng 1 trong cửa sổ <= {SLIDING_WINDOW_DAYS} ngày cần ép slot 48h ngay)*")

    if checks:
        lines.append("")
        lines.append("## Cần xác nhận (xong / chưa xong?)")
        for p in checks:
            lines.append(f"- [{p['category']}] {p['title']} (từ {p['created'][:16]})")

    if backlog_deferred:
        lines.append("")
        lines.append(f"## Tầng 2 — {BACKLOG_LABEL}")
        lines.append("")
        lines.append("| Phân loại | Công việc | Môn / Nhóm | Ngày thi | Due | Thời lượng |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for p in backlog_deferred:
            cat_cell = _esc_md_cell(p.get("category") or "—")
            title_cell = _esc_md_cell(p.get("title") or "")
            if p.get("subject"):
                subj_cell = _esc_md_cell(p["subject"])
            elif "[p3]" in (p.get("title") or "").lower():
                subj_cell = "`[P3]` Chưa gấp"
            else:
                subj_cell = "Chưa gấp"
            if p.get("exam_date"):
                d_left = p.get("days_until_exam")
                if d_left is not None and d_left >= 0:
                    exam_cell = f"{p['exam_date']} (còn {d_left} ngày)"
                else:
                    exam_cell = f"{p['exam_date']} (đã qua)"
            else:
                exam_cell = "—"
            due_cell = _esc_md_cell((p.get("due") or "—")[:10])
            mins_cell = f"{p.get('minutes') or E['default_makeup_minutes']}p"
            lines.append(f"| {cat_cell} | {title_cell} | {subj_cell} | {exam_cell} | {due_cell} | {mins_cell} |")

    if not has_any:
        lines.append("🎉 Không có việc tồn đọng.")
    return "\n".join(lines)


@dataclass
class EodData:
    t: datetime
    today: str
    active_window: list[dict[str, Any]]
    backlog_deferred: list[dict[str, Any]]
    ignored_items: list[dict[str, Any]]
    checks: list[dict[str, Any]]
    suggestions: dict[str, tuple[list[tuple[datetime, datetime]], timedelta]]
    free_slots_48h: list[tuple[datetime, datetime]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    completed_today_count: int = 0

    @property
    def total_needed_minutes_48h(self) -> int:
        return sum(int(p.get("minutes") or E["default_makeup_minutes"]) for p in (self.active_window or []))

    @property
    def total_free_minutes_48h(self) -> int:
        return sum(int((e - s).total_seconds() // 60) for s, e in (self.free_slots_48h or []))


def _count_completed_today(st: dict[str, Any], today_iso: str) -> int:
    cnt = 0
    for ev in (st.get("events") or {}).values():
        if ev.get("status") == "completed" and str(ev.get("updated") or "")[:10] == today_iso:
            cnt += 1
    return cnt


def collect_eod_data(
    t: datetime,
    st: dict[str, Any] | None = None,
    source: str | None = None,
    notion: Any = None,
) -> EodData:
    """Thu thập toàn bộ dữ liệu đối soát cuối ngày (độc lập với tầng trình bày Markdown / Discord)."""
    state_obj = st if st is not None else load_state()
    today_iso = t.date().isoformat()
    checks = [
        p for p in state_obj.get("pending", [])
        if p.get("status") == "pending_check" and not is_event_resolved(state_obj, p.get("event_key"))
    ]
    raw_overdue, notion_err = load_eod_overdue_items(today_iso, state_obj, notion=notion)
    active_window, backlog_deferred, ignored_items = partition_overdue_tasks(raw_overdue, today_iso)

    horizon = t + timedelta(hours=E["lookahead_hours"])
    busy, errors = busy_intervals(t, horizon, source)
    err_list = list(errors or [])
    if notion_err:
        err_list.append(notion_err)
    slots = free_slots(t, horizon, busy)
    sug = suggest(active_window, slots)

    return EodData(
        t=t,
        today=today_iso,
        active_window=active_window,
        backlog_deferred=backlog_deferred,
        ignored_items=ignored_items,
        checks=checks,
        suggestions=sug,
        free_slots_48h=slots,
        errors=err_list,
        completed_today_count=_count_completed_today(state_obj, today_iso),
    )


def render_markdown(data: EodData) -> str:
    return render_eod_report(
        data.t,
        data.active_window,
        data.backlog_deferred,
        data.suggestions,
        data.checks,
        errors=data.errors,
        ignored_items=data.ignored_items,
    )


def to_discord_messages(data: EodData) -> dict[str, Any]:
    """Chuyển EodData thành gói dữ liệu cấu trúc cho kênh #chốt-sổ (thread theo ngày)."""
    batch_plan: list[dict[str, Any]] = []
    tier1_entries: list[dict[str, Any]] = []
    for item in data.active_window:
        got, rest = data.suggestions.get(item["id"], ([], timedelta(0)))
        ser_blocks = [[s.isoformat(), e.isoformat()] for s, e in got]
        tier1_entries.append({
            "task": item,
            "blocks": ser_blocks,
            "unscheduled_minutes": int(rest.total_seconds() // 60),
        })
        if ser_blocks:
            batch_plan.append({"task": item, "blocks": ser_blocks})

    return {
        "thread_name": f"Chốt sổ {data.t:%d/%m}",
        "date": data.today,
        "overview": {
            "tier1_count": len(data.active_window),
            "tier2_count": len(data.backlog_deferred),
            "pending_check_count": len(data.checks),
            "completed_today_count": data.completed_today_count,
            "needed_minutes_48h": data.total_needed_minutes_48h,
            "free_minutes_48h": data.total_free_minutes_48h,
            "errors": list(data.errors),
        },
        "pending_checks": list(data.checks),
        "tier1_entries": tier1_entries,
        "batch_plan": batch_plan,
        "tier2_items": list(data.backlog_deferred),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-dialog", action="store_true", help="không bật hộp thoại (dùng khi Agent chạy trong chat)")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in báo cáo đối soát thử, không ghi file/state/notify")
    ap.add_argument("--source", choices=["ics", "gcalendar"])
    ap.add_argument("--now")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    t = datetime.fromisoformat(a.now).astimezone(TZ) if a.now else now()
    today = t.date().isoformat()

    # 1) rà pending_check bằng hộp thoại 3 nút
    st = load_state()
    ch_cfg = CONFIG.get("channels", {})
    show_mac_dialog = (not a.no_dialog) and (not a.dry_run) and bool(ch_cfg.get("mac_dialog", True))
    if show_mac_dialog:
        for p in [
            p for p in st.get("pending", [])
            if p.get("status") == "pending_check" and not is_event_resolved(st, p.get("event_key"))
        ]:
            choice = ask_task_status(p["title"])
            if choice == "completed":
                note = ask_completion_note(p["title"]).strip()
                run_complete_task(p["title"], p["category"], "completed", key=p.get("event_key"), note=note or None)
            elif choice == "partial":
                raw_in = ask_partial_input(p["title"])
                note, next_task = parse_progress_input(raw_in)
                run_complete_task(
                    p["title"], p["category"], "partial",
                    key=p.get("event_key"), note=note or None, next_task=next_task or None,
                )
            elif choice == "overdue":
                run_complete_task(p["title"], p["category"], "overdue", minutes=p.get("minutes"), key=p.get("event_key"))
        st = load_state()

    data = collect_eod_data(t, st=st, source=a.source)
    active_window = data.active_window
    backlog_deferred = data.backlog_deferred
    checks = data.checks
    sug = data.suggestions
    errors = data.errors
    urgent_pending = active_window + checks
    has_any = bool(active_window or backlog_deferred or checks)

    # 3) báo cáo
    report = render_markdown(data)

    if a.dry_run:
        print(report + "\n\n[DRY-RUN]")
        return

    (LOGS / f"eod_report_{today}.md").write_text(report, encoding="utf-8")
    print(report)

    if not a.no_dialog or a.force:
        notify(
            "📋 Đối soát cuối ngày",
            f"Tầng 1: {len(active_window)} cần bù, Tầng 2: {len(backlog_deferred)} dự phòng, {len(checks)} chưa xác nhận.",
            "Glass",
            push=False,
        )
        push_lines = [
            f"Tầng 1 (xếp bù ngay): {len(active_window)} | Tầng 2 (dự phòng): {len(backlog_deferred)} | Chưa xác nhận: {len(checks)}"
        ]
        if errors:
            push_lines.append(f"⚠️ Lỗi nguồn: {'; '.join(errors)[:120]}")
        for p in active_window:
            got, rest = sug[p["id"]]
            slot_str = ", ".join(fmt(s, e) for s, e in got) if got else "chưa có slot trống 48h"
            if rest > timedelta(0) and got:
                slot_str += f" (còn thiếu ~{int(rest.total_seconds() // 60)}p)"
            push_lines.append(f"⏳ [{p['category']}] {p['title']} ({p.get('minutes')}p) → {slot_str}")
        if backlog_deferred:
            push_lines.append(f"📦 {BACKLOG_LABEL}: {len(backlog_deferred)} việc (xem báo cáo EOD)")
        for p in checks:
            push_lines.append(f"❓ Chưa xác nhận: [{p['category']}] {p['title']}")
        if not has_any:
            push_lines.append("🎉 Không có việc tồn đọng hôm nay.")
        channels.dispatch(
            OutMessage(
                kind=MsgKind.EOD_REPORT,
                channel_key="eod",
                title=f"📋 Đối soát cuối ngày ({t:%d/%m})",
                body="\n".join(push_lines),
                priority=4 if urgent_pending else 3,
                tags=["clipboard"],
                dedupe_key=f"eod|{today}" if not a.force else None,
                meta={"date": today, "eod_bundle": to_discord_messages(data)},
            )
        )
    with state_lock():
        cur = load_state()
        cur["eod_done"][today] = t.isoformat()
        save_state(cur)


if __name__ == "__main__":
    main()
