# Checklist Kiểm thử Thực tế Phase 5 trên Điện thoại (`LIVE_TEST_phase5`)

Kiểm thử **Lớp LLM trò chuyện tiếng Việt tự nhiên ở `#trợ-lý` (luôn có nút xác nhận trước khi ghi)**.

---

## 1. Điều kiện trước khi bật (Mục D4 & D5)
Mặc định `config.json` giữ `"llm": {"enabled": false, ...}` để **không gửi bất kỳ dữ liệu nào ra API bên thứ ba** và không yêu cầu `Message Content Intent`. Khi bạn muốn bật:
1. Tại Discord Developer Portal → **Bot** → bật **Message Content Intent** → Save Changes.
2. Điền `LLM_API_KEY=<gemini_hoac_anthropic_key>` vào `.env` (`chmod 600 .env`).
3. Trong `config.json`, đổi `"llm": {"enabled": true, ...}` rồi khởi động lại bot:
   ```bash
   launchctl kickstart -k gui/$(id -u)/com.huyhoang.discordbot
   ```
   *(Các trường duy nhất gửi tới LLM: thời gian hiện tại, `EXAM_DATES`, và tối đa 30 task mở chỉ gồm `{title, category, due, remaining_minutes}` — không gửi token, ID Notion hay nội dung body task).*

---

## 2. Các bước nhắn thử ở kênh `#trợ-lý`
1. **Câu hỏi chỉ đọc (`query_*`):**
   - Nhắn: `bao giờ thi môn INT14135 vậy?` hoặc `hàng đợi bù hiện có bao nhiêu việc?`
   - Bot trả lời trực tiếp ngay lập tức, không ghi dữ liệu.
2. **Câu giao việc / cập nhật trạng thái:**
   - Nhắn: `xong lý thuyết blockchain rồi, còn bài tập chương 4 chắc 1 tiếng, để mai sáng`
   - Bot trả lời khối `Mình hiểu là:` kèm **3 nút**:
     - `✅ Đúng, làm đi` → mới thực sự ghi Notion / Google Calendar.
     - `✏️ Sửa` → mở Modal 4 ô đã điền sẵn để bạn chỉnh lại.
     - `❌ Hủy` → hủy bỏ, không ghi gì.

---

## 3. Lệnh xem Log & Rollback nếu lỗi
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
tail -f logs/discord_bot.log logs/changes.jsonl

# Tắt riêng lớp LLM ngay lập tức: đổi config.json -> "llm": {"enabled": false}
# Rollback mã nguồn về cuối Phase 4 (v2-phase-4-done)
bash scripts/rollback.sh v2-phase-4-done --dry-run
bash scripts/rollback.sh v2-phase-4-done
```
