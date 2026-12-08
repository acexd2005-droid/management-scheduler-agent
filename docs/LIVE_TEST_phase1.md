# Checklist Kiểm thử Thực tế Phase 1 trên Điện thoại (`LIVE_TEST_phase1`)

Thực hiện sau khi hoàn tất các bước trong `docs/SETUP_DISCORD.md` và dịch vụ `com.huyhoang.discordbot` đã chạy (`logs/discord_bot.log` báo `Discord bot đã sẵn sàng`).

---

## 1. Các bước bấm thử
1. **Bật thử kênh Discord (tạm thời để kiểm thử):**
   - Trong `config.json`, đổi `"channels": {"primary": "discord", "mirror_ntfy": true, ...}` (bật `mirror_ntfy: true` trong lúc thử để vẫn nhận song song trên `ntfy`).
2. **Kiểm tra tin nhắc lịch (`#nhắc-lịch`) & câu hỏi hậu kiểm (`#hậu-kiểm`):**
   - Đẩy thử 1 tin nhắc và 1 thẻ hậu kiểm mẫu vào outbox (chế độ `dry_run=True` trong metadata để không tạo rác Notion thật):
     ```bash
     cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
     .venv/bin/python -c '
     import channels
     from channels.base import MsgKind, OutMessage
     channels.dispatch(OutMessage(kind=MsgKind.REMINDER, channel_key="reminders", title="⏰ Còn ~15 phút • School", body="14:00–15:30 • [P1] Bài test nhắc lịch"))
     channels.dispatch(OutMessage(kind=MsgKind.ASK, channel_key="followup", title="[P1] Bài test hậu kiểm", body="Hết giờ", meta={"event_key": "Test|p1|live1", "title": "[P1] Bài test hậu kiểm", "category": "School", "minutes": 60, "start_hm": "14:00", "end_hm": "15:30", "dry_run": True}))
     '
     ```
3. **Trên điện thoại (app Discord):**
   - Mở `#nhắc-lịch`: thấy embed `⏰ Còn ~15 phút • School`.
   - Mở `#hậu-kiểm`: thấy embed `⌛ Hết giờ block • [School]` kèm **3 nút**:
     - `✅ Đã xong` → bấm thử → hiện Modal nhập ghi chú → gửi → 3 nút trên tin nhắn chuyển sang xám (disabled) và gắn dòng `✅ Đã ghi Done lúc HH:MM`.
     - Bấm thử lại hoặc tạo thẻ test số 2, bấm `🔄 Xong 1 phần` → hiện Modal 2 ô (`Đã làm được`, `Phần còn lại`) → gửi → tin nhắn cập nhật kết quả và khóa nút.
     - Tạo thẻ test số 3, bấm `⏳ Chưa xong – Xếp bù` → tin nhắn cập nhật `⏳ Đã đưa vào danh sách xếp bù (60 phút)`.
4. **Kiểm tra tự động Fallback về `ntfy`:**
   - Tạm dừng bot: `launchctl bootout gui/$(id -u)/com.huyhoang.discordbot`
   - Đợi quá `180 giây`, gửi lại 1 tin thử qua `channels.dispatch(...)` → thông báo tự động đổ về điện thoại qua `ntfy.sh`.
   - Nạp lại bot: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.huyhoang.discordbot.plist`

---

## 2. Lệnh xem Log
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
tail -f logs/discord_bot.log logs/scheduler.log
```

---

## 3. Lệnh Rollback nếu gặp lỗi
- **Tắt khẩn cấp Discord, quay ngay về `ntfy` (không cần đổi code):**
  1. Đổi `config.json` → `"channels": {"primary": "ntfy", ...}`
  2. Gỡ dịch vụ bot:
     ```bash
     launchctl bootout gui/$(id -u)/com.huyhoang.discordbot
     ```
- **Rollback toàn bộ mã nguồn về cuối Phase 0 (`v2-phase-0-done`):**
  ```bash
  cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
  bash scripts/rollback.sh v2-phase-0-done --dry-run
  bash scripts/rollback.sh v2-phase-0-done
  ```
