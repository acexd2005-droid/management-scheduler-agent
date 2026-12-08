#!/usr/bin/env python3
"""Xác thực OAuth Desktop một lần cho Google Calendar API (scope tối thiểu calendar.events)."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, os.path.dirname(__file__))
import common  # noqa: E402

log = common.get_logger("gcal_auth")
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def resolve_client_file(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    raw = os.getenv("GOOGLE_CLIENT_FILE", "secrets/google_client.json").strip()
    p = Path(raw)
    return p if p.is_absolute() else (common.ROOT / p)


def resolve_token_file(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    raw = os.getenv("GOOGLE_TOKEN_FILE", "secrets/google_token.json").strip()
    p = Path(raw)
    return p if p.is_absolute() else (common.ROOT / p)


def load_credentials(token_file: Path | str | None = None):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    tfile = resolve_token_file(token_file)
    if not tfile.exists():
        raise FileNotFoundError(f"Chưa có file token Google OAuth tại {tfile} (chạy scripts/gcal_auth.py trước).")
    creds = Credentials.from_authorized_user_file(str(tfile), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tfile.parent.mkdir(parents=True, exist_ok=True)
        tfile.write_text(creds.to_json(), encoding="utf-8")
        os.chmod(tfile, 0o600)
    return creds


def build_calendar_service(token_file: Path | str | None = None):
    from googleapiclient.discovery import build

    creds = load_credentials(token_file=token_file)
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def run_oauth_flow(client_file: Path | str | None = None, token_file: Path | str | None = None) -> Path:
    from google_auth_oauthlib.flow import InstalledAppFlow

    cfile = resolve_client_file(client_file)
    tfile = resolve_token_file(token_file)
    if not cfile.exists():
        raise FileNotFoundError(
            f"Không tìm thấy client JSON tại {cfile}. Xem docs/SETUP_GOOGLE.md để tải OAuth Desktop Client."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(cfile), SCOPES)
    creds = flow.run_local_server(port=0)
    tfile.parent.mkdir(parents=True, exist_ok=True)
    tfile.write_text(creds.to_json(), encoding="utf-8")
    os.chmod(tfile, 0o600)
    return tfile


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Chạy OAuth Desktop cho Google Calendar (scope calendar.events)")
    ap.add_argument("--dry-run", action="store_true", help="Kiểm tra sự tồn tại của file client/token, không mở trình duyệt")
    args = ap.parse_args(argv)

    cfile = resolve_client_file()
    tfile = resolve_token_file()
    if args.dry_run:
        print(
            f"[DRY-RUN] gcal_auth: scopes={SCOPES}, client_exists={cfile.exists()}, token_exists={tfile.exists()}"
        )
        return 0

    saved = run_oauth_flow(cfile, tfile)
    print(f"✅ Đã lưu token Google Calendar (chmod 600) tại: {saved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
