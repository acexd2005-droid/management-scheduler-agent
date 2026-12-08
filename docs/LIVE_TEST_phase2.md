# Checklist Kiểm thử Thực tế Phase 2 trên Điện thoại (`LIVE_TEST_phase2`)

Kiểm thử luồng **"Xong 1 phần" → Modal 4 ô → Tạo task con có cấu trúc trong Notion (`Queued`)**.

---

## 1. Bước chuẩn bị Schema Notion (Bắt buộc trước khi test ghi thật cột v2)
1. Xem trước các cột sẽ thêm (chế độ an toàn `--dry-run`, không ghi Notion):
   ```bash
   cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
   .venv/bin/python scripts/migrate_notion_schema.py --dry-run
   ```
2. Chạy thêm 6 cột (`Parent`, `Remaining (min)`, `Makeup status`, `Makeup attempts`, `Makeup slot`, `GCal event ID`):
   ```bash
   .venv/bin/python scripts/migrate_notion_schema.py
   ```
   *(Bản ghi cột đã thêm sẽ được lưu tự động vào `backups/notion_schema_<YYYYmmdd-HHMMSS>.json` và `logs/changes.jsonl`).*

---

## 2. Các bước bấm thử trên Điện thoại
1. Trên kênh `#hậu-kiểm`, bấm nút **`🔄 Xong 1 phần`** trên một thẻ hậu kiểm:
   - Hiện **Modal 4 ô**:
     1. `Đã làm được` (tùy chọn)
     2. `Phần còn lại cần làm` (bắt buộc 3–200 ký tự)
     3. `Thời lượng ước tính (phút)` (bắt buộc 10–480, chấp nhận `60`, `1h`, `1h30`, `90p`, `90'`)
     4. `Hạn chót (không bắt buộc)` (`dd/mm` hoặc bỏ trống để tự lấy ngày thi `EXAM_DATES` / `+2 ngày`)
2. **Thử nhập sai:** gõ `1h75` vào ô thời lượng rồi bấm Gửi → Bot trả lời ephemeral báo rõ ô sai kèm nút **`🔄 Nhập lại`** → bấm **`🔄 Nhập lại`** thấy dữ liệu vừa gõ vẫn được điền sẵn.
3. **Thử nhập đúng:** sửa thành `1h`, phần còn lại `Bài tập 4.4–4.6`, hạn `10/12` → bấm Gửi:
   - Nhận phản hồi:
     ```text
     🔄 Đã ghi "Xong 1 phần" • [School] ...
     📝 Đã làm: ...
     ➡️ Task con: [Tiếp tục] Bài tập 4.4–4.6 • 60 phút • hạn 10/12
     📥 Đã vào hàng đợi bù
     ```
   - Kiểm tra Notion `School_Tasks`: Task gốc chuyển `In Progress` (có bullet tiến độ trong body); Task con `[Tiếp tục] Bài tập 4.4–4.6` được tạo với `Parent = Task gốc`, `Remaining (min) = 60`, `Makeup status = Queued`, `Makeup attempts = 0`, kế thừa `Project`.

---

## 3. Lệnh xem Log & Rollback nếu lỗi
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
tail -f logs/discord_bot.log logs/changes.jsonl

# Hoàn tác các thẻ Notion vừa tạo/sửa thử
.venv/bin/python scripts/undo_changes.py --since 2026-12-08T13:50 --dry-run

# Rollback mã nguồn về cuối Phase 1 (v2-phase-1-done)
bash scripts/rollback.sh v2-phase-1-done --dry-run
bash scripts/rollback.sh v2-phase-1-done
```
