# SPEC v2 — Discord Bot + Xếp bù khép kín + Sub-schedule

> **Dự án:** Management Scheduler Agent (repo `acexd2005-droid/management-scheduler-agent`, nền v1.4)
> **Người dùng:** Hoàng Tiến Huy (owner duy nhất)
> **Tác giả spec:** Claude — 08/12/2026
> **Người thực hiện:** Antigravity, làm **từng Phase một**, theo đúng thứ tự.

---

## 0. Đọc trước khi làm bất kỳ Phase nào

### 0.1. Quy tắc bắt buộc cho Agent thực hiện
1. **Bắt buộc dùng skill `strict-subtask-testing`** (`.agent/skills/strict-subtask-testing/SKILL.md`) cho mọi Phase: phân rã subtask → viết test riêng → khóa test bằng `shasum -a 256` → code → 100% PASS → mới báo cáo.
2. **Đọc `PROJECT_MEMORY.md` trước khi bắt đầu**, và cập nhật lại sau khi xong mỗi Phase (mục "Trạng thái hệ thống" và "Roadmap"). Cập nhật `README.md` nếu kiến trúc, lệnh vận hành hoặc dịch vụ `launchd` thay đổi.
3. **Chỉ làm đúng Phase được giao.** Không làm trước việc của Phase sau, không refactor lan sang module không liên quan.
4. **Không phá vỡ v1.4:** 2 bộ test cũ (`tests/test_notion_upsert_and_eod.py`, `tests/test_eod_sliding_window.py`) và `scripts/test_dedupe.py` phải tiếp tục PASS **mà không được sửa**. Nếu một test cũ buộc phải đổi vì thay đổi thiết kế có chủ đích trong spec, dừng lại và hỏi người dùng.
5. **Không gọi mạng thật trong test.** Discord, Notion, Google Calendar, Gemini và ntfy đều phải được mock. Mọi script mới có ghi dữ liệu đều phải có cờ `--dry-run`.
6. **Bí mật:** mọi token đặt trong `.env` (`chmod 600`) hoặc thư mục `secrets/` (đã `.gitignore`). Không in token ra log hoặc chat. Cập nhật `.env.example` khi thêm biến mới.
7. **Không tự ghi, sửa hay xóa Google Calendar khi chưa có xác nhận của người dùng** (bấm nút). Nguyên tắc này đã có từ v1 và được giữ nguyên.
8. Python ≥ 3.11, chạy bằng `.venv/bin/python`, test bằng `unittest` theo phong cách hiện có (`python -m unittest discover -s tests -v`).
9. Ghi chú, log và tin nhắn hiển thị cho người dùng viết **tiếng Việt**. Tên biến, hàm và key dữ liệu viết tiếng Anh.

### 0.2. Mục tiêu tổng thể của v2
| # | Vấn đề hiện tại (v1.4) | Kết quả mong muốn (v2) |
|---|---|---|
| 1 | Điện thoại chỉ nhận ntfy: chỉ có nút bấm, muốn nhập ghi chú phải gõ đúng cú pháp `Tiến độ \| Việc còn lại` trong 15 phút | **Discord bot**: nút bấm, form nhập (modal), menu chọn, hội thoại |
| 2 | "Xong 1 phần" chỉ tạo task `[Tiếp tục]` có `Due = ngày mai`, không có thời lượng, không có giờ làm | Hệ thống **tạo lịch con (sub-schedule)**: hỏi phần còn lại và thời lượng → tạo task con → **đề xuất khung giờ ngay** → bấm chọn → tạo sự kiện `[Bù]` trên Google Calendar |
| 3 | Xếp bù chỉ là gợi ý trong báo cáo Markdown, không ai xác nhận, không theo dõi | **Hàng đợi bù khép kín**: `Queued → Proposed → Scheduled → Done/Skipped`, có điểm ưu tiên, giới hạn số lần bù, sự kiện `[Bù]` tự quay lại vòng nhắc lịch và hậu kiểm |
| 4 | Chốt sổ 22:45 chỉ để đọc | Báo cáo 22:45 trên Discord có nút xác nhận cho từng việc |
| 5 | Phải nhớ cú pháp lệnh | (Phase 5) Nhắn tiếng Việt tự nhiên, LLM tách ý định, **luôn có nút xác nhận trước khi ghi** |

### 0.3. Thứ tự Phase và phụ thuộc
```
Phase 0  Nền móng: SQLite store + lớp Channel + config     (bắt buộc trước tất cả)
   └─ Phase 1  Discord bot + nút hậu kiểm [P1]               (thay thế ntfy_listener)
        └─ Phase 2  "Xong 1 phần" → Modal → task con + schema Notion
             └─ Phase 3  Bộ máy xếp bù + ghi Google Calendar [Bù]
                  └─ Phase 4  Chốt sổ 22:45 tương tác trên Discord
                       └─ Phase 5  Lớp LLM (chat tự nhiên)
Phase 6 (tùy chọn) Dọn dẹp: state.json → SQLite, EXAM_DATES → Notion, gỡ ntfy_listener
```
Mỗi Phase phải **chạy được độc lập trong production** sau khi xong, không có Phase nào để hệ thống ở trạng thái dở dang.

---

## 1. Kiến trúc đích (v2)

```mermaid
flowchart LR
    subgraph GCal["Google Calendar"]
        C1["Odd / School / Work space\n(đọc qua iCal)"]
        CB["Lịch 'Bù'\n(đọc + ghi qua API)"]
    end
    subgraph Mac["macOS launchd"]
        RS["run_scheduler.py\n(15 phút + 22:45)"]
        BOT["discord_bot.py\n(KeepAlive, asyncio)"]
        DB[("data/agent.db\nSQLite")]
        ST[("logs/state.json\n(giữ nguyên v1)")]
    end
    subgraph Discord["Discord (server riêng)"]
        CH1["#nhắc-lịch"]
        CH2["#hậu-kiểm"]
        CH3["#xếp-bù"]
        CH4["#chốt-sổ"]
        CH5["#trợ-lý (Phase 5)"]
    end
    NT["Notion Tasks DB"]
    NTFY["ntfy.sh (dự phòng)"]

    C1 --> RS
    CB --> RS
    RS -->|"ghi outbox"| DB
    BOT -->|"đọc outbox 5s/lần"| DB
    BOT --> CH1 & CH2 & CH3 & CH4
    CH2 & CH3 & CH4 & CH5 -->|"bấm nút / modal"| BOT
    BOT -->|"run_complete_task() / makeup engine"| NT
    BOT -->|"tạo sự kiện [Bù] sau khi xác nhận"| CB
    RS -.->|"bot offline > 3 phút"| NTFY
    BOT <--> ST
```

**Nguyên tắc thiết kế:**
- **Outbox pattern:** `run_scheduler.py` (tiến trình ngắn, launchd 15 phút) **không gọi Discord trực tiếp**. Nó ghi tin nhắn cần gửi vào bảng `outbox` trong SQLite. `discord_bot.py` (tiến trình dài) đọc outbox mỗi 5 giây rồi gửi đi. Như vậy hai tiến trình không phụ thuộc nhau, và scheduler không cần biết bot có đang chạy hay không.
- **Fallback ntfy:** nếu bot không ghi heartbeat quá 180 giây, dispatcher gửi qua ntfy như v1.4. Người dùng không bao giờ mất thông báo.
- **Notion là nguồn sự thật** cho task và hàng đợi bù. **Google Calendar** là nguồn sự thật cho thời gian. **SQLite** chỉ giữ trạng thái vận hành (outbox, tương tác, đề xuất, ánh xạ custom_id).
- **Mọi thao tác ghi (Notion, Calendar) đều idempotent**, an toàn khi bấm hai lần, khi bot restart hoặc khi Mac và Discord cùng phản hồi.
- **`state.json` giữ nguyên** trong Phase 0–5 để không phá các luồng v1. Bot đọc và ghi `state.json` qua `state_lock()` sẵn có, giống `ntfy_listener.py`.

---

## Phase 0 — Nền móng: SQLite store, lớp Channel, config

**Mục tiêu:** tạo hạ tầng dùng chung để các Phase sau chỉ cần cắm vào. **Không** có thay đổi hành vi nào mà người dùng nhìn thấy: sau Phase 0 hệ thống vẫn gửi qua ntfy như cũ.

### 0.A. File mới / sửa
| File | Việc |
|---|---|
| `scripts/store.py` (mới) | Lớp truy cập SQLite `data/agent.db` |
| `scripts/channels/__init__.py` (mới) | `dispatch(message: OutMessage)`: chọn kênh theo config + trạng thái heartbeat |
| `scripts/channels/base.py` (mới) | Dataclass `OutMessage`, `Button`, enum `MsgKind` |
| `scripts/channels/ntfy_channel.py` (mới) | Bọc `ntfy_publish()` / `send_ask_ntfy()` hiện có thành channel |
| `scripts/channels/discord_outbox.py` (mới) | Ghi `OutMessage` vào bảng `outbox` |
| `scripts/reminder_daemon.py`, `scripts/eod_reconcile.py` | Thay lời gọi `notify(push=True)` / `send_ask_ntfy` / `ntfy_publish` bằng `channels.dispatch(...)`. **Giữ nguyên** banner và dialog macOS |
| `config.json` | Thêm khối `channels`, `discord`, `makeup` (xem 0.D) |
| `.gitignore` | Thêm `data/`, `secrets/` |
| `.env.example` | Thêm `DISCORD_BOT_TOKEN=`, `DISCORD_OWNER_ID=`, `DISCORD_GUILD_ID=` (giá trị mẫu) |

### 0.B. Lược đồ SQLite (`data/agent.db`, bật WAL)
```sql
CREATE TABLE IF NOT EXISTS outbox (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT NOT NULL,        -- reminder | ask | ask_result | proposal | eod_report | info | error
  channel_key   TEXT NOT NULL,        -- reminders | followup | makeup | eod | assistant
  payload_json  TEXT NOT NULL,        -- OutMessage serialize
  dedupe_key    TEXT UNIQUE,          -- vd "ask|<event_key>", chống gửi trùng
  status        TEXT NOT NULL DEFAULT 'pending',  -- pending | sent | failed | fallback_ntfy
  attempts      INTEGER NOT NULL DEFAULT 0,
  discord_msg_id TEXT,
  created_at    TEXT NOT NULL,
  sent_at       TEXT
);
CREATE TABLE IF NOT EXISTS heartbeat (
  name TEXT PRIMARY KEY,              -- 'discord_bot'
  ts   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS component_map (  -- custom_id Discord tối đa 100 ký tự → ánh xạ id ngắn
  short_id    TEXT PRIMARY KEY,       -- 10 ký tự base32 ngẫu nhiên
  kind        TEXT NOT NULL,          -- ask | partial_modal | proposal | eod_item ...
  ref_json    TEXT NOT NULL,          -- {"event_key": "...", "title": "...", "category": "...", "minutes": 60}
  created_at  TEXT NOT NULL,
  consumed_at TEXT                    -- set khi thao tác đã xử lý xong (idempotency)
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
```
- `store.py` cung cấp: `init_db()`, `enqueue(msg, dedupe_key=None) -> id|None` (trùng `dedupe_key` thì trả None và không ghi), `fetch_pending(limit)`, `mark_sent(id, discord_msg_id)`, `mark_failed(id)`, `beat(name)`, `last_beat(name) -> datetime|None`, `put_component(kind, ref) -> short_id`, `get_component(short_id)`, `consume_component(short_id) -> bool` (**atomic**: chỉ trả True cho lần gọi đầu tiên).
- Có cơ chế migration theo `schema_version` để các Phase sau thêm bảng.

### 0.C. `channels.dispatch()`: quy tắc chọn kênh
```
primary = config.channels.primary          # "ntfy" (mặc định Phase 0) | "discord"
if primary == "discord" and bot_alive(threshold=config.channels.heartbeat_timeout_sec):
    discord_outbox.enqueue(msg)
    if config.channels.mirror_ntfy: ntfy_channel.send(msg)   # tùy chọn gửi song song
else:
    ntfy_channel.send(msg)                  # hành vi y hệt v1.4
```
`bot_alive` = `last_beat('discord_bot')` không quá `heartbeat_timeout_sec` (mặc định 180).

### 0.D. Khối config mới (`config.json`)
```json
"channels": { "primary": "ntfy", "mirror_ntfy": false, "heartbeat_timeout_sec": 180, "mac_dialog": true },
"discord": {
  "channel_names": {
    "reminders": "nhắc-lịch", "followup": "hậu-kiểm", "makeup": "xếp-bù",
    "eod": "chốt-sổ", "assistant": "trợ-lý"
  },
  "outbox_poll_seconds": 5
},
"makeup": {
  "calendar_id": "",
  "calendar_name": "Bù",
  "proposal_count": 3,
  "proposal_horizon_hours": 72,
  "min_block_minutes": 25,
  "max_block_minutes": 90,
  "max_attempts": 3,
  "weights": { "exam_urgency": 3.0, "priority": 2.0, "overdue_days": 1.0, "length_penalty": 0.5 },
  "event_prefix": "[Bù]"
}
```

### 0.E. Tiêu chí nghiệm thu Phase 0
- [ ] `init_db()` tạo đủ bảng, chạy lại nhiều lần không lỗi.
- [ ] `enqueue` với `dedupe_key` trùng không tạo dòng thứ hai.
- [ ] `consume_component` gọi đồng thời từ 2 thread thì chỉ đúng 1 lần trả True.
- [ ] `dispatch` với `primary="ntfy"` gọi ntfy **y hệt v1.4** (cùng title, message và actions header). Test so sánh bằng mock.
- [ ] `dispatch` với `primary="discord"`: bot sống thì vào outbox, bot chết thì fallback ntfy.
- [ ] Toàn bộ test cũ vẫn PASS. `run_scheduler.py --dry-run` chạy được.

---

## Phase 1 — Discord bot + nút hậu kiểm [P1]

**Mục tiêu:** điện thoại nhận nhắc lịch và câu hỏi hậu kiểm trên Discord, có 3 nút. Trong phase này, bấm "Xong 1 phần" **tạm giữ hành vi v1.4** (chuyển In Progress và hỏi ghi chú bằng một modal đơn giản 2 ô). Logic tạo lịch con thuộc Phase 2.

### 1.A. Chuẩn bị (người dùng tự làm, Agent viết hướng dẫn vào `docs/SETUP_DISCORD.md`)
1. Tạo Application và Bot tại Discord Developer Portal, lấy `DISCORD_BOT_TOKEN`.
2. Tạo một server riêng chỉ có người dùng và bot, gồm 5 kênh text theo `discord.channel_names`.
3. Mời bot với scope `bot` và `applications.commands`, quyền: View Channels, Send Messages, Embed Links, Read Message History, Use Application Commands.
4. Bật Developer Mode để copy `DISCORD_OWNER_ID` (user id) và `DISCORD_GUILD_ID`.
5. **Không** bật Message Content Intent ở Phase 1. Phase 5 mới cần.

### 1.B. File mới / sửa
| File | Việc |
|---|---|
| `scripts/discord_bot.py` (mới) | Entry point: `discord.py` 2.x, `asyncio` |
| `scripts/discord_views.py` (mới) | Các `discord.ui.View` và `Modal` dạng **persistent** (`timeout=None`, `custom_id` cố định) |
| `scripts/actions.py` (mới) | **Lớp nghiệp vụ dùng chung**, không phụ thuộc kênh: `handle_status(event_key, action, note=None, next_task=None, source="discord")`. Tách logic hiện có trong `ntfy_listener.handle_reply` ra đây để ntfy và Discord cùng gọi |
| `scripts/ntfy_listener.py` | Sửa để gọi `actions.handle_status`. Hành vi giữ nguyên |
| `requirements.txt` (mới, nếu chưa có) | Ghim phiên bản: `discord.py>=2.4,<3`, cùng các thư viện đang dùng |
| `launchd/com.huyhoang.discordbot.plist` (mẫu trong repo) | `KeepAlive=true`, `ThrottleInterval=10`, log `logs/discord_bot.log` |
| `config.json` | Sau khi nghiệm thu thì người dùng đổi `channels.primary` sang `"discord"` |

### 1.C. Hành vi bot
- **Khởi động:** `init_db()` → đăng ký lại persistent views (`bot.add_view(...)`) → xác định 5 kênh theo tên trong guild `DISCORD_GUILD_ID` → chạy 2 vòng `tasks.loop`:
  - `outbox_loop` (mỗi `outbox_poll_seconds`): lấy outbox `pending`, gửi vào đúng kênh, `mark_sent`. Lỗi gửi thì tăng `attempts`. Quá 3 lần thì `failed` và fallback ntfy.
  - `heartbeat_loop` (mỗi 30 giây): `store.beat('discord_bot')`.
- **Bảo vệ owner:** mọi interaction có `interaction.user.id != DISCORD_OWNER_ID` → trả lời ephemeral "Không có quyền" và **không làm gì**.
- **Mọi interaction phải `defer()` trong vòng 3 giây**, sau đó gọi lớp nghiệp vụ qua `asyncio.to_thread(...)` vì Notion client và subprocess là đồng bộ.

### 1.D. Định dạng tin nhắn
**Nhắc lịch** (`#nhắc-lịch`, embed):
```
⏰ Còn ~15 phút • School
14:00–15:30 • [P1 - INT14135] Ôn chương 4
```
**Hậu kiểm** (`#hậu-kiểm`, embed + 3 nút):
```
⌛ Hết giờ block • [School]
[P1 - INT14135] Ôn chương 4   (14:00–15:30, 90 phút)
Bạn đã hoàn thành chưa?
[✅ Đã xong]  [🔄 Xong 1 phần]  [⏳ Chưa xong – Xếp bù]
```
- `custom_id` = `ask:<action>:<short_id>`, trong đó `short_id` lấy từ `component_map` (`kind=ask`, ref chứa `event_key`, `title`, `category`, `minutes`).
- **Sau khi bấm:** sửa lại chính tin nhắn đó: vô hiệu hóa cả 3 nút, thêm dòng kết quả (`✅ Đã ghi Done lúc 15:37` / `⚠️ Lỗi Notion: ...`). Bấm lần 2, hoặc đã resolved từ Mac hay ntfy → trả lời ephemeral "Việc này đã được xử lý (<trạng thái>)".
- **"Đã xong"** → mở modal tùy chọn "Ghi chú tiến độ (không bắt buộc)" → `handle_status(..., "completed", note)`.
- **"Xong 1 phần"** (tạm thời ở Phase 1) → modal 2 ô: "Đã làm được" và "Phần còn lại" → `handle_status(..., "partial", note, next_task)`. Cách này thay cho cú pháp `Tiến độ | Việc còn lại`.
- **"Chưa xong – Xếp bù"** → `handle_status(..., "overdue", minutes=<ref.minutes>)`.

### 1.E. Đồng bộ với hộp thoại Mac
- Giữ cơ chế `is_event_resolved` của v1.4: bên nào phản hồi trước thắng. Kết quả từ Discord được ghi vào `state.json` giống ntfy.
- Thêm config `channels.mac_dialog`. Khi đặt `false`, `reminder_daemon` **không** bật dialog 60 giây, chỉ dispatch câu hỏi. Mặc định giữ `true`.

### 1.F. Tiêu chí nghiệm thu Phase 1
- [ ] Unit test với `discord.py` được mock (không kết nối thật): owner guard, consume idempotent, nút vô hiệu sau khi bấm, đã resolved thì trả lời ephemeral.
- [ ] `actions.handle_status` có test riêng cho 3 action, gọi `run_complete_task` đúng tham số (mock subprocess).
- [ ] `ntfy_listener` sau refactor vẫn PASS toàn bộ hành vi cũ (viết test hồi quy trước khi refactor).
- [ ] Fallback: tắt bot hơn 180 giây thì `dispatch` gửi qua ntfy.
- [ ] Chạy thật (người dùng xác nhận): nhận nhắc lịch, bấm 3 loại nút trên điện thoại, Notion cập nhật đúng.

---

## Phase 2 — "Xong 1 phần" → Modal → Task con (sub-schedule, phần dữ liệu)

**Mục tiêu:** khi bấm "Xong 1 phần", người dùng nhập **phần còn lại** và **thời lượng**. Hệ thống tạo **task con có cấu trúc** trong Notion và đưa vào hàng đợi bù (`Queued`). Phần đề xuất giờ và ghi Calendar thuộc Phase 3. Ở Phase 2, bot chỉ báo "Đã đưa vào hàng đợi bù".

### 2.A. Thay đổi schema Notion (`School_Tasks`, `Workspace_Tasks`)
Viết `scripts/migrate_notion_schema.py`: **idempotent**, có `--dry-run`, chỉ **thêm** cột mới, **không bao giờ xóa hay đổi tên** cột cũ.

| Cột | Kiểu | Ý nghĩa |
|---|---|---|
| `Parent` | Relation → cùng data source | Task gốc của task con |
| `Remaining (min)` | Number | Số phút ước tính còn lại |
| `Makeup status` | Select: `Queued`, `Proposed`, `Scheduled`, `Done`, `Skipped` | Trạng thái trong hàng đợi bù |
| `Makeup attempts` | Number | Số lần đã xếp bù (mỗi lần tạo sự kiện `[Bù]` cộng 1) |
| `Makeup slot` | Date (có giờ bắt đầu và kết thúc) | Khung giờ đã chốt |
| `GCal event ID` | Rich text | ID sự kiện `[Bù]` trên Google Calendar |

Cột cũ giữ nguyên: `Name` (title), `Status`, `Priority`, `Due`, `Completed on`, `Project`.

### 2.B. Modal "Xong 1 phần" (thay modal tạm thời của Phase 1)
| Ô | Bắt buộc | Kiểm tra |
|---|---|---|
| Đã làm được | Không | ≤ 500 ký tự |
| Phần còn lại cần làm | **Có** | 3–200 ký tự |
| Thời lượng ước tính (phút) | **Có** | Số nguyên 10–480. Chấp nhận cả `1h`, `1h30`, `90p`, `90'`. Viết hàm `parse_minutes()` có test riêng |
| Hạn chót (không bắt buộc) | Không | `dd/mm` hoặc để trống. Để trống thì lấy theo môn thi (`EXAM_DATES`), không có môn thi thì lấy hôm nay + 2 ngày |

Nhập sai thì bot trả lời ephemeral, nêu rõ ô nào sai, kèm nút "Nhập lại" mở lại modal với dữ liệu cũ.

### 2.C. Logic tạo task con (`scripts/makeup/subtask.py`)
```
create_or_update_child(parent_title, category, remaining_text, minutes, deadline, note):
  1. Tìm task gốc (best_match ≥ 0.55, như v1.4). Gốc → Status = In Progress, append note tiến độ vào body.
  2. Tên task con = "[Tiếp tục] <remaining_text>"
  3. Dedupe: tìm task chưa Done, có Parent = gốc và similarity(tên) ≥ 0.85
       có  → cập nhật Remaining, Due, Makeup status = Queued (nếu đang Done/Skipped thì KHÔNG mở lại, tạo task mới)
       không → tạo mới: Status = Not Started, Priority = High, Due = deadline, Parent = gốc,
               Project = kế thừa từ gốc, Remaining (min) = minutes, Makeup status = Queued, Makeup attempts = 0
  4. Trả về page_id task con.
```
- **Giới hạn độ sâu:** nếu task gốc cũng là `[Tiếp tục]` thì task con trỏ `Parent` về **task gốc đầu tiên** (không lồng nhiều tầng). Tên giữ một tiền tố `[Tiếp tục]` duy nhất.
- Nhánh **"Chưa xong – Xếp bù"** cũng đưa task vào hàng đợi: `Makeup status = Queued`, `Remaining (min)` = thời lượng block gốc. Hành vi Priority, Due và dedupe `[Quá hạn - Cần xếp bù]` của v1.4 giữ nguyên.
- `complete_task.py` thêm tham số CLI `--remaining-minutes`, `--deadline`. Mọi tham số cũ giữ nguyên để Mac dialog và ntfy vẫn chạy.

### 2.D. Phản hồi sau khi gửi modal
```
🔄 Đã ghi "Xong 1 phần" • [School] Ôn chương 4
📝 Đã làm: lý thuyết 4.1–4.3
➡️ Task con: [Tiếp tục] Bài tập 4.4–4.6 • 60 phút • hạn 10/12
📥 Đã vào hàng đợi bù (đề xuất giờ sẽ có ở bản cập nhật sau)
```

### 2.E. Tiêu chí nghiệm thu Phase 2
- [ ] `migrate_notion_schema.py --dry-run` in đúng các cột sẽ thêm. Chạy thật 2 lần thì lần 2 không thay đổi gì.
- [ ] `parse_minutes`: phủ đủ happy path, biên (10, 480, `0`, rỗng, `abc`, `1h75`).
- [ ] `create_or_update_child`: tạo mới, dedupe cập nhật, gốc là `[Tiếp tục]` thì Parent trỏ về gốc đầu, kế thừa Project, Notion lỗi mạng thì báo lỗi ra kênh và không ghi `state` sai.
- [ ] Mac dialog và ntfy vẫn tạo task con đúng (Remaining lấy mặc định `default_makeup_minutes` khi không hỏi được).

---

## Phase 3 — Bộ máy xếp bù + ghi Google Calendar `[Bù]`

**Mục tiêu:** việc trong hàng đợi được **đề xuất khung giờ cụ thể**. Người dùng **bấm chọn** thì hệ thống tạo sự kiện `[Bù]` trên lịch riêng "Bù". Sự kiện này **tự đi qua vòng nhắc lịch và hậu kiểm** của v1.

### 3.A. Google Calendar API (ghi)
- Thư viện `google-api-python-client`, `google-auth-oauthlib`. Scope **chỉ** `https://www.googleapis.com/auth/calendar.events`.
- `scripts/gcal_auth.py`: chạy OAuth Desktop flow một lần, lưu `secrets/google_token.json` (`chmod 600`). File client `secrets/google_client.json` do người dùng tải về (viết hướng dẫn trong `docs/SETUP_GOOGLE.md`).
- Người dùng tự tạo lịch "Bù" trên Google Calendar rồi điền `makeup.calendar_id`. Thêm lịch "Bù" vào `calendars` để `calendar_source` đọc được (category lấy theo task, xem 3.D).
- `scripts/gcal_writer.py`: `create_event(slot, title, description, private_props)`, `delete_event(id)`, `get_event(id)`, `is_slot_free(slot)` (dùng FreeBusy API trên **tất cả** lịch trong config). Lưu `extendedProperties.private`: `{"makeup_page_id": ..., "category": ..., "attempt": n}`.

### 3.B. Điểm ưu tiên (`scripts/makeup/scoring.py`, hàm thuần, dễ test)
```
days_to_exam  = ngày thi của môn (EXAM_DATES) − hôm nay      (không có → None)
exam_urgency  = 0 nếu None; = max(0, (W − days_to_exam)) / W  với W = eod.sliding_window_days (5)
                (môn đã qua ngày thi → 0)
priority      = P1 → 1.0 ; High → 0.8 ; P2 / Medium → 0.5 ; P3 / Low → 0.2
overdue_days  = min(7, hôm nay − Due) / 7                     (Due tương lai → 0)
length_penalty= min(1, Remaining / 240)

score = w.exam_urgency*exam_urgency + w.priority*priority + w.overdue_days*overdue_days − w.length_penalty*length_penalty
```
- Giữ nguyên ý nghĩa 2 tầng của v1.4: task thuộc **Tầng 2** (`backlog_deferred`) **không được tự đề xuất** trong lượt 22:45. Người dùng vẫn chủ động xin đề xuất được (Phase 4).
- Kết quả sắp xếp phải **ổn định**: hòa điểm thì xét Due sớm hơn, rồi tên.

### 3.C. Tìm khung giờ (`scripts/makeup/slots.py`)
- **Tái sử dụng** `busy_intervals()` và `free_slots()` của `eod_reconcile.py`: tách sang module dùng chung, `eod_reconcile` import lại. Hành vi và test cũ không đổi.
- `propose(task, now, busy, n=proposal_count)`: trả tối đa `n` phương án **khác nhau về thời điểm** (ưu tiên: sớm nhất hôm nay, sáng mai, khung dài nhất trong `proposal_horizon_hours`). Mỗi phương án là một khối liền mạch `min(Remaining, max_block_minutes)`. Không có khối nào ≥ `min_block_minutes` thì trả rỗng.
- Remaining > `max_block_minutes` → đề xuất **chia nhiều khối** (ví dụ 150 phút thành 90 + 60), mỗi khối là một sự kiện, cùng `makeup_page_id`.
- Không đề xuất khung đã có trong `Proposed` của task khác (tránh 2 việc tranh một khung).

### 3.D. Luồng đề xuất → xác nhận
**Thời điểm đề xuất:**
1. **Ngay sau** khi task vào `Queued` từ Discord (Xong 1 phần / Chưa xong).
2. Lúc 22:45 cho các task Tầng 1 (Phase 4).
3. Lệnh slash `/xepbu` (liệt kê hàng đợi, chọn task để xin đề xuất).

**Tin nhắn đề xuất** (`#xếp-bù`):
```
📅 Đề xuất giờ bù • [School] [Tiếp tục] Bài tập 4.4–4.6 (60 phút, hạn 10/12, điểm 4.2)
[🕢 Hôm nay 19:30–20:30]  [🌅 Mai 08:00–09:00]  [🕑 Mai 14:15–15:15]
[🔁 Gợi ý khác]  [⏭ Để 22:45 chốt]  [🗑 Bỏ việc này]
```
- Bấm chọn khung → **kiểm tra lại `is_slot_free`** (lịch có thể đã đổi):
  - Còn trống → tạo sự kiện `"[Bù][P1 - <môn>] <tên task>"` (giữ tag `[P1]` nếu task là P1 hoặc thuộc Tầng 1, để `followup_tag_regex` bắt được và hậu kiểm sau khi kết thúc) → cập nhật Notion: `Makeup status = Scheduled`, `Makeup slot`, `GCal event ID`, `Makeup attempts += 1`, `Due` = ngày của khung → sửa tin nhắn: "✅ Đã đặt lịch 19:30–20:30 hôm nay" kèm nút **[↩️ Hủy lịch này]**.
  - Hết trống → sửa tin nhắn, tự tính lại đề xuất mới.
- **Gợi ý khác** → bỏ các khung đã hiện, đề xuất tiếp.
- **Bỏ việc này** → `Makeup status = Skipped` (task vẫn giữ trong Notion).
- **Hủy lịch này** → `delete_event` → `Makeup status = Queued` (attempts **không** giảm) → đề xuất lại.
- Task chuyển `Proposed` khi đề xuất được gửi. Sau 24 giờ không bấm thì quay về `Queued`.

### 3.E. Khép vòng: sự kiện `[Bù]` quay lại hậu kiểm
- Sự kiện `[Bù]` được `calendar_source` đọc như sự kiện thường → nhắc 30/15 phút → hết giờ thì hỏi 3 nút như Phase 1.
- `actions.handle_status` nhận biết sự kiện `[Bù]` qua `extendedProperties.private.makeup_page_id`, hoặc tiền tố `[Bù]` + tìm Notion theo `GCal event ID`. Khi đó cập nhật **thẳng task con** theo `page_id`, không dò tên mờ:
  - Đã xong → task con `Done`, `Makeup status = Done`. Nếu mọi task con của Parent đều Done thì gửi gợi ý "Đánh dấu task gốc Done?" kèm nút (không tự đánh dấu).
  - Xong 1 phần → luồng Phase 2 trên chính task con (cập nhật Remaining, không tạo cháu).
  - Chưa xong → `Makeup status = Queued`, đề xuất lại.
- **Chốt an toàn:** `Makeup attempts ≥ max_attempts` (3) thì **không tự đề xuất nữa**. Bot gửi:
  ```
  ⚠️ "[Tiếp tục] Bài tập 4.4–4.6" đã bù 3 lần chưa xong.
  [✂️ Chia nhỏ]  [⬇️ Hạ ưu tiên]  [📅 Vẫn xếp tiếp]  [🗑 Bỏ]
  ```
  "Chia nhỏ" mở modal nhập 2–3 phần nhỏ kèm thời lượng, tạo nhiều task con cùng Parent.

### 3.F. Tiêu chí nghiệm thu Phase 3
- [ ] `scoring`: test hàm thuần với bộ dữ liệu cố định, có kết quả sắp xếp kỳ vọng (gồm môn đã thi xong, không có môn, Due tương lai, hòa điểm).
- [ ] `slots.propose`: không trùng `fixed_blocks`, có buffer 10 phút, tôn trọng `day_start`/`day_end`, có chia khối, không tranh khung `Proposed`, hết chỗ thì trả rỗng.
- [ ] `gcal_writer` mock: tạo, xóa, khung hết trống phải **không** tạo; tạo thành công nhưng ghi Notion lỗi thì **xóa sự kiện vừa tạo** (rollback) và báo lỗi.
- [ ] Bấm cùng một khung 2 lần chỉ tạo **1** sự kiện (`consume_component`).
- [ ] Sự kiện `[Bù]` hết giờ được hậu kiểm và cập nhật đúng task con theo `page_id`.
- [ ] Không có đường code nào tạo sự kiện Calendar mà không đi qua một interaction bấm nút của owner (kiểm bằng test: gọi `propose` hay `eod` không bao giờ gọi `create_event`).

---

## Phase 4 — Chốt sổ 22:45 tương tác trên Discord

**Mục tiêu:** báo cáo cuối ngày thành **bảng điều khiển** để xác nhận và xếp bù nhanh. Báo cáo Markdown trong `logs/` vẫn giữ.

### 4.A. Cấu trúc tin nhắn (`#chốt-sổ`, mỗi ngày 1 thread "Chốt sổ dd/mm")
1. **Tổng quan** (embed): số việc Tầng 1, Tầng 2, chưa xác nhận, đã xong hôm nay, tổng phút cần bù 48 giờ tới so với tổng phút trống.
2. **Chưa xác nhận** (`pending_check`): mỗi việc một tin nhắn kèm 3 nút như hậu kiểm.
3. **Tầng 1:** mỗi việc một tin nhắn đề xuất như 3.D, đã điền sẵn khung tốt nhất.
   - Nút tổng **[✅ Chốt tất cả gợi ý]** → hiện tin nhắn xác nhận liệt kê toàn bộ sự kiện sẽ tạo → **[Xác nhận tạo N sự kiện]** / **[Hủy]**. Chỉ tạo sau lần bấm thứ hai.
4. **Tầng 2:** một embed danh sách (không có nút cho từng việc) kèm nút **[Xin đề xuất cho 1 việc…]** (select menu chọn task).

### 4.B. Sửa `eod_reconcile.py`
- Tách phần tính toán (`collect_eod_data(...) -> EodData`) khỏi phần trình bày (`render_markdown(EodData)`, `to_discord_messages(EodData)`).
- `--dry-run`, `--no-dialog`, `--force` giữ nguyên nghĩa. `primary = discord` thì **không** bật dialog Mac cho `pending_check` (Discord thay thế), trừ khi `channels.mac_dialog = true`.

### 4.C. (Tùy chọn) Tóm tắt buổi sáng 07:45
`#chốt-sổ`: các khối `[Bù]` hôm nay, việc Tầng 1 còn `Queued`, môn thi gần nhất (còn N ngày). Bật bằng `config.morning_digest.enabled`.

### 4.D. Tiêu chí nghiệm thu Phase 4
- [ ] `collect_eod_data` cho kết quả giống hệt logic v1.4 trên cùng dữ liệu mock. Hai bộ test cũ PASS không sửa.
- [ ] "Chốt tất cả" không tạo sự kiện nào trước lần xác nhận thứ hai. Nếu một khung hết trống giữa chừng thì bỏ qua khung đó, tạo các khung còn lại và báo rõ khung nào bị bỏ.
- [ ] Thread theo ngày: chạy 22:45 hai lần (`--force`) không tạo thread trùng (dedupe theo ngày).

---

## Phase 5 — Lớp LLM: trò chuyện tự nhiên ở `#trợ-lý`

**Mục tiêu:** người dùng nhắn tiếng Việt tự nhiên, bot hiểu và **đề xuất hành động kèm nút xác nhận**. LLM **không bao giờ tự ghi**.

### 5.A. Cấu hình
- Bật **Message Content Intent** cho bot. Bot **chỉ đọc** tin nhắn ở kênh `#trợ-lý`, từ `DISCORD_OWNER_ID`.
- Provider có thể cấu hình: `llm.provider = "gemini" | "anthropic"`, `llm.model`, `LLM_API_KEY` trong `.env`. Mặc định dùng Gemini (người dùng đang dùng hệ Google).
- Giới hạn: `llm.max_calls_per_day` (mặc định 200), timeout 20 giây. Lỗi hoặc vượt hạn mức thì bot trả lời "Mình chưa hiểu, bạn dùng nút hoặc `/xepbu` nhé" và hiện menu lệnh.

### 5.B. Ý định (intent) và schema đầu ra (bắt buộc JSON, validate bằng `pydantic` hoặc `jsonschema`)
```json
{
  "intent": "complete | partial | overdue | schedule_makeup | reschedule | cancel_makeup | query_today | query_queue | query_exam | unknown",
  "task_query": "chuỗi để dò task (có thể rỗng)",
  "category": "School | Workspace | Habit | null",
  "done_note": "string | null",
  "remaining": "string | null",
  "minutes": "int | null",
  "preferred_time": "today_evening | tomorrow_morning | tomorrow_afternoon | <ISO datetime> | null",
  "deadline": "YYYY-MM-DD | null",
  "confidence": 0.0
}
```
- Ngữ cảnh gửi kèm prompt (tối thiểu cần thiết): ngày giờ hiện tại, `EXAM_DATES`, tối đa 30 task đang mở (chỉ tên, category, Due, Remaining). **Không gửi** token, ID Notion hay nội dung body task.
- Sau khi parse: dò task bằng `best_match`. Có nhiều ứng viên ≥ 0.55 thì hiện select menu cho người dùng chọn.

### 5.C. Luôn xác nhận
```
Bạn: xong lý thuyết blockchain rồi, còn bài tập chương 4 chắc 1 tiếng, để mai sáng
Bot: Mình hiểu là:
     • [School] Ôn INT14135 → Xong 1 phần (đã làm: lý thuyết)
     • Task con: [Tiếp tục] Bài tập chương 4 • 60 phút
     • Xếp bù: Mai 08:00–09:00
     [✅ Đúng, làm đi]  [✏️ Sửa]  [❌ Hủy]
```
- "Sửa" mở modal đã điền sẵn (như 2.B). "Đúng, làm đi" gọi lại **đúng các hàm nghiệp vụ của Phase 2–3**. Không có đường ghi riêng cho LLM.
- `confidence < 0.6` hoặc `intent = unknown` thì hỏi lại một câu ngắn kèm gợi ý nút.
- Truy vấn (`query_*`) chỉ đọc, trả lời trực tiếp không cần xác nhận.

### 5.D. Tiêu chí nghiệm thu Phase 5
- [ ] Bộ tối thiểu 20 câu mẫu tiếng Việt (có trong test, LLM được **mock** trả JSON cố định) kiểm tra luồng parse → dò task → hiện xác nhận.
- [ ] Test riêng cho trường hợp LLM trả JSON hỏng hoặc thiếu trường, timeout, vượt hạn mức: bot fallback và **không ghi gì**.
- [ ] Test khẳng định: không có lời gọi Notion hay Calendar nào trước khi bấm "Đúng, làm đi".
- [ ] Prompt nằm ở `scripts/llm/prompts.py` (dễ chỉnh), có ví dụ few-shot.

---

## Phase 6 (tùy chọn) — Dọn dẹp và bền vững

1. **Chuyển `logs/state.json` sang SQLite** (bảng `events`, `asks`, `notified`, `pending`), có script migrate một chiều và chế độ đọc song song 1 tuần trước khi bỏ JSON.
2. **`EXAM_DATES` lên Notion:** thêm cột `Exam date` vào `School_Projects`, đọc ưu tiên từ Notion, fallback `config.json`. Hết phải sửa code mỗi kỳ.
3. **Gỡ `ntfy_listener`** khỏi launchd khi Discord ổn định từ 2 tuần trở lên. Vẫn giữ `ntfy_channel` làm fallback gửi một chiều.
4. Dọn `config.json` (`notion_pages_requested_but_unreachable`). Chuyển các script dùng một lần (`build_notion.py`, `sync_dec2026.py`, `cleanup_and_load_schedule.py`, `inspect_notion.py`, `scan_all.py`) vào `tools/archive/`.
5. **Bảo mật ntfy:** đổi topic thành chuỗi ngẫu nhiên ≥ 24 ký tự, hoặc dùng access token của ntfy.

---

## Phụ lục A — Máy trạng thái của một việc cần bù

```mermaid
stateDiagram-v2
    [*] --> Queued: Xong 1 phần / Chưa xong / EOD Tầng 1
    Queued --> Proposed: Gửi đề xuất
    Proposed --> Queued: 24h không bấm / Gợi ý khác hết khung
    Proposed --> Scheduled: Bấm chọn khung (tạo sự kiện [Bù])
    Scheduled --> Queued: Hủy lịch / Chưa xong sau [Bù]
    Scheduled --> Done: Đã xong sau [Bù]
    Scheduled --> Queued: Xong 1 phần sau [Bù] (cập nhật Remaining)
    Queued --> Skipped: Bỏ việc này
    Proposed --> Skipped: Bỏ việc này
    Queued --> Escalated: attempts ≥ 3
    Escalated --> Queued: Vẫn xếp tiếp / Hạ ưu tiên
    Escalated --> Queued: Chia nhỏ (tạo task con mới, task cũ → Skipped)
    Escalated --> Skipped: Bỏ
    Done --> [*]
    Skipped --> [*]
```
`Escalated` là trạng thái logic (lưu ở SQLite), **không** phải giá trị Select trong Notion. Trong Notion task vẫn ở `Queued`.

## Phụ lục B — Quy ước `custom_id` Discord
| Mẫu | Ý nghĩa |
|---|---|
| `ask:<completed\|partial\|overdue>:<sid>` | Nút hậu kiểm |
| `mk:pick:<sid>` | Chọn một khung đề xuất (`ref` chứa page_id, start, end) |
| `mk:more:<sid>` / `mk:later:<sid>` / `mk:skip:<sid>` | Gợi ý khác / Để 22:45 / Bỏ |
| `mk:cancel:<sid>` | Hủy sự kiện `[Bù]` đã đặt |
| `esc:<split\|lower\|keep\|drop>:<sid>` | Xử lý việc đã bù ≥ 3 lần |
| `eod:all:<sid>` / `eod:confirm:<sid>` | Chốt tất cả / xác nhận lần 2 |
| `llm:ok:<sid>` / `llm:edit:<sid>` / `llm:no:<sid>` | Xác nhận đề xuất từ LLM |

`<sid>` là `short_id` trong `component_map`. Mọi `custom_id` ≤ 100 ký tự.

## Phụ lục C — Biến môi trường mới (`.env.example`)
```
DISCORD_BOT_TOKEN=your_discord_bot_token
DISCORD_OWNER_ID=000000000000000000
DISCORD_GUILD_ID=000000000000000000
LLM_API_KEY=your_llm_api_key            # Phase 5
GOOGLE_CLIENT_FILE=secrets/google_client.json   # Phase 3
GOOGLE_TOKEN_FILE=secrets/google_token.json     # Phase 3
```

## Phụ lục D — Mẫu câu giao việc cho Antigravity (mỗi Phase một phiên)
> Đọc `PROJECT_MEMORY.md`, `GEMINI.md` và `docs/SPEC_v2_discord.md`. Thực hiện **duy nhất Phase <N>** theo spec, tuân thủ nghiêm skill `strict-subtask-testing`. Trước khi code, liệt kê các subtask và đường dẫn file test sẽ khóa. Không làm việc của Phase khác. Khi xong: chạy toàn bộ test (cũ + mới) đạt `rc=0`, đối chiếu checksum test, `git diff --stat`, cập nhật `PROJECT_MEMORY.md` và `README.md`, rồi báo cáo theo mục 5 của skill. Những bước cần tôi thao tác tay (tạo bot Discord, OAuth Google, tạo lịch "Bù", đổi `channels.primary`) thì liệt kê rõ ở cuối báo cáo, không tự giả lập.
