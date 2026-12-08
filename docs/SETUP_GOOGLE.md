# Hướng dẫn Thiết lập Google Calendar API & Lịch "Bù" (SPEC v2 — Phase 3)

Tài liệu này hướng dẫn cấp quyền OAuth Desktop tối thiểu (`calendar.events`) và tạo lịch riêng **"Bù"** để Agent đặt sự kiện `[Bù]` sau khi bạn bấm nút xác nhận trên Discord.

---

## 1. Tạo OAuth Desktop Client trên Google Cloud Console
1. Mở [Google Cloud Console](https://console.cloud.google.com/) → tạo hoặc chọn Project cá nhân.
2. Vào **APIs & Services** → **Library** → tìm **Google Calendar API** → bấm **Enable**.
3. Vào **APIs & Services** → **OAuth consent screen**:
   - Chọn **External** (Testing mode) và thêm tài khoản Google của bạn vào danh sách **Test users**.
   - Scope duy nhất: `https://www.googleapis.com/auth/calendar.events`.
4. Vào **APIs & Services** → **Credentials** → **Create Credentials** → **OAuth client ID**:
   - Application type: **Desktop app**.
   - Tải file JSON về và lưu vào:
     `secrets/google_client.json` (thư mục `secrets/` đã được `.gitignore`, đặt `chmod 600 secrets/google_client.json`).

---

## 2. Chạy xác thực OAuth một lần trên máy Mac
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
mkdir -p secrets && chmod 700 secrets
.venv/bin/python scripts/gcal_auth.py --dry-run
.venv/bin/python scripts/gcal_auth.py
```
Sau khi đăng nhập trên trình duyệt, file `secrets/google_token.json` (`chmod 600`) sẽ được tạo tự động.

---

## 3. Tạo Lịch riêng "Bù" trên Google Calendar
1. Mở Google Calendar trên trình duyệt → cột trái **Other calendars (+)** → **Create new calendar** → đặt tên **`Bù`**.
2. Vào **Settings and sharing** của lịch `Bù`:
   - Copy **Calendar ID** (dạng `...@group.calendar.google.com`) điền vào `makeup.calendar_id` trong `config.json` (hoặc giữ qua biến môi trường nếu không muốn commit ID lịch mới vào repo public — xem mục D3).
   - Copy **Secret address in iCal format** thêm vào `.env` (`ICS_URL_MAKEUP=...`) nếu muốn daemon nền đọc qua iCal.
