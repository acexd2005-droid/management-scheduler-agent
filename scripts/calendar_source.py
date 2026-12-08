"""Đọc sự kiện từ 3 lịch Google. Backend: ics (daemon) hoặc gcalendar CLI (phiên Agent)."""
import json
import os
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from common import CONFIG, TZ, get_logger

log = get_logger("calendar")


@dataclass
class Event:
    key: str
    cal: str
    category: str
    title: str
    start: datetime
    end: datetime
    makeup_page_id: str | None = None
    gcal_event_id: str | None = None

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def _is_aware(dt: datetime) -> bool:
    return dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None


def _to_dt(v) -> datetime | None:
    """Chuẩn hóa datetime (UTC / tz khác / naive / ISO) sang Asia/Ho_Chi_Minh (+07:00).
    Trả về None với sự kiện cả ngày (All-day / chỉ có date không có giờ cụ thể).
    """
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        if not s or ("T" not in s and " " not in s) or ":" not in s:
            return None  # YYYY-MM-DD -> all-day
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        v = datetime.fromisoformat(s)
    if isinstance(v, datetime):
        return v.astimezone(TZ) if _is_aware(v) else v.replace(tzinfo=TZ)
    if isinstance(v, date):
        return None  # all-day (date) -> bỏ qua
    return None


def _is_all_day_ics(ev) -> bool:
    dts = ev.get("DTSTART")
    if dts is None:
        return True
    if str(dts.params.get("VALUE", "")).upper() == "DATE" or not isinstance(dts.dt, datetime):
        return True
    dte = ev.get("DTEND")
    if dte is not None and (str(dte.params.get("VALUE", "")).upper() == "DATE" or not isinstance(dte.dt, datetime)):
        return True
    if str(ev.get("X-MICROSOFT-CDO-ALLDAYEVENT", "")).upper() == "TRUE":
        return True
    return False


def _parse_ics_bytes(data: bytes, start: datetime, end: datetime):
    import icalendar
    import recurring_ical_events

    start = _to_dt(start)
    end = _to_dt(end)
    cal = icalendar.Calendar.from_ical(data)
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        if _is_all_day_ics(ev):
            continue
        s = _to_dt(ev.get("DTSTART").dt)
        if not s:
            continue
        if ev.get("DTEND") is not None:
            e = _to_dt(ev.get("DTEND").dt)
        elif ev.get("DURATION") is not None and isinstance(ev.get("DURATION").dt, timedelta):
            e = _to_dt(s + ev.get("DURATION").dt)
        else:
            e = s + timedelta(hours=1)
        if not e or e <= s:
            continue
        out.append((str(ev.get("UID", "")), str(ev.get("SUMMARY", "")).strip(), s, e))
    return out


def _fetch_ics(url, start, end):
    req = urllib.request.Request(url, headers={"User-Agent": "work-study-manager"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return _parse_ics_bytes(data, start, end)


def _parse_gcal_items(items: list[dict]):
    out = []
    for ev in items:
        if str(ev.get("status", "")).lower() == "cancelled" or ev.get("allDay"):
            continue
        start_obj = ev.get("start") or {}
        end_obj = ev.get("end") or {}
        if isinstance(start_obj, dict):
            if start_obj.get("date") or not start_obj.get("dateTime"):
                continue  # sự kiện cả ngày
            s_raw = start_obj.get("dateTime")
        else:
            s_raw = start_obj
        if isinstance(end_obj, dict):
            if end_obj.get("date") or not end_obj.get("dateTime"):
                continue  # sự kiện cả ngày
            e_raw = end_obj.get("dateTime")
        else:
            e_raw = end_obj
        s, e = _to_dt(s_raw), _to_dt(e_raw)
        if not s or not e or e <= s:
            continue
        out.append((str(ev.get("id", "")), str(ev.get("summary", "")).strip(), s, e))
    return out


def _fetch_gcal(cal_id, start, end):
    exe = shutil.which("gcalendar")
    if not exe:
        raise RuntimeError("không tìm thấy lệnh gcalendar (chỉ có trong phiên Agent)")
    start, end = _to_dt(start), _to_dt(end)
    r = subprocess.run(
        [exe, "readonly", "events", "--cal", cal_id, "--start", start.isoformat(), "--end", end.isoformat(),
         "--max", "250", "--json"],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-300:] or "gcalendar lỗi")
    return _parse_gcal_items(json.loads(r.stdout or "[]"))


def get_events(start: datetime, end: datetime, source: str | None = None):
    start, end = _to_dt(start), _to_dt(end)
    source = source or os.getenv("CALENDAR_SOURCE", "ics")
    events, errors = [], []
    for name, c in CONFIG["calendars"].items():
        try:
            if source == "gcalendar":
                raw = _fetch_gcal(c["id"], start, end)
            else:
                url = os.getenv(c["ics_env"], "").strip()
                if not url:
                    raise RuntimeError(f"chưa cấu hình {c['ics_env']} trong .env")
                raw = _fetch_ics(url, start, end)
            for uid, title, s, e in raw:
                s, e = _to_dt(s), _to_dt(e)
                if not s or not e or e <= start or s >= end:
                    continue
                events.append(Event(f"{name}|{uid}|{s.isoformat()}", name, c["category"], title, s, e))
        except Exception as ex:  # noqa
            errors.append(f"{name}: {ex}")
            log.warning("Lịch '%s' lỗi: %s", name, ex)
    events.sort(key=lambda x: x.start)
    return events, errors
