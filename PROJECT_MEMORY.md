# Project Memory — Management Scheduler Agent (v2-dev Phase 0–5 Complete & Notion Schema Migrated — Cập nhật: 08/12/2026 19:05)

## 1. Trạng thái hệ thống hiện tại (v2-dev Phase 0 → Phase 5 Code & Mock Tests 100% PASS • `channels.primary = "ntfy"`, `llm.enabled = false`)
- **v2 Phase 5 — Lớp LLM Trò chuyện tiếng Việt tự nhiên ở `#trợ-lý` (code & mock tests hoàn tất 08/12/2026 16:22, tag `v2-phase-5-done`, trạng thái live test / duyệt bật LLM: *chờ người dùng*):**
  - `scripts/llm/prompts.py`, `schema.py`, `client.py`, `assistant.py` & `store.py` (schema v4 `llm_usage`): Validate JSON bằng `pydantic`, tối thiểu hóa dữ liệu gửi đi (`<= 30` task mở chỉ gồm `{title, category, due, remaining_minutes}`, loại bỏ 100% ID Notion, token, body task), giới hạn `max_calls_per_day = 200`, timeout `20s`.
  - Cam kết an toàn: LLM không bao giờ tự ghi; mọi thao tác ghi đều tạo bản xem trước kèm 3 nút `llm:ok` (`✅ Đúng, làm đi` gọi lại đúng hàm nghiệp vụ Phase 1–3), `llm:edit` (`✏️ Sửa` mở Modal 4 ô điền sẵn), `llm:no` (`❌ Hủy`). Mặc định giữ `llm.enabled = false` và `message_content = False` cho tới khi người dùng duyệt (D4/D5).
  - `tests/test_phase5_llm_assistant.py`: 12 unit test mới (gồm bộ **22 câu mẫu tiếng Việt**) → tổng **97/97 PASS** (`SHA-256: bafa0abc849222d58e093ea79e46563a07807f3fb4b0d50dbd8d828ac5084530`).
- **v2 Phase 4 — Chốt sổ `22:45` Tương tác theo Thread trên Discord `#chốt-sổ` (code & mock tests hoàn tất 08/12/2026 16:15, tag `v2-phase-4-done`, trạng thái live test: *chờ người dùng*):**
  - `scripts/eod_reconcile.py`: Tách `collect_eod_data() -> EodData`, `render_markdown()` (khớp 100% v1.4, giữ báo cáo Markdown trong `logs/`) và `to_discord_messages()`.
  - `scripts/eod_discord.py` & `scripts/store.py` (schema v3 `eod_threads`): Mỗi ngày tạo đúng 1 thread `"Chốt sổ dd/mm"` (chạy `--force` hai lần tái sử dụng thread cũ); nút `"Chốt tất cả gợi ý"` xác nhận 2 bước (`eod:all` chỉ preview, `eod:confirm` mới tạo sự kiện và bỏ qua khung vừa hết trống); Tầng 2 kèm Select Menu xin đề xuất 1 việc; hỗ trợ `format_morning_digest()` (`morning_digest.enabled=false` mặc định).
  - `tests/test_phase4_interactive_eod.py`: 12 unit test mới → tổng **85/85 PASS** (`SHA-256: 7a8da95cc9e0c8b6c17170a9c37a38e223a076eb0d9d85c1085c3c18e2c7fbbc`).
- **v2 Phase 3 — Bộ máy Xếp bù + Ghi Google Calendar `[Bù]` Khép kín (code & mock tests hoàn tất 08/12/2026 16:08, tag `v2-phase-3-done`, trạng thái live test: *chờ người dùng*):**
  - `scripts/makeup/scoring.py`: Hàm thuần tính điểm ưu tiên (`exam_urgency`, `priority`, `overdue_days`, `length_penalty`), giữ phân tầng Tầng 1 / Tầng 2, sắp xếp ổn định.
  - `scripts/makeup/slots.py`: Tách `busy_intervals` / `free_slots` dùng chung với `eod_reconcile.py`, `propose()` tránh `fixed_blocks` + buffer 10p, chia khối khi `> 90p`, chống tranh chấp khung `Proposed` của task khác (bảng SQLite `proposals` schema v2).
  - `scripts/gcal_auth.py`, `scripts/gcal_writer.py`, `scripts/cleanup_makeup_events.py`: Scope tối thiểu `calendar.events`, nhãn `created_by = "msa-v2"`, kiểm tra lại `is_slot_free` trước khi tạo, tự động `delete_event` rollback nếu ghi Notion lỗi.
  - `scripts/makeup/engine.py`, `discord_views.py`, `discord_bot.py` (`/xepbu`), `docs/SETUP_GOOGLE.md`, `docs/LIVE_TEST_phase3.md`: Nút `mk:pick`/`mk:more`/`mk:later`/`mk:skip`/`mk:cancel`, khép vòng sự kiện `[Bù]` cập nhật thẳng task con theo `page_id` (gợi ý đánh dấu gốc `Done`), cảnh báo escalation `esc:*` khi `attempts >= 3`.
  - `tests/test_phase3_makeup_engine.py`: 12 unit test mới → tổng **73/73 PASS** (`SHA-256: 23c9bcedf4936c5d2ea473368dcce4c6251c1261e4d342b5027e24d3e2cf2037`).
- **v2 Phase 2 — "Xong 1 phần" → Modal 4 ô → Task con Notion & Hàng đợi Bù (code & mock tests hoàn tất 08/12/2026 14:00, tag `v2-phase-2-done`; đã migrate schema Notion thật 08/12/2026 19:03; trạng thái live test: *chờ người dùng*):**
  - `scripts/migrate_notion_schema.py`: Thêm 6 cột v2 với kiểu dữ liệu chuẩn (`Parent: relation`, `Remaining (min): number`, `Makeup status: select`, `Makeup attempts: number`, `Makeup slot: date`, `GCal event ID: rich_text`) vào `School_Tasks` & `Workspace_Tasks` — idempotent, chỉ thêm cột (giữ nguyên toàn bộ 11 cột cũ → tổng 17 cột/DB). Đã chạy thật lúc `19:03:26 08/12/2026` (snapshot `backups/notion_schema_20261208-190326.json`, ghi `logs/changes.jsonl`) và kiểm chứng `--dry-run` lần 2 xác nhận 0 thay đổi.
  - `scripts/makeup/subtask.py` & `scripts/complete_task.py`: `parse_minutes()` (`10–480`, hỗ trợ `1h`, `1h30`, `90p`, `90'`), `resolve_deadline()` (`dd/mm`, `EXAM_DATES`, hoặc `+2 ngày`), `create_or_update_child()` giới hạn độ sâu 1 tầng (`Parent` trỏ về gốc đầu tiên), không mở lại task `Done`/`Skipped`, kế thừa `Project`, schema-aware an toàn cả trước và sau khi migrate Notion, thêm `--remaining-minutes` & `--deadline`.
  - `scripts/discord_views.py` & `docs/LIVE_TEST_phase2.md`: Modal `PartialSubtaskModal` 4 ô có kiểm tra lỗi + nút `"🔄 Nhập lại"` giữ sẵn dữ liệu cũ + phản hồi chuẩn SPEC 2.D.
  - `tests/test_phase2_subtask_modal.py`: 12 unit test mới → tổng **61/61 PASS** (`SHA-256: 25e6ff7f597ab048c8def82a0ef6286f16fac632ab5ef5534a7da3f95e9e4d08`).
- **v2 Phase 1 — Discord Bot + Nút Hậu kiểm `[P1]` (code & mock tests hoàn tất 08/12/2026 13:47, tag `v2-phase-1-done`, trạng thái live test: *chờ người dùng*):**
  - `scripts/actions.py` & `scripts/ntfy_listener.py`: Tách lớp nghiệp vụ hậu kiểm dùng chung `actions.handle_status()` cho `completed` / `partial` / `overdue` (idempotent qua `state.json`); refactor `ntfy_listener.py` dùng chung `actions.handle_status()` mà giữ nguyên 100% luồng `pending_note` 15 phút.
  - `scripts/discord_views.py`: Embed `#nhắc-lịch` & `#hậu-kiểm`, persistent `AskDynamicButton` (`ask:<action>:<short_id>`), bảo vệ `DISCORD_OWNER_ID`, `consume_component` nguyên tử, khóa 3 nút sau khi bấm, Modal ghi chú `Đã xong` và Modal 2 ô `Xong 1 phần`.
  - `scripts/discord_bot.py` & `requirements.txt`: Bot `discord.py==2.7.1` (`message_content=False`), `outbox_loop` (retry 3 lần → fallback `ntfy`), `heartbeat_loop` (30s), cờ `--dry-run`.
  - `launchd/com.huyhoang.discordbot.plist`, `docs/SETUP_DISCORD.md`, `docs/LIVE_TEST_phase1.md`: Mẫu plist & hướng dẫn/checklist kiểm thử thực tế trên điện thoại. Giữ nguyên `channels.primary = "ntfy"` cho đến khi người dùng xác nhận live test đạt.
  - `tests/test_phase1_discord_bot.py`: 12 unit test mới → tổng **49/49 PASS** (`SHA-256: d02c8a3a6cd129986768eb568873493a6e3190780fbf8262769301a236a4d383`).
- **v2 Phase 0 — Nền móng SQLite Store, Lớp Channel & Cơ chế Rollback (hoàn tất 08/12/2026 13:37, tag `v2-phase-0-done`):**
  - Mốc khôi phục toàn cục: tag `v1.4-baseline` (`f87bba5`), sao lưu cục bộ tại `backups/20261208-131200/` (`chmod 700`).
  - `scripts/store.py`: SQLite `data/agent.db` (WAL, `schema_version`), bảng `outbox` (dedupe theo `dedupe_key`), `heartbeat`, `component_map` (`consume_component` nguyên tử đa luồng).
  - `scripts/channels/*`: `OutMessage`/`Button`/`MsgKind`, `ntfy_channel.py` (tương thích 100% v1.4), `discord_outbox.py`, `channels.dispatch()` tự động fallback về `ntfy` khi `discord_bot` quá hạn heartbeat (`180s`). Giữ `channels.primary = "ntfy"`.
  - `scripts/reminder_daemon.py`, `scripts/eod_reconcile.py`, `scripts/run_scheduler.py`: chuyển sang `channels.dispatch()`, hỗ trợ `channels.mac_dialog` và `run_scheduler.py --dry-run`.
  - An toàn & Rollback: `scripts/precommit_check.sh` (cài làm `.git/hooks/pre-commit`), `scripts/rollback.sh` (hỗ trợ `--dry-run` và đường dẫn có dấu cách cuối), `scripts/changes_log.py` + `scripts/undo_changes.py` (ghi và hoàn tác thay đổi Notion thật qua `logs/changes.jsonl`).
  - `tests/test_phase0_foundation.py`: 12 unit test mới + 25 unit test v1.4 = **37/37 PASS** (`SHA-256: 2a06032561816fd1bfa3b2d76c83580c77ea4ad3a9823eab8a52b59e75736233`).
- **Bản nâng cấp Lượt 4 (Cửa sổ trượt Sliding Window `<= 5 ngày` trước ngày thi trong `eod_reconcile.py`, hoàn tất 07/12/2026 10:16):**
  - `config.json`: Khai báo bảng mốc ngày thi `EXAM_DATES` (`SKD1108: 2026-12-08`, `INT14135`/`Blockchain: 2026-12-10`, `ATBMHTTT: 2026-12-21`, `QLDL Tài chính: 2026-12-25`, `QTRR: 2026-12-28`), cấu hình `eod.sliding_window_days = 5` và `eod.ignore_keywords` (`Nghỉ phép`, `Nghỉ lễ`, `Tạm nghỉ`).
  - `scripts/eod_reconcile.py`:
    - Nhận diện môn học của từng task từ cả tiêu đề lẫn thẻ `Project` liên kết qua cột Relation (`School_Projects`).
    - **Bộ lọc loại trừ (`is_ignored_notice_task`):** Tự động bỏ qua các thẻ thông báo / nghỉ dài ngày (ví dụ `Nghỉ phép thi cuối kỳ`) khỏi danh sách xếp giờ bù mà không ảnh hưởng các task học tập kéo dài nhiều ngày.
    - **Tầng 1 — Ưu tiên xếp bù ngay (`active_window`):** Chỉ giữ các task thuộc môn có ngày thi trong vòng `<= 5 ngày` tới (tính từ ngày đối soát) và các task `[P1]` gấp không gắn môn thi xa; ưu tiên môn thi gần hơn trước và **phân bổ độc quyền 100% slot trống 48h tới cho Tầng 1**.
    - **Tầng 2 — Ngăn kéo dự phòng (`backlog_deferred`):** Các task thuộc môn thi còn cách `> 5 ngày` (kể cả khi mang nhãn `[P1]`), môn đã qua ngày thi, hoặc việc `[P3]` chưa gấp → gom vào bảng Markdown riêng ở cuối báo cáo với nhãn *"Dự phòng — Chỉ lấy làm nếu xong sớm toàn bộ Tầng 1"*, tuyệt đối không tự động gán slot 48h.
  - `tests/test_eod_sliding_window.py`: Bộ 12 unit test độc lập phủ 4 Subtask × 3 nhóm (`Happy path`, `Edge cases`, `Error/Fallback`), khóa toàn vẹn SHA-256 (`076bbe1b63a726cdfc2555dedd64281edb2b96f3cb4232fa3451fb1239920b47`).
- **Bản nâng cấp Lượt 3 (Upsert Notion Tasks DB + Tự động gắn Relation `Projects` + EOD đối soát trực tiếp từ Notion DB, hoàn tất 06/12/2026 00:21):**
  - `scripts/complete_task.py`:
    - Chuyển hoàn toàn sang cơ chế **Upsert trực tiếp trong `School_Tasks` / `Workspace_Tasks` DB** cho cả 3 trạng thái (`completed` → `Done` + `Completed on = hôm nay`; `partial` → `In Progress`; `overdue` → `In Progress` + `Priority = High` + `Due = hôm nay` kèm dedupe `similarity >= 0.85`).
    - **Tắt hẳn fallback ghi text/checkbox ra thân trang cha `School` / `Workspace`** và tắt ghi `to_do` dưới mục `Pending / Cần xếp lịch bù` cho `School`/`Workspace` (giữ nguyên cho `Habit`). Mọi dòng note `[DD/MM HH:MM] Tiến độ: ...` được append trực tiếp vào **body của thẻ Task** vừa tìm thấy/vừa tạo.
    - **Safe-optional `Project` Relation:** Tự động nhận diện từ khóa môn học (`INT14135`/`Blockchain`, `SKD1108`, `ATBMHTTT`, `QLDL Tài chính`, `QTRR`, kể cả khi nằm trong ngoặc vuông `[P1 - INT14135]`) để gắn vào cột `Project` nối sang `School_Projects` (không ghi đè nếu dòng cũ đã gắn Project, tự bỏ qua an toàn nếu thiếu cột/thẻ hoặc lỗi mạng).
  - `scripts/eod_reconcile.py`: Nâng cấp luồng chốt sổ `22:45` đọc trực tiếp danh sách việc chưa xong/quá hạn từ `School_Tasks` & `Workspace_Tasks` DB (`Status != Done`, `Status != Archived`, `Due <= hôm nay`), kế thừa thời lượng `minutes` từ `logs/state.json` nếu khớp `>= 0.85`, bổ sung cờ `--dry-run`, hỗ trợ popup 3 nút và fallback an toàn về `state.json` khi mất mạng.
  - `tests/test_notion_upsert_and_eod.py`: Bộ 13 unit test độc lập phủ 4 Subtask × 3 nhóm (Happy path, Edge cases, Error/Fallback), khóa toàn vẹn SHA-256 (`5a2196008a8a1f230d28baffeb963c89111fde17256143547675642776a854d9`). Đã restart cả 2 daemon `launchd`.
- **Bản nâng cấp Lượt 2 (Popup 3 nút + Take Note tiến độ + Tạo Task phụ `[Tiếp tục]` + Sửa lỗi timeout popup, hoàn tất 05/12/2026 13:25):**
  - `scripts/complete_task.py`: Hỗ trợ trạng thái `partial` và tham số `--note`, `--next-task`, `--auto-fallback`; nhánh `completed` & `partial` tự động append bullet `[DD/MM HH:MM] Tiến độ: <note>` vào body Task Notion; nhánh `partial` chuyển Task gốc sang `Status = In Progress` và tạo Task phụ `[Tiếp tục] <next-task>` (`Not Started`, `Due = ngày mai`, `Priority = High`) kèm dedupe `similarity >= 0.85` trên các Task chưa `Done` có tiền tố `[Tiếp tục]`.
  - `scripts/common.py` & `scripts/reminder_daemon.py`: Hộp thoại Mac nâng lên 3 nút (`Chưa xong - Xếp bù`, `Xong 1 phần`, `Đã xong`) + popup nhập ghi chú tiến độ (`Tiến độ | Việc còn lại`); bắt chính xác cả `gave up:true` lẫn `returncode != 0` (Esc/đóng) → chuyển `In Progress` (`auto_fallback = True`, giữ `resolved = False`) để điện thoại vẫn ghi đè được mà không sinh task rác.
  - `scripts/ntfy_listener.py`: Hỗ trợ nút thứ 3 `Xong 1 phần` (`action=partial`), cho phép điện thoại ghi đè khi `resolved == False`, lưu `pending_note` (hạn 15 phút) và tự động tách tin nhắn text `Tiến độ | Việc còn lại` trên `<NTFY_TOPIC>-reply` để ghi note + tạo Task phụ; chống lặp lại message ID khi reconnect stream. Đã restart cả 2 daemon `launchd`.
- **Bản vá Lượt 1 (Chống quét & gửi thông báo rạng sáng 01:00–04:00, hoàn tất 04/12/2026 20:41):**
  - `scripts/calendar_source.py`: Bỏ qua toàn bộ sự kiện cả ngày (`All-day` / `VALUE=DATE` / chỉ có `date`) cho cả backend `.ics` (đơn & lặp) và `gcalendar` CLI; chuẩn hóa mọi `dtstart`/`dtend` từ UTC hoặc múi giờ khác sang `Asia/Ho_Chi_Minh` (`+07:00`).
  - `scripts/common.py`, `scripts/run_scheduler.py`, `scripts/reminder_daemon.py`: Thêm khóa khung giờ hoạt động `07:30–23:30` (`Asia/Ho_Chi_Minh`) — ngoài khung giờ chỉ ghi 1 dòng log ngắn rồi thoát sớm (`rc=0`), không gọi `notify()` hay `ntfy_publish()`; chặn tuyệt đối thông báo rỗng và tắt đẩy lỗi nguồn lịch (`calerr`) sang `ntfy`.
- **Đóng gói v1.0 hoàn tất:** Toàn bộ tài liệu kiến trúc & vận hành đã ghi tại `README.md`; quyền tệp chuẩn hóa (`chmod 600 .env`, `+x` cho toàn bộ CLI script trong `scripts/`, đã dọn tệp tạm & khóa test trong `logs/state.json`).
- **2 dịch vụ nền `launchd` đang hoạt động ổn định trên macOS:**
  1. `com.huyhoang.workstudy` (`~/Library/LaunchAgents/com.huyhoang.workstudy.plist`): chạy `scripts/run_scheduler.py` mỗi 15 phút (`900s`) và chốt sổ cuối ngày lúc `22:45` → log `logs/scheduler.log`.
  2. `com.huyhoang.ntfylistener` (`~/Library/LaunchAgents/com.huyhoang.ntfylistener.plist`, `KeepAlive = true`): chạy `scripts/ntfy_listener.py` giữ kết nối streaming `https://ntfy.sh/<NTFY_TOPIC>-reply/json`, tự động reconnect có backoff & lưu con trỏ `ntfy_last_id` → log `logs/ntfy_listener.log`.
- **Đồng bộ thông báo 2 chiều `ntfy.sh` ↔ macOS (Đã kiểm chứng thực tế End-to-End):**
  - Nhắc lịch 30'/15' (`notify()`) và báo cáo đối soát `22:45` (`eod_reconcile.py`) gửi đồng thời ra banner macOS và điện thoại qua HTTP POST `https://ntfy.sh/<NTFY_TOPIC>` (header `Title`/`Actions` mã hóa chuẩn RFC 2047 UTF-8 Base64).
  - Sau block `[P1]` 5 phút: lưu metadata vào `logs/state.json` (`asks`), đẩy đồng thời 2 nút tương tác (`Đã xong` / `Chưa xong - Xếp bù`) ra điện thoại và hộp thoại `System Events` trên Mac (chống ghi đè nếu đã bấm từ điện thoại). Đã xác nhận bấm nút thật từ điện thoại (`16:56:11`) phản hồi về Mac và gửi trả thông báo xác nhận thành công.
- **Kết nối 3 lịch Google Calendar (`acexd2005@gmail.com`):** Đọc ổn định `Odd` (`Habit`), `School` (`School`), `Work space` (`Workspace`) qua `ICS_URL_*` (`0 lỗi nguồn`). Đã xác nhận thực tế cả hộp thoại hậu kiểm `[P1]` (`16:18`) và banner nhắc `30'` (`16:34`) trên macOS.
- **Kết nối Notion (`Huy Hoàng's Space` — `General space`):**
  - Đã đồng bộ lộ trình ôn thi PTIT tháng 12/2026 (`School`), lịch giảng dạy & thực tập (`Workspace`), thói quen (`Habit Tracker`) và bảng nhịp sinh học tuần.
  - Đã rotate `NOTION_TOKEN` mới an toàn qua `scripts/set_token.py` (`chmod 600 .env`).
  - Đã tích hợp **Dedupe Task quá hạn** (`similarity >= 0.85` trên các Task chưa `Done` có tiền tố `[Quá hạn - Cần xếp bù]`): chỉ cập nhật `Due = hôm nay` & `Priority = High` nếu đã tồn tại, tránh sinh dòng trùng.

## 2. Bản đồ file & Script vận hành (v1.4)
- **Git Repository:** `https://github.com/acexd2005-droid/management-scheduler-agent.git` (nhánh `main`, đã loại trừ `.env`, `.venv/`, `logs/`, tệp rời qua `.gitignore` và cung cấp `.env.example`).
- `README.md`, `GEMINI.md`, `PROJECT_MEMORY.md`, `config.json`, `.env` (`chmod 600`), `.env.example`.
- `.agent/skills/strict-subtask-testing/SKILL.md`: Skill kiểm soát chất lượng lập trình bắt buộc (chia nhỏ subtask, viết & khóa test độc lập bằng SHA-256, cấm tự sửa test, cổng kiểm duyệt output 100% PASS).
- `tests/test_notion_upsert_and_eod.py`: Bộ 13 unit test độc lập cho Upsert Notion Tasks DB, Project Relation & EOD Reconcile.
- `tests/test_eod_sliding_window.py`: Bộ 12 unit test độc lập cho quy tắc lọc & phân tầng Cửa sổ trượt (`<= 5 ngày` trước thi) trong `eod_reconcile.py`.
- `scripts/common.py`: Quản lý state có `fcntl` lock (`logs/state.json`), fuzzy match, `notify()` (macOS + ntfy), `ntfy_publish()` (RFC 2047), `send_ask_ntfy()`.
- `scripts/calendar_source.py`: Đọc sự kiện từ 3 lịch Google (`ics` cho daemon nền / `gcalendar` CLI cho phiên Agent).
- `scripts/complete_task.py`: Cập nhật `completed` / `overdue` lên Notion (có dedupe `[Quá hạn - Cần xếp bù]`) & ghi `logs/completions.jsonl`.
- `scripts/reminder_daemon.py`: Nhắc trước 30'/15' & hậu kiểm `[P1]` +5p song song trên Mac + điện thoại.
- `scripts/ntfy_listener.py`: Daemon streaming nhận nút bấm từ `<NTFY_TOPIC>-reply/json`, gọi `complete_task.py` và gửi thông báo xác nhận.
- `scripts/eod_reconcile.py`: Đối soát `22:45`, gợi ý slot bù 48h (tránh ca dạy cố định `[P3]` & đá bóng Thứ 6 `21:00–23:00`), xuất `logs/eod_report_<YYYY-MM-DD>.md` & đẩy tóm tắt qua `ntfy`.
- `scripts/run_scheduler.py`: Điểm vào điều phối cho `com.huyhoang.workstudy`.
- `scripts/set_token.py` & `scripts/test_dedupe.py`: Quản lý `NOTION_TOKEN` ẩn và unit test dedupe.

## 3. Việc vận hành thường nhật & Trạng thái đối soát gần nhất
- **Đối soát thử Cửa sổ trượt gần nhất (`07/12/2026 10:15`, `--dry-run --no-dialog`):**
  - **Tầng 1 (`active_window`, `<= 5 ngày`):** **6 việc** (`3` việc `SKD1108` thi `08/12` + `3` việc `INT14135` thi `10/12`) — được phân bổ trọn vẹn slot trống 48h tới.
  - **Tầng 2 (`backlog_deferred`, `> 5 ngày` / `[P3]`):** **7 việc** (`2` việc `QLDL Tài chính` thi `25/12` + `5` việc `[P3] Soạn giáo trình...`) — đưa vào bảng *Dự phòng* cuối báo cáo.
  - **Đã bỏ qua (`ignored`):** **1 thẻ** (`Nghỉ phép thi cuối kỳ`).
  - **Chờ xác nhận (`pending_check`):** **1 việc** (`[School] [P1 - SKD1108] Định dạng chuẩn Word (<=40 trang), Trang bìa & Mục lục tự động`).
- **Quy trình hàng ngày:**
  1. Theo dõi báo cáo đối soát cuối ngày tự động lúc `22:45` trên điện thoại (`ntfy`) và `logs/eod_report_<YYYY-MM-DD>.md`.
  2. Sử dụng lệnh chat nhanh với Agent: `"xong [tên việc]"` hoặc `"check-in cuối ngày"` (theo `GEMINI.md`).

## 4. Roadmap tiếp theo (SPEC v2 Discord)
1. **Phase 0 (Hoàn tất — `v2-phase-0-done`):** SQLite store, lớp Channel (`ntfy` + `discord_outbox`), `config.json`, `rollback.sh`, `undo_changes.py`, `precommit_check.sh`.
2. **Phase 1 (Code & Mock Tests PASS — `v2-phase-1-done`, chờ Live Test điện thoại):** Discord bot (`discord.py` 2.x), persistent views 3 nút hậu kiểm `[P1]`, `scripts/actions.py`, `launchd/com.huyhoang.discordbot.plist`, `docs/SETUP_DISCORD.md` & `docs/LIVE_TEST_phase1.md`.
3. **Phase 2 (Code & Mock Tests PASS — `v2-phase-2-done`, đã migrate schema Notion thật, chờ Live Test):** Modal "Xong 1 phần" 4 ô (`parse_minutes`), `migrate_notion_schema.py` (6 cột v2 gồm `Makeup slot: date`, snapshot `backups/notion_schema_20261208-190326.json`), tạo task con có cấu trúc (`scripts/makeup/subtask.py`).
4. **Phase 3 (Code & Mock Tests PASS — `v2-phase-3-done`, chờ OAuth GCal & Live Test):** Bộ máy xếp bù (`scoring.py`, `slots.py`) + ghi/xóa sự kiện `[Bù]` Google Calendar sau khi bấm xác nhận + `cleanup_makeup_events.py`.
5. **Phase 4 (Code & Mock Tests PASS — `v2-phase-4-done`, chờ Live Test):** Chốt sổ `22:45` tương tác theo thread ngày trên Discord (`#chốt-sổ`).
6. **Phase 5 (Code & Mock Tests PASS — `v2-phase-5-done`, giữ `llm.enabled = false` theo D4/D5):** Lớp LLM hội thoại tiếng Việt tự nhiên ở `#trợ-lý` (luôn có nút xác nhận trước khi ghi, `llm.enabled=false` & `Message Content Intent` tắt mặc định).
7. **Bước tiếp theo (Chờ người dùng thực hiện & xác nhận):**
   - Người dùng thiết lập Discord Bot theo `docs/SETUP_DISCORD.md` và điền `DISCORD_*` vào `.env` → báo Agent nạp `launchd com.huyhoang.discordbot` (có backup plist + lệnh `bootout`, vẫn giữ `channels.primary = "ntfy"` cho tới khi người dùng nhắn `"live test Phase 1 đạt"`).
   - Chạy OAuth `gcal_auth.py` (`docs/SETUP_GOOGLE.md`), kiểm thử trên điện thoại theo `docs/LIVE_TEST_phase1..4.md`. Chưa bật LLM (`llm.enabled = false`) và chưa merge `v2-dev -> main`.
