# Checklist Kiểm thử Thực tế Phase 3 trên Điện thoại (`LIVE_TEST_phase3`)

Kiểm thử luồng **Đề xuất khung giờ bù → Bấm chọn → Tạo sự kiện `[Bù]` trên Google Calendar → Khép vòng hậu kiểm**.

---

## 1. Các bước bấm thử
1. Hoàn tất thiết lập OAuth theo `docs/SETUP_GOOGLE.md` và kiểm tra:
   ```bash
   cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
   .venv/bin/python scripts/gcal_auth.py --dry-run
   ```
2. Mở kênh `#xếp-bù` trên Discord (hoặc gõ lệnh slash `/xepbu`):
   - Bot gửi thẻ **`📅 Đề xuất giờ bù`** kèm tối đa 3 nút khung giờ (`Hôm nay ...`, `Mai ...`) và 3 nút điều khiển (`🔁 Gợi ý khác`, `⏭️ Để 22:45 chốt`, `🗑️ Bỏ việc này`).
3. **Thử bấm `🔁 Gợi ý khác`:** Bot đổi sang bộ khung giờ mới không trùng các khung vừa hiện.
4. **Thử bấm chọn 1 khung giờ:**
   - Bot kiểm tra lại FreeBusy, tạo sự kiện `[Bù][P1 - ...]` trên lịch `Bù` (mang nhãn `extendedProperties.private.created_by = "msa-v2"`), cập nhật Notion `Makeup status = Scheduled`, `Makeup attempts += 1`, và đổi tin nhắn sang `✅ Đã chốt lịch bù` kèm nút **`↩️ Hủy lịch này`**.
5. **Thử bấm `↩️ Hủy lịch này`:**
   - Sự kiện `[Bù]` bị xóa khỏi Google Calendar, thẻ Notion quay về `Makeup status = Queued` (số `Makeup attempts` giữ nguyên).

---

## 2. Lệnh xem Log & Rollback / Dọn sự kiện `[Bù]`
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
tail -f logs/discord_bot.log logs/changes.jsonl

# Xem trước & xóa toàn bộ sự kiện [Bù] do v2 tạo kể từ một thời điểm (chỉ xóa created_by=msa-v2)
.venv/bin/python scripts/cleanup_makeup_events.py --since 2026-12-08T14:00 --dry-run

# Rollback mã nguồn về cuối Phase 2 (v2-phase-2-done)
bash scripts/rollback.sh v2-phase-2-done --dry-run
bash scripts/rollback.sh v2-phase-2-done
```
