# Checklist Kiểm thử Thực tế Phase 4 trên Điện thoại (`LIVE_TEST_phase4`)

Kiểm thử **Bảng điều khiển Chốt sổ 22:45 tương tác theo Thread (`#chốt-sổ`)**.

---

## 1. Các bước bấm thử
1. Chạy thử chốt sổ đẩy vào Discord outbox:
   ```bash
   cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
   .venv/bin/python scripts/eod_reconcile.py --no-dialog --force
   ```
   *(File Markdown `logs/eod_report_YYYY-MM-DD.md` vẫn được xuất như v1.4).*
2. Mở kênh `#chốt-sổ` trên Discord:
   - Bot tạo đúng **1 Thread** tên **`Chốt sổ dd/mm`** (chạy `--force` lần 2 trong ngày sẽ gửi tiếp vào đúng thread đó, không tạo thread trùng).
   - Bên trong Thread có đủ 4 khối:
     1. **Tổng quan:** số việc Tầng 1, Tầng 2, `pending_check`, đã xong hôm nay, tổng phút cần bù 48h vs phút trống 48h.
     2. **Chưa xác nhận:** thẻ 3 nút cho từng việc `pending_check`.
     3. **Tầng 1:** thẻ đề xuất khung giờ cho từng việc + nút tổng **`✅ Chốt tất cả gợi ý`**.
        - Bấm lần 1 **`✅ Chốt tất cả gợi ý`**: Bot chỉ hiện danh sách xem trước các sự kiện sẽ tạo (chưa ghi Google Calendar).
        - Bấm lần 2 **`✅ Xác nhận tạo N sự kiện`**: Bot mới tạo các sự kiện `[Bù]` (bỏ qua khung nào vừa hết trống và báo rõ).
     4. **Tầng 2:** bảng danh sách dự phòng kèm menu **`Xin đề xuất cho 1 việc…`**.

---

## 2. Lệnh xem Log & Rollback nếu lỗi
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
tail -f logs/discord_bot.log logs/scheduler.log

# Xóa sự kiện [Bù] vừa tạo thử
.venv/bin/python scripts/cleanup_makeup_events.py --since 2026-12-08T16:00 --dry-run

# Rollback mã nguồn về cuối Phase 3 (v2-phase-3-done)
bash scripts/rollback.sh v2-phase-3-done --dry-run
bash scripts/rollback.sh v2-phase-3-done
```
