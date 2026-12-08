"""Ghi nhật ký thay đổi dữ liệu bên ngoài (Notion) vào logs/changes.jsonl để hỗ trợ hoàn tác."""
import json
from pathlib import Path
from typing import Any

from common import LOGS, get_logger, now

log = get_logger("changes_log")
DEFAULT_CHANGES_LOG = LOGS / "changes.jsonl"


def extract_before_props(existing_row: dict[str, Any] | None, new_props: dict[str, Any]) -> dict[str, Any]:
    """Trích xuất giá trị thuộc tính cũ ở định dạng Notion write-payload để có thể khôi phục."""
    if not existing_row or not isinstance(existing_row, dict):
        return {}
    raw_props = existing_row.get("properties") or {}
    before: dict[str, Any] = {}
    for col in (new_props or {}).keys():
        cur = raw_props.get(col)
        if not isinstance(cur, dict):
            continue
        ptype = cur.get("type")
        if ptype == "status":
            st_obj = cur.get("status")
            if isinstance(st_obj, dict) and st_obj.get("name"):
                before[col] = {"status": {"name": st_obj["name"]}}
        elif ptype == "select":
            sel = cur.get("select")
            before[col] = {"select": {"name": sel["name"]} if isinstance(sel, dict) and sel.get("name") else None}
        elif ptype == "date":
            dt_obj = cur.get("date")
            if isinstance(dt_obj, dict) and dt_obj.get("start"):
                val = {"start": dt_obj["start"]}
                if dt_obj.get("end"):
                    val["end"] = dt_obj["end"]
                before[col] = {"date": val}
            else:
                before[col] = {"date": None}
        elif ptype == "number":
            before[col] = {"number": cur.get("number")}
        elif ptype == "checkbox":
            before[col] = {"checkbox": bool(cur.get("checkbox"))}
        elif ptype == "relation":
            rels = cur.get("relation") or []
            before[col] = {"relation": [{"id": r["id"]} for r in rels if isinstance(r, dict) and r.get("id")]}
        elif ptype == "rich_text":
            txt = "".join(x.get("plain_text", "") for x in (cur.get("rich_text") or []))
            before[col] = {"rich_text": [{"type": "text", "text": {"content": txt}}]} if txt else {"rich_text": []}
        elif ptype == "title":
            txt = "".join(x.get("plain_text", "") for x in (cur.get("title") or []))
            if txt:
                before[col] = {"title": [{"type": "text", "text": {"content": txt}}]}
    return before


def log_change(
    system: str,
    op: str,
    page_or_ds_id: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ts: str | None = None,
    log_path: Path | str | None = None,
) -> dict[str, Any]:
    """Ghi 1 dòng JSONL: {ts, system, op, page_or_ds_id, before, after}."""
    target = Path(log_path) if log_path is not None else DEFAULT_CHANGES_LOG
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": ts or now().isoformat(timespec="seconds"),
        "system": system,
        "op": op,
        "page_or_ds_id": str(page_or_ds_id),
        "before": dict(before or {}),
        "after": dict(after or {}),
    }
    try:
        with open(target, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        log.warning("Không ghi được changes.jsonl (%s): %s", target, exc)
    return record
