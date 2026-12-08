#!/usr/bin/env python3
"""Điểm vào duy nhất cho launchd: chạy reminder mỗi lần, chạy EOD một lần/ngày sau 22:45."""
import argparse
import os
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
from common import CONFIG, PYTHON, ROOT, TZ, get_logger, is_active_hours, load_state, now  # noqa: E402

log = get_logger("scheduler")


def _local_now(now_arg: str | None = None) -> datetime:
    if not now_arg:
        return now().astimezone(TZ)
    s = now_arg.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    return dt.astimezone(TZ) if aware else dt.replace(tzinfo=TZ)


def run(script, extra_args=None):
    log.info("→ %s", script)
    cmd = [PYTHON, str(ROOT / "scripts" / script)] + (extra_args or [])
    r = subprocess.run(cmd, timeout=600)
    log.info("← %s rc=%s", script, r.returncode)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", help="giả lập thời điểm hiện tại (ISO)")
    ap.add_argument("--dry-run", action="store_true", help="chạy thử không ghi state/Notion/thông báo")
    a = ap.parse_args(argv)

    t = _local_now(a.now)
    if not is_active_hours(t):
        log.info("Ngoài khung giờ hoạt động 07:30–23:30 (%s), thoát sớm.", t.strftime("%H:%M"))
        return 0

    extra = ["--now", t.isoformat()] if a.now else []
    if a.dry_run:
        extra.append("--dry-run")
    run("reminder_daemon.py", extra)
    h, m = map(int, CONFIG["eod"]["time"].split(":"))
    after_eod = (t.hour, t.minute) >= (h, m)
    if after_eod and t.date().isoformat() not in load_state()["eod_done"]:
        run("eod_reconcile.py", extra)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
