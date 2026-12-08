#!/usr/bin/env bash
# Git pre-commit safety check: chặn commit file nhạy cảm, token, URL iCal thật, email @gmail.com mới, SĐT VN.
set -euo pipefail

/usr/bin/python3 - <<'PY'
import re
import subprocess
import sys

def git_out(*args: str) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
    return r.stdout

staged_files = [f.strip() for f in git_out("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines() if f.strip()]
if not staged_files:
    sys.exit(0)

FORBIDDEN_PATH_PATTERNS = [
    (re.compile(r"(^|/)\.env($|\.(?!example$))", re.IGNORECASE), "File .env* bí mật"),
    (re.compile(r"^secrets/", re.IGNORECASE), "Thư mục secrets/"),
    (re.compile(r"^backups/", re.IGNORECASE), "Thư mục backups/"),
    (re.compile(r"^logs/", re.IGNORECASE), "Thư mục logs/"),
    (re.compile(r"^data/", re.IGNORECASE), "Thư mục data/"),
    (re.compile(r"\.(db|sqlite|sqlite3)$", re.IGNORECASE), "File cơ sở dữ liệu *.db"),
    (re.compile(r"\.jsonl$", re.IGNORECASE), "File nhật ký *.jsonl"),
    (re.compile(r"\.(jpg|jpeg|png|gif|webp|bmp|heic|pdf)$", re.IGNORECASE), "File ảnh / PDF cá nhân"),
]

violations = []
for path in staged_files:
    for rx, reason in FORBIDDEN_PATH_PATTERNS:
        if rx.search(path):
            violations.append(f"[PATH] {path}: {reason}")

CONTENT_PATTERNS = [
    (re.compile(r"\b" + "ntn_" + r"(?!your_)[A-Za-z0-9_]{8,}"), "Notion token (ntn_)"),
    (re.compile(r"\b" + "secret_" + r"(?!your_)[A-Za-z0-9]{16,}"), "Notion legacy secret_"),
    (re.compile(r"\b" + "xox" + r"[baprs]-[A-Za-z0-9-]{10,}"), "Slack xox token"),
    (re.compile(r"[\w-]{24}\.[\w-]{6}\.[\w-]{27,}"), "Discord Bot token"),
    (re.compile(r"private-[0-9a-fA-F]{10,}"), "Google Calendar private iCal key"),
    (re.compile(r"calendar\.google\.com/calendar/ical/(?!\.\.\./basic\.ics)[^\"'\s`]+"), "Google Calendar iCal URL không phải placeholder"),
    (re.compile(r"\b" + "AIza" + r"[0-9A-Za-z_-]{20,}"), "Google API key (AIza)"),
    (re.compile(r"\b" + "sk-ant-" + r"[A-Za-z0-9_-]{10,}"), "Anthropic API key (sk-ant-)"),
    (re.compile(r"[A-Za-z0-9._%+-]+@" + r"gmail\.com\b", re.IGNORECASE), "Email @gmail.com mới"),
    (re.compile(r"(?<![0-9A-Za-z])(\+84|0)(3[2-9]|5[2689]|7[06-9]|8[1-9]|9[0-9])[0-9]{7}\b"), "Số điện thoại VN"),
]

diff_text = git_out("diff", "--cached", "-U0")
cur_file = "<unknown>"
for raw_line in diff_text.splitlines():
    if raw_line.startswith("+++ b/"):
        cur_file = raw_line[6:]
        continue
    if not raw_line.startswith("+") or raw_line.startswith("+++"):
        continue
    added = raw_line[1:]
    for rx, label in CONTENT_PATTERNS:
        if rx.search(added):
            snippet = added.strip()[:80]
            violations.append(f"[CONTENT] {cur_file}: phát hiện {label} -> {snippet!r}")

if violations:
    sys.stderr.write("❌ PRE-COMMIT SAFETY CHECK FAILED:\n")
    for v in violations:
        sys.stderr.write(f"  - {v}\n")
    sys.exit(1)

sys.exit(0)
PY
