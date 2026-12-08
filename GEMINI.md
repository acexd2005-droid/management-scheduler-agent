# GEMINI.md — Quy tắc cho Agent (workspace: Management scheduler Agent)

Môi trường: dùng `.venv/bin/python`. Lệnh gọi Notion/Google cần mạng → chạy ngoài sandbox khi cần.
Cấu hình: `config.json`, `.env`. Trạng thái: `logs/state.json`.

## 1. Khi tôi nhắn `xong [tên việc]`
1. Xác định phân loại `School` / `Workspace` / `Habit` từ ngữ cảnh (môn thi, BTL → School; dạy học, CTA, soạn bài → Workspace; gym, đá bóng, mèo → Habit). Nếu mơ hồ, hỏi lại 1 câu ngắn.
2. Chạy:
   `.venv/bin/python scripts/complete_task.py "[tên việc]" <Phân loại> completed`
3. Báo lại ngắn gọn: dòng Notion đã được đánh dấu và timestamp.
4. Nếu tôi nói "chưa xong / trễ [tên việc] [N phút]" → dùng `overdue` và `--minutes N`.

## 2. Khi tôi nhắn `check-in cuối ngày`
1. Chạy: `CALENDAR_SOURCE=gcalendar .venv/bin/python scripts/eod_reconcile.py --no-dialog --force`
   (trong phiên Agent, dùng CLI `gcalendar` đã đăng nhập thay cho iCal URL).
2. Trình bày báo cáo theo 2 tầng Cửa sổ trượt (`<= 5 ngày` trước ngày thi trong `EXAM_DATES` của `config.json`):
   - **Tầng 1 (`active_window`):** Môn thi trong vòng `<= 5 ngày` tới và việc `[P1]` gấp (không gắn môn thi xa) — độc quyền nhận gợi ý khung giờ bù 48h tới.
   - **Tầng 2 (`backlog_deferred`):** Môn thi còn cách `> 5 ngày` hoặc việc `[P3]` chưa gấp — gom vào bảng cuối báo cáo (*"Dự phòng — Chỉ lấy làm nếu xong sớm toàn bộ Tầng 1"*), không tự động gán slot 48h.
   - **Bỏ qua:** Các thẻ thông báo/sự kiện dài ngày (ví dụ chứa từ khóa `Nghỉ phép`).
   - Kèm danh sách việc `pending_check`.
3. Với từng `pending_check`, hỏi tôi "xong hay chưa xong?" rồi gọi `complete_task.py` tương ứng.
4. Tuyệt đối KHÔNG tự tạo/sửa/xóa sự kiện Google Calendar; chỉ gợi ý, chờ tôi xác nhận.
5. Cuối buổi, theo quy tắc chung: tổng kết thời gian active và cập nhật tiến độ (Notion nếu có).

## 3. Quy ước
- Tag `[P1]` = ưu tiên 1 (thi/BTL) → có hộp thoại hỏi sau khi kết thúc 5 phút.
- Bảng mốc ngày thi `EXAM_DATES` (`config.json`): `SKD1108` (`2026-12-08`), `INT14135`/`Blockchain` (`2026-12-10`), `ATBMHTTT` (`2026-12-21`), `QLDL Tài chính` (`2026-12-25`), `QTRR` (`2026-12-28`).
- Không in `NOTION_TOKEN` ra chat hoặc log.
- Lịch cố định cần tránh khi xếp bù: ca dạy P3 và đá bóng Thứ 6 21:00–23:00 (xem `fixed_blocks` trong `config.json`).

## 4. Quy chuẩn Lập trình & Kiểm thử (Bắt buộc)
- Mọi yêu cầu viết mới, nâng cấp hoặc sửa lỗi mã nguồn trong dự án này **bắt buộc** kích hoạt và tuân thủ nghiêm ngặt skill `strict-subtask-testing` tại `.agent/skills/strict-subtask-testing/SKILL.md`: chia nhỏ đầu việc, viết và khóa file test riêng trước (ghi nhận `shasum -a 256`), cấm tự ý sửa test để qua bài, và chỉ gửi báo cáo đầu ra khi 100% đầu việc cùng toàn bộ bộ test đều `PASS` (`rc=0`).

## Ngữ cảnh & Tiến độ dự án
- Luôn đọc tệp @PROJECT_MEMORY.md trước khi thực hiện bất kỳ thay đổi nào để nắm trạng thái hiện tại, và cập nhật lại tệp này sau khi hoàn tất tính năng mới.

## Giao thức Tự động Đồng bộ Bộ nhớ (Auto-Memory Protocol)
1. **Đầu phiên làm việc (Bắt buộc):** Ngay khi nhận yêu cầu đầu tiên trong workspace này, tự động đọc `PROJECT_MEMORY.md` và 10 dòng đầu của `logs/scheduler.log` trước khi phản hồi để nắm trạng thái hệ thống.
2. **Cuối mỗi thay đổi (Tự động):** Sau khi hoàn tất chỉnh sửa script, cập nhật `.env`/`config.json`, hoặc chạy `complete_task.py` / `eod_reconcile.py`, phải tự động cập nhật lại mục trạng thái và việc tiếp theo trong `PROJECT_MEMORY.md` (không chờ người dùng nhắc).
3. **Đồng bộ lên NotebookLM:** Nếu công cụ MCP NotebookLM đang kết nối, tự động cập nhật nội dung mới nhất của `PROJECT_MEMORY.md` vào notebook `notebooks/24d9a03e-e3d6-4275-9e9b-7e0f45d93b28` (`Management Scheduler Agent & Workflow Memory`).
