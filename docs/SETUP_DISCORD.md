# Hướng dẫn Thiết lập Discord Bot & Server Riêng (SPEC v2 — Phase 1)

Tài liệu này hướng dẫn các bước thiết lập thủ công một lần để kết nối **Management Scheduler Agent** với Discord trên điện thoại và máy Mac.

---

## 1. Tạo Discord Application & Bot
1. Mở [Discord Developer Portal](https://discord.com/developers/applications) và bấm **New Application** (ví dụ đặt tên `Work & Study Manager`).
2. Vào tab **Bot** ở thanh bên trái:
   - Bấm **Reset Token** (hoặc **View Token**) để lấy `DISCORD_BOT_TOKEN` (lưu ngay vào `.env`, không chia sẻ).
   - Tắt **Public Bot** (chỉ mình bạn có quyền mời bot).
   - Ở mục **Privileged Gateway Intents**: **KHÔNG bật** `Message Content Intent`, `Server Members Intent` hay `Presence Intent` ở Phase 1–4. (`Message Content Intent` chỉ bật ở Phase 5 sau khi bạn duyệt bật `#trợ-lý`).

---

## 2. Tạo Server Riêng & 5 Kênh Text
1. Trong ứng dụng Discord, tạo một Server mới chỉ gồm bạn (ví dụ: `Huy Hoàng Scheduler`).
2. Tạo đủ **5 kênh Text** đúng tên như trong `config.json` (`discord.channel_names`):
   - `#nhắc-lịch` (`reminders`)
   - `#hậu-kiểm` (`followup`)
   - `#xếp-bù` (`makeup`)
   - `#chốt-sổ` (`eod`)
   - `#trợ-lý` (`assistant`)

---

## 3. Mời Bot vào Server với Quyền Tối thiểu
1. Quay lại Discord Developer Portal → **OAuth2** → **URL Generator**:
   - **Scopes:** chọn `bot` và `applications.commands`.
   - **Bot Permissions:** chỉ chọn đúng 5 quyền:
     - `View Channels`
     - `Send Messages`
     - `Embed Links`
     - `Read Message History`
     - `Use Application Commands`
2. Mở URL được sinh ra, chọn Server riêng vừa tạo và bấm **Authorize**.

---

## 4. Lấy `DISCORD_OWNER_ID` & `DISCORD_GUILD_ID`
1. Mở Discord **Settings** → **Advanced** → bật **Developer Mode**.
2. Chuột phải vào **avatar tài khoản của bạn** → **Copy User ID** → điền vào `DISCORD_OWNER_ID` trong `.env`.
3. Chuột phải vào **biểu tượng Server riêng** → **Copy Server ID** → điền vào `DISCORD_GUILD_ID` trong `.env`.

---

## 5. Cập nhật `.env` & Nạp dịch vụ `launchd`
Thêm 3 dòng sau vào file `.env` (đảm bảo `chmod 600 .env`):
```dotenv
DISCORD_BOT_TOKEN=<token_bot_cua_ban>
DISCORD_OWNER_ID=<user_id_cua_ban>
DISCORD_GUILD_ID=<server_id_cua_ban>
```

Kiểm tra cấu hình khô và nạp dịch vụ nền `com.huyhoang.discordbot`:
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
.venv/bin/python scripts/discord_bot.py --dry-run

cp launchd/com.huyhoang.discordbot.plist ~/Library/LaunchAgents/com.huyhoang.discordbot.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.huyhoang.discordbot.plist
launchctl print gui/$(id -u)/com.huyhoang.discordbot | head -n 25
```

> **Lưu ý an toàn:** `config.json` hiện vẫn giữ `"channels": {"primary": "ntfy"}`. Chỉ chuyển `"primary": "discord"` sau khi chạy thử theo `docs/LIVE_TEST_phase1.md` đạt yêu cầu.
