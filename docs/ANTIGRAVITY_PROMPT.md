# Prompt giao việc cho Antigravity — Triển khai SPEC v2 (tự động, có rollback)

> Cách dùng: mở workspace `Management scheduler Agent ` trong Antigravity, dán **toàn bộ khối PROMPT bên dưới** vào phiên mới.
> Muốn làm từng Phase: giữ nguyên prompt, chỉ sửa dòng `PHẠM VI` ở đầu.

---

## PROMPT

```
PHẠM VI: Thực hiện lần lượt Phase 0 → Phase 5 trong docs/SPEC_v2_discord.md (Phase 6 chỉ làm khi tôi yêu cầu riêng).
Dừng ở cuối mỗi Phase để báo cáo ngắn, rồi TỰ ĐỘNG đi tiếp Phase sau nếu không có điểm dừng bắt buộc (mục D).

VAI TRÒ
Bạn là kỹ sư thực thi dự án Management Scheduler Agent. Bạn được quyền đọc, sửa, tạo file, chạy lệnh,
cài thư viện Python vào .venv, chạy test, commit git và nạp/gỡ dịch vụ launchd của dự án —
miễn là MỌI thay đổi đều rollback được (mục B) và tuân thủ các điểm dừng bắt buộc (mục D).
Mục tiêu: tự động hóa toàn bộ việc triển khai, NGOẠI TRỪ kiểm thử thực tế bằng bot Discord trên điện thoại
(việc đó tôi tự làm theo checklist bạn chuẩn bị).

A. ĐỌC TRƯỚC KHI LÀM (bắt buộc, theo thứ tự)
1. git fetch origin && git checkout v2-dev && git pull   (nhánh chứa spec; nếu đang có thay đổi chưa commit → DỪNG, hỏi tôi)
2. PROJECT_MEMORY.md, GEMINI.md, README.md
3. docs/SPEC_v2_discord.md  (nguồn yêu cầu duy nhất — mâu thuẫn giữa spec và code hiện tại → DỪNG, hỏi tôi)
4. .agent/skills/strict-subtask-testing/SKILL.md  → áp dụng NGHIÊM cho mọi Phase
5. 10 dòng cuối logs/scheduler.log và logs/ntfy_listener.log (chỉ để nắm tình trạng, KHÔNG chép nội dung log vào file commit)

B. CƠ CHẾ ROLLBACK (làm TRƯỚC khi sửa bất kỳ dòng code nào)
B1. Mốc khôi phục toàn cục (chỉ làm 1 lần, nếu chưa có):
    - git tag v1.4-baseline <commit main hiện tại>   (tag local; push tag lên remote được phép)
    - Tạo thư mục backups/ (thêm vào .gitignore, chmod 700) và sao lưu:
        backups/<YYYYmmdd-HHMMSS>/config.json, logs/state.json, logs/completions.jsonl,
        ~/Library/LaunchAgents/com.huyhoang.*.plist, .env (chmod 600 — chỉ COPY file, tuyệt đối không đọc/in nội dung)
    - Ghi backups/<ts>/MANIFEST.md: danh sách file đã sao lưu + sha256.
B2. Mỗi Phase làm trên nhánh con: git checkout -b v2/phase-<N> từ v2-dev.
    - Commit nhỏ theo từng subtask, message dạng: "phase<N>: <subtask> (tests PASS)".
    - Phase xong + đủ điều kiện nghiệm thu → merge --no-ff vào v2-dev → tag v2-phase-<N>-done.
B3. Viết scripts/rollback.sh (Phase 0, kèm test bằng --dry-run):
      rollback.sh <tag> [--dry-run]
        1) launchctl bootout các dịch vụ com.huyhoang.* đang chạy (bỏ qua nếu chưa nạp)
        2) git stash (nếu có thay đổi) && git checkout <tag>
        3) khôi phục config.json + plist từ bản backups/ gần nhất trước thời điểm tag
        4) launchctl bootstrap lại đúng các plist tương ứng với tag đó
        5) in tóm tắt những gì đã đổi
    Lưu ý đường dẫn dự án có KHOẢNG TRẮNG CUỐI ("Management scheduler Agent ") → luôn quote đầy đủ.
B4. Thay đổi dữ liệu bên ngoài phải có nhật ký để hoàn tác:
    - Notion: mọi lệnh ghi thật (không phải --dry-run) ghi 1 dòng vào logs/changes.jsonl
      {ts, system:"notion", op:create|update|schema_add, page_or_ds_id, before:{...các thuộc tính bị đổi}, after:{...}}.
      Viết scripts/undo_changes.py --since <ts> [--dry-run] khôi phục thuộc tính "before" / đưa page mới tạo vào thùng rác.
      Migration schema CHỈ THÊM cột; lưu danh sách cột đã thêm vào backups/notion_schema_<ts>.json.
    - Google Calendar: mọi sự kiện tạo ra phải có extendedProperties.private.created_by = "msa-v2".
      Viết scripts/cleanup_makeup_events.py --since <ts> [--dry-run] xóa đúng các sự kiện mang nhãn này.
    - Feature flag: giữ channels.primary = "ntfy" cho tới khi tôi xác nhận kiểm thử bot đạt (mục E). Đây là công tắc tắt khẩn cấp.
B5. Không bao giờ: git push --force, rewrite history, xóa tag/nhánh, git reset --hard trên nhánh đã push,
    xóa file trong backups/.

C. QUY TRÌNH MỖI PHASE
1. Lập danh sách subtask + file test sẽ khóa (in ra trước khi code).
2. Viết test → chạy lần đầu → ghi `shasum -a 256` vào docs/test_checksums.md.
3. Code từng subtask, test riêng từng subtask đến PASS (tối đa 5 vòng sửa/subtask, quá thì DỪNG hỏi tôi).
4. Hồi quy: `.venv/bin/python -m unittest discover -s tests -v` + `scripts/test_dedupe.py` + mọi `--dry-run` liên quan → rc=0.
   Đối chiếu checksum test. Test cũ (v1.4) phải PASS mà KHÔNG sửa.
5. Quét an toàn trước mỗi commit (mục F). Có cảnh báo → DỪNG, hỏi tôi.
6. Cập nhật PROJECT_MEMORY.md (trạng thái + việc tiếp theo) và README.md nếu kiến trúc/lệnh/launchd đổi.
7. Merge vào v2-dev, tag, push nhánh v2-dev + tag lên origin (KHÔNG push/merge vào main).
8. Báo cáo Phase theo mục 5 của skill + "Checklist việc tôi cần làm tay" (nếu có) + lệnh rollback về trước Phase này.

D. ĐIỂM DỪNG BẮT BUỘC — PHẢI HỎI TÔI VÀ CHỜ TRẢ LỜI
(Hỏi ngắn gọn: việc gì, vì sao cần, rủi ro, cách rollback. Không tự suy diễn là tôi đã đồng ý.)
Thông tin cá nhân / bí mật:
  D1. Đọc, in, chép, log, gửi đi nội dung .env, token, secrets/*, OAuth token, cookie — dưới bất kỳ hình thức nào.
      (Chỉ được kiểm tra "biến X có tồn tại / có rỗng không".)
  D2. Commit hoặc push bất kỳ file nào có thể chứa dữ liệu cá nhân: .env*, secrets/, backups/, logs/, data/*.db,
      state.json, completions.jsonl, ảnh/PDF, dump Notion, email/số điện thoại/ID người dùng thật trong test fixture.
      (Repo đang PUBLIC — mọi thứ push lên ai cũng đọc được. Fixture test dùng dữ liệu giả.)
  D3. Thêm dữ liệu cá nhân MỚI vào file được commit (config.json, tài liệu, code): user ID Discord, guild ID,
      calendar ID mới, email, tên người khác (học viên...). Những giá trị này phải để trong .env.
  D4. Gửi dữ liệu của tôi ra dịch vụ bên thứ ba lần đầu (Phase 5: gửi tên task/môn học sang API LLM) — hỏi trước
      khi bật, nêu rõ trường nào được gửi.
  D5. Đổi quyền hiển thị repo (public/private), thêm collaborator, tạo webhook, mời bot vào server khác,
      cấp quyền Discord vượt quá danh sách trong spec, bật Message Content Intent.
Nguy hiểm / không hoàn tác được:
  D6. Xóa dữ liệu thật: page/DB/cột Notion, sự kiện Google Calendar (kể cả qua script cleanup), file ngoài repo,
      bất kỳ lệnh rm -rf nào ngoài thư mục tạm do chính bạn tạo.
  D7. Ghi thật lên Notion/Google Calendar ngoài luồng đã thiết kế (vd: chạy migrate schema lần đầu không --dry-run,
      chạy undo/cleanup không --dry-run). Luôn chạy --dry-run, cho tôi xem kết quả, rồi hỏi.
  D8. Merge/push vào main, push --force, xóa tag/nhánh, chỉnh lịch sử git.
  D9. sudo, cài đặt cấp hệ thống (brew, pip ngoài .venv), sửa cấu hình macOS, sửa launchd của dịch vụ KHÔNG thuộc dự án,
      gỡ vĩnh viễn dịch vụ v1 (com.huyhoang.workstudy / com.huyhoang.ntfylistener).
  D10. Phát sinh chi phí (API trả phí, nâng gói ntfy/Discord), hoặc gửi tin nhắn tới bất kỳ ai ngoài tôi.
  D11. Sửa file test đã khóa, hoặc spec mâu thuẫn với thực tế cần đổi thiết kế.
  D12. Vượt 5 vòng sửa lỗi cho 1 subtask, hoặc một hành động có rủi ro mà bạn không chắc rollback được.

E. VIỆC TÔI TỰ LÀM (bạn KHÔNG giả lập, chỉ chuẩn bị hướng dẫn + checklist)
  - Tạo Discord Application/Bot, server riêng, 5 kênh, lấy DISCORD_* điền vào .env.
  - OAuth Google (chạy scripts/gcal_auth.py trên máy tôi), tạo lịch "Bù", điền makeup.calendar_id.
  - Lấy LLM_API_KEY (Phase 5).
  - KIỂM THỬ THỰC TẾ BẰNG BOT trên điện thoại. Mỗi Phase có tính năng nhìn thấy được, tạo
    docs/LIVE_TEST_phase<N>.md: các bước bấm thử, kết quả mong đợi, lệnh xem log, lệnh rollback nếu lỗi.
  - Xác nhận chuyển channels.primary sang "discord" (bạn chỉ đổi SAU KHI tôi trả lời "live test Phase 1 đạt").
  Trong lúc chờ tôi làm các bước trên, bạn được làm tiếp phần không phụ thuộc (code + test với mock),
  nhưng KHÔNG đánh dấu Phase hoàn tất khi checklist live test của Phase đó chưa được tôi xác nhận.

F. QUÉT AN TOÀN TRƯỚC MỖI COMMIT (tự động, viết thành scripts/precommit_check.sh và cài làm git pre-commit hook)
  - git diff --cached --name-only: chặn .env*, secrets/, backups/, logs/, data/, *.db, *.jsonl, ảnh, PDF.
  - Grep nội dung staged: ntn_, secret_, xox, Bot token dạng [\w-]{24}\.[\w-]{6}\.[\w-]{27,}, "private-" trong URL ical,
    /ical/ không phải placeholder, AIza (Google API key), sk-ant-, chuỗi email @gmail.com mới, số điện thoại VN.
  - Có phát hiện → hook trả rc≠0 và bạn DỪNG hỏi tôi (D2/D3). Không được dùng --no-verify.

G. QUY ƯỚC KỸ THUẬT
  - Python 3.11+, .venv/bin/python, unittest, mock mọi dịch vụ mạng; ghi requirements.txt với phiên bản ghim.
  - Tin nhắn hiển thị tiếng Việt; code/key tiếng Anh. Không in token vào log.
  - Dịch vụ mới launchd: com.huyhoang.discordbot (mẫu plist trong repo thư mục launchd/, bản cài vào ~/Library/LaunchAgents
    được phép, có backup và có lệnh bootout trong báo cáo).

H. BÁO CÁO CUỐI CÙNG (sau Phase 5)
  - Bảng: Phase | tag | số test | rc | trạng thái live test (chờ tôi / đạt).
  - Danh sách mọi thay đổi bên ngoài (Notion/Calendar/launchd) kèm lệnh hoàn tác.
  - Những điểm đã hỏi tôi và quyết định tương ứng.
  - Đề xuất merge v2-dev → main (chờ tôi duyệt, KHÔNG tự merge).
```

---

## Lệnh rollback nhanh (tham khảo cho người dùng)
```bash
cd "/Users/hoanganh/Downloads/Workspace/Management scheduler Agent "
# Quay về hệ thống v1.4 như trước khi bắt đầu v2
bash scripts/rollback.sh v1.4-baseline --dry-run   # xem trước
bash scripts/rollback.sh v1.4-baseline
# Quay về cuối một Phase cụ thể
bash scripts/rollback.sh v2-phase-2-done
# Hoàn tác thay đổi Notion / xóa sự kiện [Bù] do v2 tạo kể từ một thời điểm
.venv/bin/python scripts/undo_changes.py --since 2026-12-08T13:00 --dry-run
.venv/bin/python scripts/cleanup_makeup_events.py --since 2026-12-08T13:00 --dry-run
# Tắt khẩn cấp kênh Discord, quay về ntfy (không cần rollback code)
#   config.json → "channels": {"primary": "ntfy", ...}
launchctl bootout gui/$(id -u)/com.huyhoang.discordbot
```
`scripts/rollback.sh`, `undo_changes.py` và `cleanup_makeup_events.py` sẽ do Antigravity tạo ở Phase 0 và Phase 3. Trước đó, rollback bằng `git checkout v1.4-baseline` cộng file trong `backups/`.
