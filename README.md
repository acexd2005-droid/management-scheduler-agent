# Management Scheduler Agent (v1.0)

Hệ thống tự động nhắc lịch, hậu kiểm tiến độ công việc ưu tiên cao (`[P1]`) và đối soát cuối ngày chạy nền trên **macOS**, đồng bộ 2 chiều giữa **3 lịch Google Calendar**, **Notion Workspace** (`notion-client` 3.1.0+ chuẩn `data_source_id`) và điện thoại qua **ntfy.sh**.

---

## 1. Kiến trúc hệ thống & Luồng đồng bộ

```mermaid
flowchart LR
    subgraph GCal["Google Calendar (acexd2005@gmail.com)"]
        C1["Odd (Habit)"]
        C2["School"]
        C3["Work space"]
    end

    subgraph Mac["macOS Background Services (launchd)"]
        RS["run_scheduler.py\n(mỗi 15p & 22:45)"]
        RD["reminder_daemon.py"]
        EOD["eod_reconcile.py"]
        NL["ntfy_listener.py\n(KeepAlive stream)"]
        CT["complete_task.py"]
        ST[("logs/state.json\n(fcntl file lock)")]
    end

    subgraph Phone["Điện thoại & macOS UI"]
        MACUI["macOS Banner &\nSystem Events Dialog"]
        NTFY["ntfy.sh/<NTFY_TOPIC>\n(RFC 2047 UTF-8)"]
        REPLY["ntfy.sh/<NTFY_TOPIC>-reply\n(2 nút HTTP POST)"]
    end

    subgraph Notion["Notion (Huy Hoàng's Space)"]
        NS["School (Projects & Tasks)"]
        NW["Workspace (Projects & Tasks)"]
        NH["Habit Tracker"]
    end

    GCal -->|"Secret iCal (.ics) /\ngcalendar CLI"| RD
    GCal -->|"Quét trống 48h"| EOD
    RS --> RD
    RS -->|"Sau 22:45 (1 lần/ngày)"| EOD
    RD -->|"Nhắc trước 30' & 15'"| MACUI
    RD -->|"Nhắc trước 30' & 15'"| NTFY
    RD -->|"Sau [P1] +5p (2 nút)"| MACUI
    RD -->|"Sau [P1] +5p (Actions)"| NTFY
    NTFY -->|"Bấm nút trên ĐT"| REPLY
    REPLY -->|"JSON stream"| NL
    MACUI -->|"Đã xong / Chưa xong"| CT
    NL -->|"Check chưa xử lý"| CT
    CT <--> ST
    RD <--> ST
    EOD <--> ST
    EOD -->|"Báo cáo 22:45 + Slot bù"| NTFY
    CT -->|"Done + Timestamp /\nPending + Dedupe Task"| Notion
```

### Luồng hoạt động chi tiết
1. **Đọc 3 lịch Google Calendar (`scripts/calendar_source.py`):**
   - Quét 3 lịch **`Odd`** (`Habit`), **`School`** (`School`), và **`Work space`** (`Workspace`).
   - Hỗ trợ 2 chế độ: đọc qua **Secret iCal URL** (`CALENDAR_SOURCE=ics`, dùng cho `launchd` chạy ngầm không cần phiên đăng nhập tương tác) hoặc **`gcalendar` CLI** (`CALENDAR_SOURCE=gcalendar`, dùng khi chạy trực tiếp cùng Agent).
2. **Nhắc lịch & Hậu kiểm `[P1]` (`scripts/reminder_daemon.py`):**
   - **Trước giờ bắt đầu 30 phút & 15 phút:** Bắn banner macOS kèm âm báo và đẩy thông báo đồng thời ra điện thoại qua `https://ntfy.sh/<NTFY_TOPIC>` (mã hóa header `Title` chuẩn RFC 2047 UTF-8 Base64).
   - **Sau khi sự kiện có tag `[P1]` kết thúc 5 phút:**
     - Lưu metadata (`title`, `category`, `minutes`) theo `event_key` vào nhánh `asks` trong `logs/state.json`.
     - Đẩy ngay thẻ thông báo có **2 nút tương tác** (`Đã xong` / `Chưa xong - Xếp bù`) lên điện thoại qua header `Actions` của `ntfy.sh`, đồng thời bật hộp thoại 2 nút trên macOS (`System Events`, tự đóng sau `60s`).
     - Có cơ chế **chống ghi đè trạng thái**: nếu người dùng đã bấm nút trên điện thoại trong lúc hộp thoại trên Mac đang đếm ngược 60s, kết quả timeout trên Mac sẽ tự động bỏ qua. Nếu cả hai nơi chưa phản hồi, sự kiện chuyển sang `pending_check` để rà lại lúc `22:45`.
3. **Phản hồi 2 chiều từ điện thoại (`scripts/ntfy_listener.py`):**
   - Giữ kết nối HTTP streaming liên tục tới `https://ntfy.sh/<NTFY_TOPIC>-reply/json` (lưu con trỏ `ntfy_last_id`, tự động reconnect với exponential backoff `2s → 60s` khi mất mạng hoặc máy thức dậy).
   - Khi nhận JSON `{"action": "completed"|"overdue", "key": "<event_key>"}`, kiểm tra nếu `event_key` chưa xử lý thì gọi `complete_task.py`, cập nhật `state.json` và đẩy ngay 1 thông báo xác nhận ngắn ngược lại điện thoại.
4. **Cập nhật Notion & Chống trùng lặp (`scripts/complete_task.py`):**
   - **`completed`:** Tìm dòng khớp mờ (`similarity >= 0.55`) trong `School_Tasks` / `Workspace_Tasks` để chuyển `Status = Done` và ghi `Completed on` (hoặc tick checkbox ngày hôm nay trong `Habit_Tracker`; nếu không khớp cột nào thì ghi log `to_do` đã tick vào trang tương ứng).
   - **`overdue`:** Ghi mục `to_do` kèm số phút thiếu dưới tiêu đề `Pending / Cần xếp lịch bù`. Riêng `School` và `Workspace`, truy vấn kiểm tra trùng lặp (**dedupe** `similarity >= 0.85` trên các Task chưa `Done` có tiền tố `[Quá hạn - Cần xếp bù]`): nếu đã có thì chỉ cập nhật `Due = hôm nay` & `Priority = High`; chưa có mới tạo page mới.
5. **Đối soát cuối ngày lúc `22:45` (`scripts/eod_reconcile.py`):**
   - Rà soát các mục `pending_check` & `overdue`, quét khoảng trống khả dụng trong **48h tới** (khung `08:00–22:00`, chừa đệm `10 phút`, tự động tránh các ca dạy tiếng Anh cố định `[P3]` và lịch đá bóng tối Thứ 6 `21:00–23:00`).
   - Xuất báo cáo Markdown ra `logs/eod_report_<YYYY-MM-DD>.md` và đẩy bản tóm tắt + gợi ý giờ bù ra điện thoại qua `ntfy.sh`. *(Tuyệt đối chỉ gợi ý, không tự ý ghi/sửa/xóa Google Calendar).*

---

## 2. Danh sách dịch vụ nền `launchd`

| Dịch vụ (`Label`) | File cấu hình `plist` | Chu kỳ / Chế độ chạy | Kịch bản thực thi | File Log |
| :--- | :--- | :--- | :--- | :--- |
| `com.huyhoang.workstudy` | `~/Library/LaunchAgents/com.huyhoang.workstudy.plist` | Mỗi `900s` (15 phút) + mốc `22:45` hằng ngày (`RunAtLoad`) | `scripts/run_scheduler.py` (`reminder_daemon.py` + `eod_reconcile.py`) | `logs/scheduler.log` |
| `com.huyhoang.ntfylistener` | `~/Library/LaunchAgents/com.huyhoang.ntfylistener.plist` | Luôn bật 24/7 (`KeepAlive = true`, `ThrottleInterval = 10`) | `scripts/ntfy_listener.py` (streaming `<NTFY_TOPIC>-reply/json`) | `logs/ntfy_listener.log` |
| `com.huyhoang.discordbot` *(v2)* | `launchd/com.huyhoang.discordbot.plist` → `~/Library/LaunchAgents/` | Luôn bật 24/7 (`KeepAlive = true`, `ThrottleInterval = 10`) | `scripts/discord_bot.py` (poll SQLite `outbox` 5s/lần, persistent 3 nút hậu kiểm `[P1]`, fallback `ntfy` khi offline > 180s) | `logs/discord_bot.log` |

---

## 3. Cấu trúc thư mục

```text
Management scheduler Agent /
├── config.json                  # Page ID Notion, Data Source ID, Calendar ID, khung giờ cố định
├── .env                         # Biến bí mật (chmod 600): NOTION_TOKEN, ICS_URL_*, NTFY_TOPIC
├── GEMINI.md                    # Quy tắc vận hành cho Agent ("xong [việc]", "check-in cuối ngày")
├── PROJECT_MEMORY.md            # Bộ nhớ trạng thái hệ thống & Roadmap v2 (đồng bộ NotebookLM)
├── README.md                    # Tài liệu kiến trúc & vận hành dự án (v1.0)
├── requirements.txt             # Phiên bản thư viện Python được ghim (discord.py, notion-client, ...)
├── launchd/
│   └── com.huyhoang.discordbot.plist # Mẫu dịch vụ launchd cho Discord Bot (v2)
├── scripts/
│   ├── common.py                # State lock, fuzzy match, macOS dialog/banner, ntfy RFC 2047
│   ├── store.py                 # SQLite store (data/agent.db: outbox, heartbeat, component_map)
│   ├── actions.py               # Lớp nghiệp vụ hậu kiểm dùng chung (Discord / ntfy / Mac)
│   ├── discord_bot.py           # Daemon Discord Bot (outbox loop 5s, heartbeat 30s, --dry-run)
│   ├── discord_views.py         # Persistent Dynamic Button & Modal hậu kiểm [P1] (4 ô Xong 1 phần)
│   ├── eod_discord.py           # Bảng điều khiển Chốt sổ 22:45 theo Thread & chốt hàng loạt 2 bước
│   ├── migrate_notion_schema.py # Migration idempotent thêm 6 cột v2 vào Tasks DB (--dry-run)
│   ├── gcal_auth.py             # OAuth Desktop 1 lần cho Google Calendar (scope calendar.events)
│   ├── gcal_writer.py           # Ghi/xóa/FreeBusy sự kiện [Bù] (gắn nhãn created_by=msa-v2)
│   ├── cleanup_makeup_events.py # Xóa sự kiện [Bù] do v2 tạo kể từ --since (--dry-run)
│   ├── makeup/
│   │   ├── subtask.py           # parse_minutes, resolve_deadline & tạo task con [Tiếp tục] có cấu trúc
│   │   ├── scoring.py           # Điểm ưu tiên hàng đợi bù (exam_urgency, priority, overdue, length)
│   │   ├── slots.py             # Tìm khoảng trống & chia khối đề xuất khung giờ bù
│   │   └── engine.py            # Đặt lịch [Bù] có rollback, hủy lịch, khép vòng hậu kiểm & escalation >=3 lần
│   ├── llm/
│   │   ├── prompts.py           # Prompt few-shot & lọc tối thiểu hóa dữ liệu (<=30 task, ẩn ID/token/body)
│   │   ├── schema.py            # Kiểm tra JSON đầu ra của LLM bằng Pydantic
│   │   ├── client.py            # Client Gemini / Anthropic REST API (timeout 20s)
│   │   └── assistant.py         # Hội thoại tiếng Việt ở #trợ-lý (luôn yêu cầu bấm xác nhận trước khi ghi)
│   ├── channels/                # Bộ điều phối kênh (discord_outbox + fallback/mirror ntfy)
│   ├── rollback.sh              # Công cụ rollback toàn cục về tag + khôi phục plist/config
│   ├── undo_changes.py          # Hoàn tác thay đổi Notion từ logs/changes.jsonl (--since)
│   ├── precommit_check.sh       # Git pre-commit hook chặn lộ token/bí mật/PII
│   ├── calendar_source.py       # Bộ đọc 3 lịch Google (iCal .ics & gcalendar CLI)
│   ├── complete_task.py         # Ghi nhận completed / overdue lên Notion (có dedupe)
│   ├── reminder_daemon.py       # Nhắc trước 30'/15' & hỏi trạng thái sau [P1] +5p
│   ├── ntfy_listener.py         # Daemon lắng nghe nút bấm phản hồi từ điện thoại
│   ├── eod_reconcile.py         # Đối soát 22:45 & gợi ý khung giờ bù 48h tới
│   ├── run_scheduler.py         # Điểm vào điều phối cho launchd com.huyhoang.workstudy
│   ├── set_token.py             # Công cụ cập nhật/kiểm tra NOTION_TOKEN ẩn qua getpass
│   └── test_dedupe.py           # Kiểm thử đơn vị logic chống trùng Task quá hạn
└── logs/
    ├── scheduler.log            # Log của reminder_daemon & eod_reconcile
    ├── ntfy_listener.log        # Log kết nối streaming & phản hồi từ điện thoại
    ├── state.json               # Trạng thái đã nhắc, đã hỏi, pending & con trỏ ntfy_last_id
    ├── completions.jsonl        # Lịch sử hoàn thành / trễ hạn dạng JSON Lines
    └── eod_report_YYYY-MM-DD.md # Báo cáo đối soát cuối ngày
```

---

## 4. Các lệnh vận hành & Kiểm tra cơ bản

> Chạy các lệnh từ thư mục gốc của dự án:
> `cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "`

### Đánh dấu công việc thủ công & Đối soát
```bash
# Đánh dấu hoàn thành công việc (School | Workspace | Habit)
.venv/bin/python scripts/complete_task.py "Ôn lý thuyết INT14135" School completed

# Ghi nhận quá hạn / cần xếp bù (mặc định 60 phút, có thể truyền --minutes)
.venv/bin/python scripts/complete_task.py "Thi thử ATBMHTTT #1" School overdue --minutes 90

# Chạy thử chế độ an toàn (không ghi lên Notion hay state.json)
.venv/bin/python scripts/complete_task.py "Thi thử ATBMHTTT #1" School overdue --dry-run

# Chạy đối soát cuối ngày thủ công (không bật popup hộp thoại)
.venv/bin/python scripts/eod_reconcile.py --no-dialog --force
```

### Bảo mật & Làm mới `NOTION_TOKEN`
```bash
# Kiểm tra kết nối Notion API hiện tại (không in token ra màn hình)
.venv/bin/python scripts/set_token.py --verify

# Nhập NOTION_TOKEN mới ẩn trên Terminal (giữ nguyên ICS_URL_*, NTFY_TOPIC & đặt lại chmod 600)
.venv/bin/python scripts/set_token.py
```

### Theo dõi Log & Quản lý dịch vụ `launchd`
```bash
# Xem log trực tiếp của cả 2 dịch vụ nền
tail -f logs/scheduler.log logs/ntfy_listener.log

# Kiểm tra trạng thái hoạt động của 2 dịch vụ
launchctl print gui/$(id -u)/com.huyhoang.workstudy | head -n 30
launchctl print gui/$(id -u)/com.huyhoang.ntfylistener | head -n 30

# Khởi động lại dịch vụ ngay lập tức
launchctl kickstart -k gui/$(id -u)/com.huyhoang.workstudy
launchctl kickstart -k gui/$(id -u)/com.huyhoang.ntfylistener

# Tạm dừng (gỡ nạp) dịch vụ khi cần bảo trì
launchctl bootout gui/$(id -u)/com.huyhoang.workstudy
launchctl bootout gui/$(id -u)/com.huyhoang.ntfylistener

# Nạp lại dịch vụ
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.huyhoang.workstudy.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.huyhoang.ntfylistener.plist
```

---

## 5. Roadmap v2 (Kế hoạch nâng cấp tiếp theo)
- **Popup nhập ghi chú tiến độ sau khi chọn `Đã xong`:**
  - Mở hộp thoại nhập nhanh ghi chú kết quả thực tế vừa làm được, kèm lựa chọn trạng thái **đã xong hoàn toàn** hay **mới xong một phần**.
  - Tự động lưu nhật ký tiến độ vào trang/task trên Notion và sinh gợi ý hoặc tạo bước công việc kế tiếp (Next Step) trên Notion / Google Calendar.
- **Xác nhận 1-chạm để lên lịch bù trên Google Calendar:**
  - Cho phép xác nhận trực tiếp khung giờ bù từ gợi ý lúc `22:45` để tự động tạo sự kiện `[Bù]` lên Google Calendar.
