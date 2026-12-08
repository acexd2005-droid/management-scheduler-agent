#!/usr/bin/env python3
"""Đánh dấu hoàn thành / xong 1 phần / trễ hạn một đầu việc trong Notion.

Dùng:
  complete_task.py "<tên việc>" <School|Workspace|Habit> <completed|overdue|partial>
                   [--minutes N] [--key EVENT_KEY] [--note "..."] [--next-task "..."]
                   [--auto-fallback] [--dry-run]
"""
import argparse
from datetime import timedelta
import json
import os
import re
import sys
import unicodedata
import uuid

sys.path.insert(0, os.path.dirname(__file__))
from notion_client import Client  # noqa: E402

from changes_log import extract_before_props, log_change  # noqa: E402
from common import (CONFIG, LOGS, get_logger, load_state, now, save_state,  # noqa: E402
                    similarity, state_lock)

log = get_logger("complete_task")
PENDING_HEADING = "Pending / Cần xếp lịch bù"
OVERDUE_PREFIX = "[Quá hạn - Cần xếp bù]"
CONTINUE_PREFIX = "[Tiếp tục]"
MATCH_MIN = 0.55
DEDUPE_MIN = 0.85

PAGES = CONFIG["notion_pages"]
DS = CONFIG["notion_data_sources"]
CAT_PAGE = {"School": PAGES["School"], "Workspace": PAGES["Workspace"], "Habit": PAGES["Habit_Tracker"]}
CAT_TASK_DS = {"School": DS["School_Tasks"], "Workspace": DS["Workspace_Tasks"]}

SCHOOL_PROJECT_RULES = [
    (("int14135", "blockchain"), "Blockchain INT14135", ("blockchain int14135", "int14135")),
    (("skd1108",), "BTL SKD1108", ("btl skd1108", "skd1108")),
    (("atbmhttt",), "ATBMHTTT", ("atbmhttt",)),
    (("qldl tai chinh", "quan ly du lieu tai chinh"), "QLDL Tài chính", ("qldl tai chinh", "quan ly du lieu tai chinh")),
    (("qtrr", "quan tri rui ro"), "QTRR", ("qtrr", "quan tri rui ro")),
]


def _fold_text(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _match_school_project_rule(*texts: str):
    for raw in texts:
        folded = _fold_text(raw)
        if not folded:
            continue
        padded = f" {folded} "
        for keywords, canonical, aliases in SCHOOL_PROJECT_RULES:
            if any(f" {kw} " in padded for kw in keywords):
                return canonical, aliases
    return None


def resolve_project_relation(notion, task_ds_id: str, category: str, *texts: str):
    """Tìm cột Relation nối sang Projects và ID thẻ Project tương ứng (Safe-optional)."""
    if category != "School":
        return None, None, None
    rule = _match_school_project_rule(*texts)
    if not rule:
        return None, None, None
    _, aliases = rule
    try:
        if not hasattr(notion, "data_sources") or not hasattr(notion.data_sources, "retrieve"):
            return None, None, None
        cache = getattr(notion, "_proj_rel_cache", None)
        if cache is None:
            cache = {}
            try:
                setattr(notion, "_proj_rel_cache", cache)
            except Exception:
                pass
        schema_key = ("schema", task_ds_id)
        if schema_key not in cache:
            cache[schema_key] = notion.data_sources.retrieve(data_source_id=task_ds_id)
        meta = cache[schema_key] or {}
        props_meta = meta.get("properties") or {}

        rel_col, target_ds = None, None
        for col_name, pinfo in props_meta.items():
            if pinfo.get("type") != "relation":
                continue
            r_ds = (pinfo.get("relation") or {}).get("data_source_id")
            if r_ds and r_ds == task_ds_id:
                continue
            if col_name == "Project" or r_ds == DS.get("School_Projects"):
                rel_col = col_name
                target_ds = r_ds or DS.get("School_Projects")
                if col_name == "Project":
                    break
        if not rel_col or not target_ds:
            return None, None, None

        rows_key = ("rows", target_ds)
        if rows_key not in cache:
            cache[rows_key] = query_all(notion, target_ds)
        proj_rows = cache[rows_key]

        def _proj_title(prow: dict) -> str:
            for pv in (prow.get("properties") or {}).values():
                if pv.get("type") == "title":
                    return plain(pv.get("title"))
            return ""

        for prow in proj_rows:
            ptitle = _proj_title(prow)
            folded_title = _fold_text(ptitle)
            if folded_title and folded_title in aliases:
                return rel_col, prow["id"], ptitle
        for prow in proj_rows:
            ptitle = _proj_title(prow)
            folded_title = _fold_text(ptitle)
            if not folded_title:
                continue
            padded_title = f" {folded_title} "
            if any(f" {al} " in padded_title for al in aliases):
                return rel_col, prow["id"], ptitle
        return None, None, None
    except Exception as e:
        log.warning("Bỏ qua gắn Project relation an toàn (%s): %s", task_ds_id, e)
        return None, None, None


def _apply_project_relation_if_needed(
    props: dict, existing_row: dict | None, rel_col: str | None, proj_id: str | None
) -> bool:
    if not rel_col or not proj_id:
        return False
    if existing_row is not None:
        cur_rel = ((existing_row.get("properties") or {}).get(rel_col) or {}).get("relation") or []
        if len(cur_rel) > 0:
            return False
    props[rel_col] = {"relation": [{"id": proj_id}]}
    return True


def plain(rt):
    return "".join(x.get("plain_text", "") for x in rt or [])


def best_match(rows, title_key, title):
    best, score = None, 0.0
    for r in rows:
        s = similarity(title, plain(r["properties"][title_key]["title"]))
        if s > score:
            best, score = r, s
    return (best, score) if score >= MATCH_MIN else (None, score)


def query_all(notion, ds, **kw):
    rows, c = [], None
    while True:
        q = notion.data_sources.query(data_source_id=ds, start_cursor=c, page_size=100, **kw)
        rows += q["results"]
        if not q.get("has_more"):
            return rows
        c = q["next_cursor"]


def find_task_row(notion, ds, title):
    """Ưu tiên tìm Task chưa Done; nếu không thấy mới tìm trong các dòng đã Done."""
    open_rows = query_all(notion, ds, filter={"property": "Status", "status": {"does_not_equal": "Done"}})
    row, score = best_match(open_rows, "Task name", title)
    if row:
        return row, score
    done_rows = query_all(notion, ds, filter={"property": "Status", "status": {"equals": "Done"}})
    return best_match(done_rows, "Task name", title)


def todo_block(text, checked=False):
    return {"object": "block", "type": "to_do",
            "to_do": {"rich_text": [{"type": "text", "text": {"content": text}}], "checked": checked}}


def progress_block(ts_short: str, note: str):
    content = f"[{ts_short}] Tiến độ: {note.strip()}"[:1950]
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": [{"type": "text", "text": {"content": content}}]}}


def append_progress_note(notion, page_id: str, ts_short: str, note: str):
    if not (note or "").strip():
        return
    notion.blocks.children.append(block_id=page_id, children=[progress_block(ts_short, note)])


def append_log_todo(notion, page_id, text, checked):
    notion.blocks.children.append(block_id=page_id, children=[todo_block(text, checked)])


def ensure_pending_heading(notion, page_id):
    c = None
    while True:
        r = notion.blocks.children.list(block_id=page_id, start_cursor=c, page_size=100)
        for b in r["results"]:
            if b["type"] == "heading_2" and plain(b["heading_2"]["rich_text"]).startswith(PENDING_HEADING):
                return b["id"]
        if not r.get("has_more"):
            break
        c = r["next_cursor"]
    res = notion.blocks.children.append(block_id=page_id, children=[
        {"object": "block", "type": "heading_2",
         "heading_2": {"rich_text": [{"type": "text", "text": {"content": PENDING_HEADING}}]}}])
    return res["results"][0]["id"]


def mark_state(title, category, status, minutes, key, ts, auto_fallback=False):
    resolved = not bool(auto_fallback)
    with state_lock():
        st = load_state()
        if key:
            cur_ev = st["events"].get(key, {})
            cur_ask = st.get("asks", {}).get(key, {})
            if auto_fallback and (cur_ev.get("resolved") or cur_ask.get("resolved")):
                return False  # đã resolved từ điện thoại trước đó, không ghi đè
            ev = st["events"].setdefault(key, {})
            ev.update({
                "title": title,
                "category": category,
                "status": status,
                "resolved": resolved,
                "auto_fallback": bool(auto_fallback),
                "updated": ts,
            })
            if key in st.get("asks", {}):
                st["asks"][key].update({
                    "status": status,
                    "resolved": resolved,
                    "auto_fallback": bool(auto_fallback),
                    "updated": ts,
                })
        # dọn pending trùng key hoặc trùng tên
        st["pending"] = [
            p for p in st["pending"]
            if not ((key and p.get("event_key") == key)
                    or (similarity(p["title"], title) >= 0.85 and p["category"] == category))
        ]
        if status == "overdue":
            st["pending"].append({"id": uuid.uuid4().hex[:8], "title": title, "category": category,
                                  "status": "overdue", "minutes": minutes, "created": ts, "event_key": key})
        elif auto_fallback:
            st["pending"].append({"id": uuid.uuid4().hex[:8], "title": title, "category": category,
                                  "status": "pending_check", "minutes": minutes, "created": ts, "event_key": key})
        save_state(st)
    return True


def _record_notion_change(notion, op: str, page_id: str | None, existing_row: dict | None, after_props: dict):
    """Chỉ ghi vào logs/changes.jsonl khi gọi Notion Client thật (tránh ghi dữ liệu giả từ unit test mock)."""
    if not page_id or not isinstance(notion, Client):
        return
    before = extract_before_props(existing_row, after_props) if op == "update" else {}
    log_change("notion", op, page_id, before=before, after=after_props)


def complete(notion, title, category, ts_iso, ts_short, ts_human, dry, note=""):
    done_in = None
    note = (note or "").strip()
    note_suffix = f" + append body note '[{ts_short}] Tiến độ: {note}'" if note else ""
    completed_date = ts_iso[:10] if (ts_iso and len(ts_iso) >= 10 and ts_iso[4:5] == "-") else now().date().isoformat()

    if category in CAT_TASK_DS:
        ds = CAT_TASK_DS[category]
        row, score = find_task_row(notion, ds, title)
        rel_col, proj_id, proj_name = resolve_project_relation(notion, ds, category, title)
        if row:
            props = {
                "Status": {"status": {"name": "Done"}},
                "Completed on": {"date": {"start": completed_date}},
            }
            linked = _apply_project_relation_if_needed(props, row, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            done_in = (
                f"Tasks DB '{plain(row['properties']['Task name']['title'])}' "
                f"(khớp {score:.2f} → Status=Done, Completed on={completed_date}{proj_suffix}){note_suffix}"
            )
            if not dry:
                notion.pages.update(page_id=row["id"], properties=props)
                _record_notion_change(notion, "update", row["id"], row, props)
                if note:
                    append_progress_note(notion, row["id"], ts_short, note)
        else:
            props = {
                "Task name": {"title": [{"type": "text", "text": {"content": title}}]},
                "Status": {"status": {"name": "Done"}},
                "Completed on": {"date": {"start": completed_date}},
            }
            linked = _apply_project_relation_if_needed(props, None, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            done_in = (
                f"tạo mới thẻ {category} Tasks DB '{title}' "
                f"(Status=Done, Completed on={completed_date}{proj_suffix}){note_suffix}"
            )
            if not dry:
                created = notion.pages.create(
                    parent={"type": "data_source_id", "data_source_id": ds},
                    properties=props,
                )
                if created and created.get("id"):
                    _record_notion_change(notion, "create", created["id"], None, props)
                if note and created and created.get("id"):
                    append_progress_note(notion, created["id"], ts_short, note)
        return done_in

    # Habit
    today = now().date().isoformat()
    rows = query_all(notion, DS["Habit_Tracker"], filter={"property": "Date", "date": {"equals": today}})
    if rows:
        props = rows[0]["properties"]
        cbs = [k for k, v in props.items() if v["type"] == "checkbox"]
        cand = sorted(((similarity(title, k), k) for k in cbs), reverse=True)
        if cand and cand[0][0] >= MATCH_MIN:
            done_in = f"Habit Tracker hôm nay: tick '{cand[0][1]}'{note_suffix}"
            if not dry:
                h_props = {cand[0][1]: {"checkbox": True}}
                notion.pages.update(page_id=rows[0]["id"], properties=h_props)
                _record_notion_change(notion, "update", rows[0]["id"], rows[0], h_props)
                if note:
                    append_progress_note(notion, rows[0]["id"], ts_short, note)
    if not done_in:
        done_in = f"không khớp dòng nào -> ghi to_do ✅ vào trang {category}{note_suffix}"
        if not dry:
            append_log_todo(notion, CAT_PAGE[category], f"{title} — hoàn thành lúc {ts_human}", True)
            if note:
                append_progress_note(notion, CAT_PAGE[category], ts_short, f"{title} — {note}")
    return done_in


def find_open_prefixed_task(notion, ds, prefix, raw_title):
    """Tìm Task '<prefix> <raw_title>' chưa Done (similarity >= 0.85). Trả (row, score) hoặc (None, best)."""
    rows = query_all(notion, ds, filter={"property": "Status", "status": {"does_not_equal": "Done"}})
    rows = [r for r in rows if plain(r["properties"]["Task name"]["title"]).startswith(prefix)]
    best, score = None, 0.0
    for r in rows:
        name = plain(r["properties"]["Task name"]["title"])
        s = similarity(f"{prefix} {raw_title}", name)
        if s > score:
            best, score = r, s
    return (best, score) if score >= DEDUPE_MIN else (None, score)


def find_open_overdue_task(notion, ds, title):
    return find_open_prefixed_task(notion, ds, OVERDUE_PREFIX, title)


def find_open_continue_task(notion, ds, next_title):
    return find_open_prefixed_task(notion, ds, CONTINUE_PREFIX, next_title)


def _strip_continue_prefix(s: str) -> str:
    return re.sub(r"^\[\s*tiếp\s+tục\s*\]\s*", "", (s or "").strip(), flags=re.IGNORECASE).strip()


def mark_partial(notion, title, category, ts_short, dry, note="", next_task="", base_date=None):
    """Upsert Task gốc sang In Progress, append note vào body thẻ Task, và tạo Task phụ [Tiếp tục] (có dedupe)."""
    note = (note or "").strip()
    clean_next = _strip_continue_prefix(next_task)
    tomorrow = ((base_date or now().date()) + timedelta(days=1)).isoformat()
    parts = []

    if category in CAT_TASK_DS:
        ds = CAT_TASK_DS[category]
        row, score = find_task_row(notion, ds, title)
        rel_col, proj_id, proj_name = resolve_project_relation(notion, ds, category, title)
        if row:
            rname = plain(row["properties"]["Task name"]["title"])
            props = {"Status": {"status": {"name": "In Progress"}}}
            linked = _apply_project_relation_if_needed(props, row, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            parts.append(f"Tasks DB '{rname}' (khớp {score:.2f}) → Status=In Progress{proj_suffix}")
            if not dry:
                notion.pages.update(page_id=row["id"], properties=props)
                _record_notion_change(notion, "update", row["id"], row, props)
                if note:
                    append_progress_note(notion, row["id"], ts_short, note)
        else:
            props = {
                "Task name": {"title": [{"type": "text", "text": {"content": title}}]},
                "Status": {"status": {"name": "In Progress"}},
            }
            linked = _apply_project_relation_if_needed(props, None, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            parts.append(f"tạo mới thẻ {category} Tasks DB '{title}' → Status=In Progress{proj_suffix}")
            if not dry:
                created = notion.pages.create(
                    parent={"type": "data_source_id", "data_source_id": ds},
                    properties=props,
                )
                if created and created.get("id"):
                    _record_notion_change(notion, "create", created["id"], None, props)
                if note and created and created.get("id"):
                    append_progress_note(notion, created["id"], ts_short, note)
        if note:
            parts.append(f"append vào body thẻ '[{ts_short}] Tiến độ: {note}'")

        if clean_next:
            existing, nscore = find_open_continue_task(notion, ds, clean_next)
            s_col, s_pid, s_pname = resolve_project_relation(notion, ds, category, clean_next, title)
            if existing:
                old = plain(existing["properties"]["Task name"]["title"])
                sub_props = {
                    "Due": {"date": {"start": tomorrow}},
                    "Priority": {"select": {"name": "High"}},
                }
                sub_linked = _apply_project_relation_if_needed(sub_props, existing, s_col, s_pid)
                sub_proj_suffix = f", Project='{s_pname}'" if sub_linked else ""
                parts.append(
                    f"dedupe Task phụ đã có '{old}' (khớp {nscore:.2f}) → cập nhật Due={tomorrow}, Priority=High{sub_proj_suffix}"
                )
                if not dry:
                    notion.pages.update(page_id=existing["id"], properties=sub_props)
                    _record_notion_change(notion, "update", existing["id"], existing, sub_props)
            else:
                new_name = f"{CONTINUE_PREFIX} {clean_next}"
                sub_props = {
                    "Task name": {"title": [{"type": "text", "text": {"content": new_name}}]},
                    "Status": {"status": {"name": "Not Started"}},
                    "Due": {"date": {"start": tomorrow}},
                    "Priority": {"select": {"name": "High"}},
                }
                sub_linked = _apply_project_relation_if_needed(sub_props, None, s_col, s_pid)
                sub_proj_suffix = f", Project='{s_pname}'" if sub_linked else ""
                parts.append(f"tạo Task phụ '{new_name}' (Not Started, Due={tomorrow}, Priority=High{sub_proj_suffix})")
                if not dry:
                    sub_created = notion.pages.create(
                        parent={"type": "data_source_id", "data_source_id": ds},
                        properties=sub_props,
                    )
                    if sub_created and sub_created.get("id"):
                        _record_notion_change(notion, "create", sub_created["id"], None, sub_props)
    else:
        parts.append(f"ghi nhận tiến độ trên trang {category}")
        if note:
            parts.append(f"append '[{ts_short}] Tiến độ: {note}'")
            if not dry:
                append_progress_note(notion, CAT_PAGE[category], ts_short, f"{title} — {note}")

    return " | ".join(parts)


def _strip_overdue_prefix(s: str) -> str:
    return re.sub(
        r"^\[\s*quá\s+hạn\s*-\s*cần\s+xếp\s+bù\s*\]\s*",
        "",
        (s or "").strip(),
        flags=re.IGNORECASE,
    ).strip()


def mark_overdue(notion, title, category, minutes, ts_human, dry, ts_short="", note="", today_iso=None):
    clean_title = _strip_overdue_prefix(title) or title.strip()
    text = f"{clean_title} — thiếu {minutes} phút (ghi nhận {ts_human})"
    today = today_iso or now().date().isoformat()
    note = (note or "").strip()
    short_ts = ts_short or (ts_human[:5] if ts_human else now().strftime("%d/%m %H:%M"))
    note_suffix = f" + append body note '[{short_ts}] Tiến độ: {note}'" if note else ""

    if category in CAT_TASK_DS:
        ds = CAT_TASK_DS[category]
        existing, score = find_open_overdue_task(notion, ds, clean_title)
        rel_col, proj_id, proj_name = resolve_project_relation(notion, ds, category, clean_title)
        if existing:
            old = plain(existing["properties"]["Task name"]["title"])
            props = {
                "Status": {"status": {"name": "In Progress"}},
                "Due": {"date": {"start": today}},
                "Priority": {"select": {"name": "High"}},
            }
            linked = _apply_project_relation_if_needed(props, existing, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            task_note = (
                f" (+ Task đã có '{old}' (khớp {score:.2f}) → cập nhật Status=In Progress, "
                f"Due={today}, Priority=High{proj_suffix}{note_suffix})"
            )
            if not dry:
                notion.pages.update(page_id=existing["id"], properties=props)
                _record_notion_change(notion, "update", existing["id"], existing, props)
                if note:
                    append_progress_note(notion, existing["id"], short_ts, note)
        else:
            new_name = f"{OVERDUE_PREFIX} {clean_title}"
            props = {
                "Task name": {"title": [{"type": "text", "text": {"content": new_name}}]},
                "Status": {"status": {"name": "In Progress"}},
                "Due": {"date": {"start": today}},
                "Priority": {"select": {"name": "High"}},
            }
            linked = _apply_project_relation_if_needed(props, None, rel_col, proj_id)
            proj_suffix = f", Project='{proj_name}'" if linked else ""
            task_note = (
                f" (+ tạo Task mới '{new_name}' → Status=In Progress, "
                f"Due={today}, Priority=High{proj_suffix}{note_suffix})"
            )
            if not dry:
                created = notion.pages.create(
                    parent={"type": "data_source_id", "data_source_id": ds},
                    properties=props,
                )
                if created and created.get("id"):
                    _record_notion_change(notion, "create", created["id"], None, props)
                if note and created and created.get("id"):
                    append_progress_note(notion, created["id"], short_ts, note)
        return text + task_note

    # Chỉ giữ hành vi ghi checkbox dưới 'Pending / Cần xếp lịch bù' cho Habit
    if not dry:
        hid = ensure_pending_heading(notion, CAT_PAGE[category])
        notion.blocks.children.append(block_id=CAT_PAGE[category], children=[todo_block("⏳ " + text)], after=hid)
        if note:
            append_progress_note(notion, CAT_PAGE[category], short_ts, f"{clean_title} — {note}")
    return text + note_suffix


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("title")
    ap.add_argument("category", choices=["School", "Workspace", "Habit"])
    ap.add_argument("status", choices=["completed", "overdue", "partial"])
    ap.add_argument("--minutes", type=int, default=CONFIG["eod"]["default_makeup_minutes"])
    ap.add_argument("--key")
    ap.add_argument("--note", default="")
    ap.add_argument("--next-task", dest="next_task", default="")
    ap.add_argument("--auto-fallback", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    t = now()
    ts_iso = t.isoformat(timespec="seconds")
    ts_short = t.strftime("%d/%m %H:%M")
    ts_human = t.strftime("%H:%M %d/%m/%Y")
    notion = Client(auth=os.environ["NOTION_TOKEN"])

    if a.status == "completed":
        where = complete(notion, a.title, a.category, ts_iso, ts_short, ts_human, a.dry_run, note=a.note)
        msg = f"✅ Hoàn thành '{a.title}' lúc {ts_human} → {where}"
    elif a.status == "partial":
        where = mark_partial(notion, a.title, a.category, ts_short, a.dry_run,
                             note=a.note, next_task=a.next_task, base_date=t.date())
        msg = f"🔄 Xong 1 phần '{a.title}' lúc {ts_human} → {where}"
    else:
        where = mark_overdue(
            notion,
            a.title,
            a.category,
            a.minutes,
            ts_human,
            a.dry_run,
            ts_short=ts_short,
            note=a.note,
            today_iso=t.date().isoformat(),
        )
        dest = f"{a.category} Tasks DB" if a.category in CAT_TASK_DS else f"trang {a.category}"
        msg = f"⏳ Pending '{where}' → {dest}"

    if not a.dry_run:
        mark_state(a.title, a.category, a.status, a.minutes, a.key, ts_iso, auto_fallback=a.auto_fallback)
        with open(LOGS / "completions.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": ts_iso,
                "title": a.title,
                "category": a.category,
                "status": a.status,
                "minutes": a.minutes if a.status == "overdue" else None,
                "note": a.note.strip() or None,
                "next_task": a.next_task.strip() or None,
                "auto_fallback": bool(a.auto_fallback),
                "detail": msg,
            }, ensure_ascii=False) + "\n")
    print(msg + ("  [DRY-RUN]" if a.dry_run else ""))


if __name__ == "__main__":
    main()
