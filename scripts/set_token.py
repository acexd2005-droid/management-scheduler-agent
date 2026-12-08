#!/usr/bin/env python3
"""Cập nhật NOTION_TOKEN trong .env mà không lộ token (nhập ẩn bằng getpass, không in, không log).

Chạy trong Terminal của bạn:
    cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
    .venv/bin/python scripts/set_token.py            # dán token mới (ẩn)
    .venv/bin/python scripts/set_token.py --verify   # chỉ kiểm tra token hiện tại
"""
import getpass
import os
import stat
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def verify(token):
    from notion_client import Client
    me = Client(auth=token).users.me()
    bot = me.get("bot", {})
    print(f"✅ Token hợp lệ — bot '{me.get('name')}', workspace '{bot.get('workspace_name')}'")


def main():
    if "--verify" in sys.argv:
        from dotenv import dotenv_values
        verify(dotenv_values(ENV).get("NOTION_TOKEN", ""))
        return
    token = getpass.getpass("Dán NOTION_TOKEN mới (không hiển thị): ").strip().strip('"').strip("'")
    if not token.startswith(("ntn_", "secret_")) or len(token) < 30:
        sys.exit("❌ Token không đúng định dạng (phải bắt đầu bằng ntn_ ...). Không ghi gì.")
    verify(token)  # kiểm tra trước, token sai thì không ghi đè
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    out, done = [], False
    for ln in lines:
        if ln.startswith("NOTION_TOKEN="):
            out.append(f"NOTION_TOKEN={token}")
            done = True
        else:
            out.append(ln)
    if not done:
        out.insert(0, f"NOTION_TOKEN={token}")
    ENV.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(ENV, stat.S_IRUSR | stat.S_IWUSR)  # 600
    print("✅ Đã ghi .env (giữ nguyên ICS_URL_*), chmod 600.")


if __name__ == "__main__":
    main()
