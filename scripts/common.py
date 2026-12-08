"""Tiện ích dùng chung: config, .env, state, log, thông báo macOS."""
import base64
import fcntl
import json
import logging
import os
import re
import subprocess
import unicodedata
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
LOGS.mkdir(exist_ok=True)
STATE_FILE = LOGS / "state.json"
load_dotenv(ROOT / ".env")

CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CONFIG["timezone"])
PYTHON = str(ROOT / ".venv" / "bin" / "python")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)


def get_logger(name):
    return logging.getLogger(name)


def now():
    return datetime.now(TZ)


ACTIVE_START = (7, 30)
ACTIVE_END = (23, 30)


def is_active_hours(t: datetime | None = None) -> bool:
    """Kiểm tra thời điểm có nằm trong khung hoạt động 07:30–23:30 (Asia/Ho_Chi_Minh)."""
    dt = t if t is not None else now()
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    local_dt = dt.astimezone(TZ) if aware else dt.replace(tzinfo=TZ)
    return ACTIVE_START <= (local_dt.hour, local_dt.minute) <= ACTIVE_END


# ----------------------------- state -----------------------------
def _default_state():
    return {"notified": {}, "asked": {}, "events": {}, "pending": [], "eod_done": {}, "asks": {}}


@contextmanager
def state_lock():
    lock = open(LOGS / ".state.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def load_state():
    if STATE_FILE.exists():
        try:
            s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            for k, v in _default_state().items():
                s.setdefault(k, v)
            return s
        except json.JSONDecodeError:
            STATE_FILE.rename(LOGS / f"state.corrupt.{int(now().timestamp())}.json")
    return _default_state()


def save_state(s):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ----------------------------- text matching -----------------------------
def normalize(s: str) -> str:
    s = re.sub(r"\[[^\]]*\]", " ", s or "")
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / len(ta | tb)
    return max(SequenceMatcher(None, a, b).ratio(), jac)


def parse_progress_input(raw: str | None) -> tuple[str, str]:
    """Tách chuỗi 'Tiến độ | Việc còn lại' thành (note, next_task)."""
    text = (raw or "").strip()
    if not text:
        return "", ""
    if "|" in text:
        left, right = text.split("|", 1)
        return left.strip(), right.strip()
    return text, ""


def is_event_resolved(st: dict, key: str | None) -> bool:
    """Kiểm tra sự kiện đã được người dùng chốt trạng thái chưa (bỏ qua auto_fallback)."""
    if not key:
        return False
    ev = st.get("events", {}).get(key, {})
    ask = st.get("asks", {}).get(key, {})
    if "resolved" in ev or "resolved" in ask:
        return bool(ev.get("resolved") or ask.get("resolved"))
    return ev.get("status") in ("completed", "overdue")


# ----------------------------- ntfy.sh -----------------------------
NTFY_SERVER = "https://ntfy.sh"


def ntfy_topic() -> str:
    return os.getenv("NTFY_TOPIC", "").strip().strip('"').strip("'")


def _rfc2047(value: str) -> str:
    """Encode HTTP header theo chuẩn RFC 2047 UTF-8 Base64 (1 dòng, tránh lỗi latin-1/Unicode)."""
    clean = " ".join(str(value).splitlines()).strip()
    try:
        clean.encode("ascii")
        return clean
    except UnicodeEncodeError:
        b64 = base64.b64encode(clean.encode("utf-8")).decode("ascii")
        return f"=?utf-8?b?{b64}?="


def _json_sq(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("'", "\\u0027")


def ntfy_publish(
    title: str,
    message: str,
    priority: int | str = 3,
    actions_header: str | None = None,
    tags: list[str] | None = None,
    topic: str | None = None,
) -> dict | None:
    """HTTP POST tới https://ntfy.sh/<NTFY_TOPIC> với header RFC 2047 an toàn."""
    tp = (topic or ntfy_topic()).strip()
    ttl = (title or "").strip()
    msg = (message or "").strip()
    if not tp or not ttl or not msg:
        return None
    headers = {
        "Title": _rfc2047(ttl),
        "Priority": str(priority),
        "Content-Type": "text/plain; charset=utf-8",
    }
    if actions_header:
        headers["Actions"] = _rfc2047(actions_header)
    if tags:
        headers["Tags"] = _rfc2047(",".join(tags))
    try:
        req = urllib.request.Request(
            f"{NTFY_SERVER}/{tp}",
            data=msg[:3800].encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            raw = r.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip().startswith("{") else {"status": r.status}
    except Exception as e:  # noqa
        get_logger("ntfy").warning("ntfy gửi lỗi: %s", e)
        return None


def send_ask_ntfy(key: str, title: str, category: str, minutes: int, dry_run: bool = False) -> dict | None:
    """Lưu metadata của event_key vào logs/state.json rồi gửi thông báo ntfy kèm 3 nút HTTP POST."""
    topic = ntfy_topic()
    clean_title = (title or "").strip()
    if not topic or not clean_title:
        return None
    with state_lock():
        st = load_state()
        prev = st.get("asks", {}).get(key, {})
        st["asks"][key] = {
            "title": clean_title,
            "category": category,
            "minutes": minutes,
            "dry_run": dry_run,
            "resolved": bool(prev.get("resolved", False)),
            "auto_fallback": bool(prev.get("auto_fallback", False)),
            "ts": now().isoformat(),
        }
        save_state(st)
    reply_url = f"{NTFY_SERVER}/{topic}-reply"
    b1 = _json_sq({"action": "completed", "key": key})
    b2 = _json_sq({"action": "partial", "key": key})
    b3 = _json_sq({"action": "overdue", "key": key})
    actions_hdr = (
        f"http, Đã xong, {reply_url}, method=POST, body='{b1}', clear=true; "
        f"http, Xong 1 phần, {reply_url}, method=POST, body='{b2}', clear=true; "
        f"http, Chưa xong - Xếp bù, {reply_url}, method=POST, body='{b3}', clear=true"
    )
    return ntfy_publish(
        title=f"Work & Study Manager • [{category}]",
        message=f"Đã hết giờ cho block:\n{clean_title}\n\nBạn đã hoàn thành chưa?",
        priority=4,
        actions_header=actions_hdr,
        tags=["hourglass_flowing_sand"],
    )


# ----------------------------- macOS UI -----------------------------
def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, message: str, sound: str = "Glass", push: bool = True):
    """Banner macOS + (mặc định) đẩy cùng nội dung qua ntfy."""
    ttl = (title or "").strip()
    msg = (message or "").strip()
    if not ttl or not msg:
        return
    script = f'display notification "{_esc(msg)}" with title "{_esc(ttl)}" sound name "{sound}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=15)
    except Exception as e:  # noqa
        get_logger("notify").warning("notify lỗi: %s", e)
    if push:
        ntfy_publish(ttl, msg, priority=4 if sound == "Basso" else 3)


def ask_task_status(task_title: str) -> str:
    """Hộp thoại 3 nút macOS; bắt chính xác cả gave up:true lẫn returncode != 0 (Esc/đóng)."""
    safe_title = _esc(task_title)
    timeout_sec = int(CONFIG["reminder"]["dialog_timeout_seconds"])
    applescript = (
        f'tell application "System Events"\n'
        f'set d to display dialog "Đã hết giờ cho block:\\n{safe_title}\\n\\nBạn đã hoàn thành chưa?" '
        f'with title "Work & Study Manager" '
        f'buttons {{"Chưa xong - Xếp bù", "Xong 1 phần", "Đã xong"}} '
        f'default button "Đã xong" '
        f'giving up after {timeout_sec}\n'
        f'if gave up of d then\n'
        f'return "gave up:true"\n'
        f'else\n'
        f'return button returned of d\n'
        f'end if\n'
        f'end tell'
    )
    try:
        r = subprocess.run(["osascript", "-e", applescript], capture_output=True, text=True, timeout=timeout_sec + 30)
        if r.returncode != 0:
            return "timeout"
        res = (r.stdout or "").strip()
        if not res or "gave up:true" in res.lower():
            return "timeout"
        if res == "Đã xong":
            return "completed"
        if res == "Xong 1 phần":
            return "partial"
        if res == "Chưa xong - Xếp bù":
            return "overdue"
        return "timeout"
    except subprocess.TimeoutExpired:
        return "timeout"


def ask_text_input(prompt: str, timeout_sec: int = 120) -> str:
    safe_prompt = _esc(prompt).replace("\n", "\\n")
    applescript = (
        f'tell application "System Events"\n'
        f'set d to display dialog "{safe_prompt}" default answer "" '
        f'with title "Work & Study Manager" '
        f'buttons {{"Bỏ qua", "Lưu"}} default button "Lưu" '
        f'giving up after {timeout_sec}\n'
        f'if gave up of d or button returned of d is "Bỏ qua" then\n'
        f'return ""\n'
        f'else\n'
        f'return text returned of d\n'
        f'end if\n'
        f'end tell'
    )
    try:
        r = subprocess.run(["osascript", "-e", applescript], capture_output=True, text=True, timeout=timeout_sec + 15)
        if r.returncode != 0:
            return ""
        out = (r.stdout or "").strip()
        return "" if "gave up:true" in out.lower() else out
    except subprocess.TimeoutExpired:
        return ""


def ask_partial_input(task_title: str) -> str:
    return ask_text_input(
        f"Nhập tiến độ & việc còn lại cho:\n{task_title}\n\nCú pháp gợi ý: Tiến độ | Việc còn lại",
        timeout_sec=120,
    )


def ask_completion_note(task_title: str) -> str:
    return ask_text_input(
        f"Ghi chú tiến độ nhanh cho:\n{task_title}\n(Để trống hoặc bấm Enter để bỏ qua)",
        timeout_sec=90,
    )


def run_complete_task(
    title: str,
    category: str,
    status: str,
    minutes: int | None = None,
    key: str | None = None,
    note: str | None = None,
    next_task: str | None = None,
    auto_fallback: bool = False,
    dry_run: bool = False,
    remaining_minutes: int | None = None,
    deadline: str | None = None,
):
    cmd = [PYTHON, str(ROOT / "scripts" / "complete_task.py"), title, category, status]
    if minutes:
        cmd += ["--minutes", str(minutes)]
    if key:
        cmd += ["--key", key]
    if note and note.strip():
        cmd += ["--note", note.strip()]
    if next_task and next_task.strip():
        cmd += ["--next-task", next_task.strip()]
    if remaining_minutes is not None:
        cmd += ["--remaining-minutes", str(int(remaining_minutes))]
    if deadline and str(deadline).strip():
        cmd += ["--deadline", str(deadline).strip()]
    if auto_fallback:
        cmd += ["--auto-fallback"]
    if dry_run:
        cmd += ["--dry-run"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    get_logger("complete_task").info("rc=%s %s %s", r.returncode, r.stdout.strip()[-300:], r.stderr.strip()[-300:])
    return r.returncode == 0
