#!/usr/bin/env python3
"""Migration idempotent (chỉ THÊM cột mới, không xóa/đổi tên cột cũ) cho School_Tasks & Workspace_Tasks.

Dùng:
  .venv/bin/python scripts/migrate_notion_schema.py --dry-run
  .venv/bin/python scripts/migrate_notion_schema.py
"""
import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))
from notion_client import Client  # noqa: E402

from changes_log import log_change  # noqa: E402
from common import CONFIG, ROOT, get_logger, now  # noqa: E402

log = get_logger("migrate_notion_schema")
DS = CONFIG["notion_data_sources"]

MAKEUP_STATUS_OPTIONS = [
    {"name": "Queued", "color": "yellow"},
    {"name": "Proposed", "color": "blue"},
    {"name": "Scheduled", "color": "purple"},
    {"name": "Done", "color": "green"},
    {"name": "Skipped", "color": "gray"},
]


def build_v2_schema_columns(ds_id: str) -> dict[str, dict[str, Any]]:
    """Định nghĩa 6 cột mới cho hàng đợi bù & sub-schedule v2 (tuyệt đối không chạm cột cũ)."""
    return {
        "Parent": {
            "relation": {
                "data_source_id": ds_id,
                "single_property": {},
            }
        },
        "Remaining (min)": {"number": {"format": "number"}},
        "Makeup status": {"select": {"options": list(MAKEUP_STATUS_OPTIONS)}},
        "Makeup attempts": {"number": {"format": "number"}},
        "Makeup slot": {"date": {}},
        "GCal event ID": {"rich_text": {}},
    }


def migrate_data_sources(
    notion: Any,
    ds_map: dict[str, str] | None = None,
    dry_run: bool = True,
    backup_dir: Path | str | None = None,
    changes_log_path: Path | str | None = None,
) -> dict[str, list[str]]:
    """Kiểm tra schema hiện tại và chỉ thêm các cột còn thiếu."""
    targets = ds_map if ds_map is not None else {
        "School_Tasks": DS["School_Tasks"],
        "Workspace_Tasks": DS["Workspace_Tasks"],
    }

    # Bước 1: Đọc toàn bộ schema trước để tránh ghi dở dang nếu lỗi kết nối
    missing_by_label: dict[str, tuple[str, dict[str, dict[str, Any]]]] = {}
    for label, ds_id in targets.items():
        meta = notion.data_sources.retrieve(data_source_id=ds_id) or {}
        existing_props = set((meta.get("properties") or {}).keys())
        wanted = build_v2_schema_columns(ds_id)
        missing = {col: spec for col, spec in wanted.items() if col not in existing_props}
        missing_by_label[label] = (ds_id, missing)

    result: dict[str, list[str]] = {
        label: list(missing.keys()) for label, (_, missing) in missing_by_label.items()
    }
    if dry_run:
        return result

    is_real_client = isinstance(notion, Client)
    any_added = False
    for label, (ds_id, missing) in missing_by_label.items():
        if not missing:
            continue
        notion.data_sources.update(data_source_id=ds_id, properties=missing)
        any_added = True
        if changes_log_path is not None or is_real_client:
            log_change(
                system="notion",
                op="schema_add",
                page_or_ds_id=ds_id,
                before={},
                after=missing,
                log_path=changes_log_path,
            )

    if any_added and (backup_dir is not None or is_real_client):
        target_bdir = Path(backup_dir) if backup_dir is not None else (ROOT / "backups")
        target_bdir.mkdir(parents=True, exist_ok=True)
        t_cur = now()
        snap_file = target_bdir / f"notion_schema_{t_cur.strftime('%Y%m%d-%H%M%S')}.json"
        snap_file.write_text(
            json.dumps(
                {
                    "ts": t_cur.isoformat(timespec="seconds"),
                    "data_sources": targets,
                    "added_columns": result,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Thêm các cột v2 còn thiếu vào School_Tasks & Workspace_Tasks")
    ap.add_argument("--dry-run", action="store_true", help="Chỉ kiểm tra và in danh sách cột sẽ thêm, không ghi Notion")
    args = ap.parse_args(argv)

    token = os.getenv("NOTION_TOKEN", "").strip()
    if not token:
        log.error("Thiếu NOTION_TOKEN trong môi trường (.env).")
        return 1

    notion = Client(auth=token)
    added = migrate_data_sources(notion, dry_run=args.dry_run)
    prefix = "[DRY-RUN] " if args.dry_run else ""
    for label, cols in added.items():
        if cols:
            print(f"{prefix}{label}: {'sẽ thêm' if args.dry_run else 'đã thêm'} {len(cols)} cột -> {', '.join(cols)}")
        else:
            print(f"{prefix}{label}: đã có đủ 6 cột v2 (không cần thay đổi).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
