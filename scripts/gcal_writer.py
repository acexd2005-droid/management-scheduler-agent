"""Ghi / xóa / kiểm tra trống sự kiện [Bù] trên Google Calendar (luôn gắn created_by='msa-v2')."""
from datetime import datetime
from typing import Any

import common
import gcal_auth
from makeup.slots import fixed_block_intervals

log = common.get_logger("gcal_writer")


class SlotTakenError(RuntimeError):
    """Khung giờ đã có sự kiện chen vào khi kiểm tra lại trước lúc tạo."""


def _parse_dt(raw: str) -> datetime:
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    return dt.astimezone(common.TZ) if aware else dt.replace(tzinfo=common.TZ)


def _all_calendar_ids(config: dict[str, Any] | None = None) -> list[str]:
    cfg = config if config is not None else common.CONFIG
    ids: list[str] = []
    for cinfo in (cfg.get("calendars") or {}).values():
        cid = str((cinfo or {}).get("id") or "").strip()
        if cid and cid not in ids:
            ids.append(cid)
    mk_cid = str(((cfg.get("makeup") or {}).get("calendar_id")) or "").strip()
    if mk_cid and mk_cid not in ids:
        ids.append(mk_cid)
    return ids


def _resolve_makeup_calendar_id(calendar_id: str | None = None, config: dict[str, Any] | None = None) -> str:
    if calendar_id and str(calendar_id).strip():
        return str(calendar_id).strip()
    cfg = config if config is not None else common.CONFIG
    cid = str(((cfg.get("makeup") or {}).get("calendar_id")) or "").strip()
    if not cid:
        raise RuntimeError("Chưa cấu hình makeup.calendar_id trong config.json")
    return cid


def is_slot_free(
    start: datetime,
    end: datetime,
    service: Any = None,
    calendar_ids: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Kiểm tra khung [start, end) có hoàn toàn trống trên mọi lịch trong config + fixed_blocks hay không."""
    cfg = config if config is not None else common.CONFIG
    for fs, fe, _ in fixed_block_intervals(start, end, config=cfg):
        if fs < end and fe > start:
            return False

    svc = service if service is not None else gcal_auth.build_calendar_service()
    cids = calendar_ids if calendar_ids is not None else _all_calendar_ids(cfg)
    if not cids:
        return True

    fb = (
        svc.freebusy()
        .query(
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [{"id": cid} for cid in cids],
            }
        )
        .execute()
    )
    cal_map = (fb or {}).get("calendars") or {}
    for cdata in cal_map.values():
        spans = cdata if isinstance(cdata, list) else ((cdata or {}).get("busy") or [])
        for span in spans:
            bs = _parse_dt(span["start"])
            be = _parse_dt(span["end"])
            if bs < end and be > start:
                return False
    return True


def create_event(
    slot: tuple[datetime, datetime],
    title: str,
    description: str = "",
    private_props: dict[str, Any] | None = None,
    service: Any = None,
    calendar_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Kiểm tra lại FreeBusy rồi tạo sự kiện [Bù] trên lịch Bù với extendedProperties.private.created_by='msa-v2'."""
    cfg = config if config is not None else common.CONFIG
    cal_id = _resolve_makeup_calendar_id(calendar_id, cfg)
    svc = service if service is not None else gcal_auth.build_calendar_service()
    start, end = slot

    if not is_slot_free(start, end, service=svc, config=cfg):
        raise SlotTakenError(f"Khung giờ {start:%d/%m %H:%M}–{end:%H:%M} không còn trống.")

    priv = {str(k): str(v) for k, v in (private_props or {}).items() if v is not None}
    priv["created_by"] = "msa-v2"

    body = {
        "summary": title,
        "description": description,
        "start": {"dateTime": start.isoformat(), "timeZone": cfg.get("timezone", "Asia/Ho_Chi_Minh")},
        "end": {"dateTime": end.isoformat(), "timeZone": cfg.get("timezone", "Asia/Ho_Chi_Minh")},
        "extendedProperties": {"private": priv},
    }
    created = svc.events().insert(calendarId=cal_id, body=body).execute()
    return created


def delete_event(
    event_id: str,
    service: Any = None,
    calendar_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    if not event_id:
        return False
    cfg = config if config is not None else common.CONFIG
    cal_id = _resolve_makeup_calendar_id(calendar_id, cfg)
    svc = service if service is not None else gcal_auth.build_calendar_service()
    svc.events().delete(calendarId=cal_id, eventId=event_id).execute()
    return True


def get_event(
    event_id: str,
    service: Any = None,
    calendar_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not event_id:
        return None
    cfg = config if config is not None else common.CONFIG
    cal_id = _resolve_makeup_calendar_id(calendar_id, cfg)
    svc = service if service is not None else gcal_auth.build_calendar_service()
    return svc.events().get(calendarId=cal_id, eventId=event_id).execute()
