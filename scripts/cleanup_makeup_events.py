#!/usr/bin/env python3
"""Dọn dẹp sự kiện [Bù] do v2 tạo (extendedProperties.private.created_by == 'msa-v2') kể từ --since.

Dùng:
  .venv/bin/python scripts/cleanup_makeup_events.py --since 2026-12-08T13:00 --dry-run
  .venv/bin/python scripts/cleanup_makeup_events.py --since 2026-12-08T13:00
"""
import argparse
from datetime import datetime
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(__file__))
import common  # noqa: E402
import gcal_auth  # noqa: E402
import gcal_writer as gw  # noqa: E402


def _parse_ts(raw: str) -> datetime:
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    return dt.astimezone(common.TZ) if aware else dt.replace(common.TZ)


def cleanup_since(
    since_iso: str,
    dry_run: bool = True,
    service: Any = None,
    calendar_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê (và xóa khi dry_run=False) CHỈ các sự kiện mang nhãn created_by='msa-v2' kể từ since_iso."""
    cfg = config if config is not None else common.CONFIG
    cal_id = gw._resolve_makeup_calendar_id(calendar_id, cfg)
    since_dt = gw._parse_dt(since_iso)
    svc = service if service is not None else gcal_auth.build_calendar_service()

    resp = (
        svc.events()
        .list(
            calendarId=cal_id,
            privateExtendedProperty="created_by=msa-v2",
            singleEvents=True,
        )
        .execute()
    )
    matched: list[dict[str, Any]] = []
    for ev in (resp or {}).get("items") or []:
        priv = ((ev.get("extendedProperties") or {}).get("private")) or {}
        if priv.get("created_by") != "msa-v2":
            continue
        raw_created = ev.get("created") or ((ev.get("start") or {}).get("dateTime"))
        if not raw_created:
            continue
        ev_dt = gw._parse_dt(raw_created)
        start_dt_raw = (ev.get("start") or {}).get("dateTime")
        start_dt = gw._parse_dt(start_dt_raw) if start_dt_raw else ev_dt
        if ev_dt >= since_dt or start_dt >= since_dt:
            matched.append(ev)

    if not dry_run:
        for ev in matched:
            gw.delete_event(ev["id"], service=svc, calendar_id=cal_id, config=cfg)

    return matched


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Xóa các sự kiện [Bù] có created_by=msa-v2 kể từ --since")
    ap.add_argument("--since", required=True, help="Mốc thời gian ISO (vd: 2026-12-08T13:00)")
    ap.add_argument("--dry-run", action="store_true", help="Xem trước sự kiện sẽ xóa, không gọi API delete")
    args = ap.parse_args(argv)

    cfg = common.CONFIG
    cal_id = str(((cfg.get("makeup") or {}).get("calendar_id")) or "").strip()
    if args.dry_run and not cal_id:
        print("[DRY-RUN] Chưa cấu hình makeup.calendar_id trong config.json -> 0 sự kiện cần xóa.")
        return 0

    matched = cleanup_since(args.since, dry_run=args.dry_run)
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}Tìm thấy {len(matched)} sự kiện [Bù] (created_by=msa-v2) kể từ {args.since}:")
    for idx, ev in enumerate(matched, 1):
        s_txt = ((ev.get("start") or {}).get("dateTime")) or ""
        print(f"  {idx}. id={ev.get('id')} • {s_txt} • {ev.get('summary')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
