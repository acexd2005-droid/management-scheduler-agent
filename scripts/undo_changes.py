#!/usr/bin/env python3
"""Hoàn tác các thay đổi Notion từ logs/changes.jsonl kể từ mốc thời gian --since.

Dùng:
  .venv/bin/python scripts/undo_changes.py --since 2026-12-08T13:00 --dry-run
  .venv/bin/python scripts/undo_changes.py --since 2026-12-08T13:00
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))
from notion_client import Client  # noqa: E402

from changes_log import DEFAULT_CHANGES_LOG  # noqa: E402
from common import TZ, get_logger  # noqa: E402

log = get_logger("undo_changes")


def _parse_ts(raw: str) -> datetime:
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    return dt.astimezone(TZ) if aware else dt.replace(tzinfo=TZ)


def undo_since(
    since_iso: str,
    dry_run: bool = True,
    notion: Any = None,
    log_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Đọc changes.jsonl theo thứ tự ngược thời gian và khôi phục trạng thái Notion trước mốc since_iso."""
    since_dt = _parse_ts(since_iso)
    target = Path(log_path) if log_path is not None else DEFAULT_CHANGES_LOG
    if not target.exists():
        return []

    matched: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("system") != "notion" or not rec.get("ts"):
            continue
        try:
            rec_dt = _parse_ts(str(rec["ts"]))
        except ValueError:
            continue
        if rec_dt >= since_dt:
            matched.append(rec)

    if not dry_run and notion is None and matched:
        token = os.getenv("NOTION_TOKEN", "").strip()
        if not token:
            raise RuntimeError("Thiếu NOTION_TOKEN trong môi trường")
        notion = Client(auth=token)

    actions: list[dict[str, Any]] = []
    for rec in reversed(matched):
        op = rec.get("op")
        target_id = str(rec.get("page_or_ds_id", ""))
        before = rec.get("before") or {}
        if op == "create" and target_id:
            act = {"action": "archive_page", "page_id": target_id, "ts": rec["ts"], "dry_run": dry_run}
            if not dry_run:
                notion.pages.update(page_id=target_id, archived=True)
            actions.append(act)
        elif op == "update" and target_id and before:
            act = {
                "action": "restore_properties",
                "page_id": target_id,
                "properties": before,
                "ts": rec["ts"],
                "dry_run": dry_run,
            }
            if not dry_run:
                notion.pages.update(page_id=target_id, properties=before)
            actions.append(act)
        elif op == "schema_add":
            actions.append({
                "action": "skip_schema_add",
                "data_source_id": target_id,
                "columns": list((rec.get("after") or {}).keys()),
                "note": "Cột Notion chỉ thêm mới, không tự động xóa cột để bảo toàn dữ liệu.",
                "dry_run": dry_run,
            })
    return actions


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hoàn tác các thay đổi Notion kể từ mốc --since")
    ap.add_argument("--since", required=True, help="Mốc thời gian ISO (vd: 2026-12-08T13:00)")
    ap.add_argument("--dry-run", action="store_true", help="Xem trước danh sách thao tác hoàn tác, không gọi API")
    args = ap.parse_args(argv)

    actions = undo_since(args.since, dry_run=args.dry_run)
    prefix = "[DRY-RUN] " if args.dry_run else ""
    if not actions:
        print(f"{prefix}Không có thay đổi Notion nào kể từ {args.since}.")
        return 0
    print(f"{prefix}Tổng cộng {len(actions)} thao tác hoàn tác Notion kể từ {args.since}:")
    for idx, act in enumerate(actions, 1):
        print(f"  {idx}. {json.dumps(act, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
