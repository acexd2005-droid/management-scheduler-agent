"""Logic phân tích thời lượng/hạn chót và tạo/cập nhật task con [Tiếp tục] vào hàng đợi bù Notion."""
from datetime import date, timedelta
import re
from typing import Any

import common
import complete_task as ct
import eod_reconcile as eod


def parse_minutes(raw: str | int | None) -> int:
    """Chuyển chuỗi thời lượng ('60', '1h', '1h30', '90p', \"90'\") thành số phút nguyên 10..480."""
    if raw is None or isinstance(raw, bool):
        raise ValueError("Thời lượng không được để trống.")
    s = str(raw).strip().lower()
    if not s:
        raise ValueError("Thời lượng không được để trống.")

    mins: int | None = None
    m_plain = re.fullmatch(r"(\d+)\s*(?:p|ph|phút|phut|m|min|mins|')?", s)
    if m_plain:
        mins = int(m_plain.group(1))
    else:
        m_hm = re.fullmatch(r"(\d+)\s*(?:h|giờ|gio)\s*(?:(\d+)\s*(?:p|ph|phút|phut|m|min|mins|')?)?", s)
        if m_hm:
            hours = int(m_hm.group(1))
            rem_m = int(m_hm.group(2)) if m_hm.group(2) is not None else 0
            if rem_m >= 60:
                raise ValueError("Số phút lẻ sau giờ phải nhỏ hơn 60.")
            mins = hours * 60 + rem_m
        else:
            m_dec = re.fullmatch(r"(\d+[.,]\d+)\s*(?:h|giờ|gio)", s)
            if m_dec:
                val = float(m_dec.group(1).replace(",", "."))
                mins = int(round(val * 60))

    if mins is None:
        raise ValueError(f"Không nhận diện được định dạng thời lượng: {raw!r}")
    if not (10 <= mins <= 480):
        raise ValueError(f"Thời lượng phải nằm trong khoảng 10–480 phút (nhận được: {mins}).")
    return mins


def resolve_deadline(
    raw_deadline: str | None,
    *subject_texts: str,
    today: date | None = None,
    exam_dates: dict[str, str] | None = None,
) -> str:
    """Chuẩn hóa hạn chót về YYYY-MM-DD. Để trống -> ngày thi EXAM_DATES hoặc hôm nay + 2 ngày."""
    ref_day = today if today is not None else common.now().date()
    s = (raw_deadline or "").strip()
    if s:
        m_iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m_iso:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        m_dm = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", s)
        if m_dm:
            d_num = int(m_dm.group(1))
            m_num = int(m_dm.group(2))
            y_num = int(m_dm.group(3)) if m_dm.group(3) else ref_day.year
            cand = date(y_num, m_num, d_num)
            if not m_dm.group(3) and (ref_day - cand).days > 60:
                cand = date(y_num + 1, m_num, d_num)
            return cand.isoformat()
        raise ValueError(f"Hạn chót không hợp lệ: {raw_deadline!r} (nhập dd/mm hoặc để trống).")

    combined_text = " ".join(t for t in subject_texts if t)
    subj, ex_iso = eod.detect_exam_subject(
        combined_text,
        exam_dates=exam_dates,
        today_iso=ref_day.isoformat(),
    )
    if subj and ex_iso and ex_iso >= ref_day.isoformat():
        return ex_iso
    return (ref_day + timedelta(days=2)).isoformat()


def get_ds_schema_props(notion: Any, ds_id: str) -> dict[str, Any]:
    """Đọc danh sách cột hiện có của data source (có cache trên đối tượng notion, an toàn nếu mock thiếu retrieve)."""
    if not hasattr(notion, "data_sources") or not hasattr(notion.data_sources, "retrieve"):
        return {}
    try:
        cache = getattr(notion, "_proj_rel_cache", None)
        if cache is None:
            cache = {}
            try:
                setattr(notion, "_proj_rel_cache", cache)
            except Exception:
                pass
        schema_key = ("schema", ds_id)
        if schema_key not in cache:
            cache[schema_key] = notion.data_sources.retrieve(data_source_id=ds_id)
        meta = cache[schema_key] or {}
        return dict(meta.get("properties") or {})
    except Exception:
        return {}


def _find_title_col(schema_props: dict[str, Any]) -> str:
    for col_name, pinfo in (schema_props or {}).items():
        if isinstance(pinfo, dict) and pinfo.get("type") == "title":
            return col_name
    return "Task name"


def create_or_update_child(
    notion: Any,
    parent_title: str,
    category: str,
    remaining_text: str,
    minutes: int | None = None,
    deadline: str | None = None,
    note: str = "",
    ts_short: str = "",
    dry: bool = False,
    base_date: date | None = None,
) -> dict[str, Any]:
    """Upsert task gốc -> In Progress + note body, tạo/dedupe task con [Tiếp tục] và đưa vào hàng đợi Queued."""
    clean_note = (note or "").strip()
    clean_rem = ct._strip_continue_prefix(remaining_text)
    short_ts = ts_short or common.now().strftime("%d/%m %H:%M")
    eff_minutes = int(minutes if minutes is not None else common.CONFIG["eod"]["default_makeup_minutes"])
    ref_day = base_date or common.now().date()
    eff_deadline = deadline if deadline else (ref_day + timedelta(days=1)).isoformat()
    parts: list[str] = []

    if category not in ct.CAT_TASK_DS:
        parts.append(f"ghi nhận tiến độ trên trang {category}")
        if clean_note:
            parts.append(f"append '[{short_ts}] Tiến độ: {clean_note}'")
            if not dry:
                ct.append_progress_note(notion, ct.CAT_PAGE[category], short_ts, f"{parent_title} — {clean_note}")
        return {
            "child_page_id": None,
            "parent_page_id": ct.CAT_PAGE[category],
            "child_title": f"{ct.CONTINUE_PREFIX} {clean_rem}" if clean_rem else "",
            "deduped": False,
            "minutes": eff_minutes,
            "deadline": eff_deadline,
            "summary": " | ".join(parts),
        }

    ds = ct.CAT_TASK_DS[category]
    schema_props = get_ds_schema_props(notion, ds)
    title_col = _find_title_col(schema_props)

    row, score = ct.find_task_row(notion, ds, parent_title)
    rel_col, proj_id, proj_name = ct.resolve_project_relation(notion, ds, category, parent_title)

    root_parent_id: str | None = None
    inherited_proj_id: str | None = None

    if row:
        rprops = row.get("properties") or {}
        rname = ct.plain((rprops.get(title_col) or rprops.get("Task name") or {}).get("title"))
        p_props = {"Status": {"status": {"name": "In Progress"}}}
        linked = ct._apply_project_relation_if_needed(p_props, row, rel_col, proj_id)
        proj_suffix = f", Project='{proj_name}'" if linked else ""
        parts.append(f"Tasks DB '{rname}' (khớp {score:.2f}) → Status=In Progress{proj_suffix}")

        parent_rels = ((rprops.get("Parent") or {}).get("relation") or [])
        if parent_rels and parent_rels[0].get("id"):
            root_parent_id = parent_rels[0]["id"]
        else:
            root_parent_id = row["id"]

        existing_projs = ((rprops.get("Project") or {}).get("relation") or [])
        if existing_projs and existing_projs[0].get("id"):
            inherited_proj_id = existing_projs[0]["id"]
        elif linked and proj_id:
            inherited_proj_id = proj_id

        if not dry:
            notion.pages.update(page_id=row["id"], properties=p_props)
            ct._record_notion_change(notion, "update", row["id"], row, p_props)
            if clean_note:
                ct.append_progress_note(notion, row["id"], short_ts, clean_note)
    else:
        p_props = {
            title_col: {"title": [{"type": "text", "text": {"content": parent_title}}]},
            "Status": {"status": {"name": "In Progress"}},
        }
        linked = ct._apply_project_relation_if_needed(p_props, None, rel_col, proj_id)
        proj_suffix = f", Project='{proj_name}'" if linked else ""
        parts.append(f"tạo mới thẻ {category} Tasks DB '{parent_title}' → Status=In Progress{proj_suffix}")
        if linked and proj_id:
            inherited_proj_id = proj_id
        if not dry:
            created = notion.pages.create(
                parent={"type": "data_source_id", "data_source_id": ds},
                properties=p_props,
            )
            if created and created.get("id"):
                root_parent_id = created["id"]
                ct._record_notion_change(notion, "create", created["id"], None, p_props)
                if clean_note:
                    ct.append_progress_note(notion, created["id"], short_ts, clean_note)

    if clean_note:
        parts.append(f"append vào body thẻ '[{short_ts}] Tiến độ: {clean_note}'")

    child_page_id: str | None = None
    deduped = False
    child_title = f"{ct.CONTINUE_PREFIX} {clean_rem}" if clean_rem else ""

    if clean_rem:
        open_rows = ct.query_all(notion, ds, filter={"property": "Status", "status": {"does_not_equal": "Done"}})
        best_child, best_score = None, 0.0
        for cand in open_rows:
            if row and cand.get("id") == row.get("id"):
                continue
            cprops = cand.get("properties") or {}
            cname = ct.plain((cprops.get(title_col) or cprops.get("Task name") or {}).get("title"))
            if not cname.startswith(ct.CONTINUE_PREFIX):
                continue
            mk_status = (((cprops.get("Makeup status") or {}).get("select")) or {}).get("name")
            if mk_status in ("Done", "Skipped"):
                continue
            if "Parent" in schema_props and root_parent_id:
                c_parents = [x.get("id") for x in ((cprops.get("Parent") or {}).get("relation") or []) if x.get("id")]
                if c_parents and root_parent_id not in c_parents:
                    continue
            sc = common.similarity(child_title, cname)
            if sc >= ct.DEDUPE_MIN and sc > best_score:
                best_child, best_score = cand, sc

        s_col, s_pid, s_pname = ct.resolve_project_relation(notion, ds, category, clean_rem, parent_title)
        eff_pcol = "Project" if ("Project" in schema_props and inherited_proj_id) else s_col
        eff_pid = inherited_proj_id or s_pid
        eff_pname = s_pname or proj_name or eff_pid

        if best_child:
            old_name = ct.plain(
                ((best_child.get("properties") or {}).get(title_col) or best_child["properties"]["Task name"]).get("title")
            )
            sub_props: dict[str, Any] = {
                "Due": {"date": {"start": eff_deadline}},
                "Priority": {"select": {"name": "High"}},
            }
            if "Remaining (min)" in schema_props:
                sub_props["Remaining (min)"] = {"number": eff_minutes}
            if "Makeup status" in schema_props:
                sub_props["Makeup status"] = {"select": {"name": "Queued"}}
            sub_linked = ct._apply_project_relation_if_needed(sub_props, best_child, eff_pcol, eff_pid)
            sub_proj_suffix = f", Project='{eff_pname}'" if sub_linked else ""
            parts.append(
                f"dedupe Task phụ đã có '{old_name}' (khớp {best_score:.2f}) → cập nhật Due={eff_deadline}, Priority=High{sub_proj_suffix}"
            )
            if not dry:
                notion.pages.update(page_id=best_child["id"], properties=sub_props)
                ct._record_notion_change(notion, "update", best_child["id"], best_child, sub_props)
            child_page_id = best_child["id"]
            deduped = True
        else:
            sub_props = {
                title_col: {"title": [{"type": "text", "text": {"content": child_title}}]},
                "Status": {"status": {"name": "Not Started"}},
                "Due": {"date": {"start": eff_deadline}},
                "Priority": {"select": {"name": "High"}},
            }
            if "Parent" in schema_props and root_parent_id:
                sub_props["Parent"] = {"relation": [{"id": root_parent_id}]}
            if "Remaining (min)" in schema_props:
                sub_props["Remaining (min)"] = {"number": eff_minutes}
            if "Makeup status" in schema_props:
                sub_props["Makeup status"] = {"select": {"name": "Queued"}}
            if "Makeup attempts" in schema_props:
                sub_props["Makeup attempts"] = {"number": 0}
            sub_linked = ct._apply_project_relation_if_needed(sub_props, None, eff_pcol, eff_pid)
            sub_proj_suffix = f", Project='{eff_pname}'" if sub_linked else ""
            parts.append(f"tạo Task phụ '{child_title}' (Not Started, Due={eff_deadline}, Priority=High{sub_proj_suffix})")
            if not dry:
                sub_created = notion.pages.create(
                    parent={"type": "data_source_id", "data_source_id": ds},
                    properties=sub_props,
                )
                if sub_created and sub_created.get("id"):
                    child_page_id = sub_created["id"]
                    ct._record_notion_change(notion, "create", sub_created["id"], None, sub_props)

    return {
        "child_page_id": child_page_id,
        "parent_page_id": root_parent_id,
        "child_title": child_title,
        "deduped": deduped,
        "minutes": eff_minutes,
        "deadline": eff_deadline,
        "summary": " | ".join(parts),
    }
