---
name: strict-subtask-testing
description: Bắt buộc chia nhỏ tác vụ lập trình, tạo file test độc lập, cấm tự ý sửa test để qua bài, và chỉ được gửi báo cáo đầu ra sau khi toàn bộ đầu việc nhỏ cùng bộ test đều PASS hoàn toàn. Kích hoạt cho mọi yêu cầu viết mới, nâng cấp hoặc sửa lỗi mã nguồn.
---

# Strict Subtask Testing & Output Gate

Quy trình kiểm soát chất lượng bắt buộc nhằm ngăn agent báo cáo sớm, sửa code thiếu kiểm chứng hoặc gian lận bằng cách nới lỏng test case.

## 1. Các nguyên tắc bất di bất dịch (Hard Rules)

1. **Tách biệt file test (Strict Test Isolation):**
   - Mọi kịch bản kiểm thử bắt buộc phải viết trong **file test riêng biệt** (ví dụ: `tests/test_<tên_tính_năng>.py` hoặc `scripts/test_<tên_tính_năng>.py`), tuyệt đối không trộn mã test vào file mã nguồn chính.
2. **Cấm tự ý sửa file test (Immutable Test Policy):**
   - Sau khi đã viết xong file test dựa trên yêu cầu ban đầu và chạy kiểm tra lần đầu, file test được coi là **ĐÃ KHÓA (LOCKED)**.
   - Khi test bị **FAIL**, agent **CHỈ ĐƯỢC SỬA MÃ NGUỒN CHÍNH** để đáp ứng test.
   - **Nghiêm cấm:** Sửa lại assertion/kết quả kỳ vọng, comment/xóa test case đang lỗi, thêm cờ bỏ qua (`skip`/`xfail`), hoặc nới lỏng mock để ép test thành PASS.
   - *Ngoại lệ duy nhất:* Nếu test lỗi do sai cú pháp rõ ràng hoặc mâu thuẫn trực tiếp với yêu cầu gốc của người dùng, agent **phải dừng lại, báo cáo rõ dòng nào sai và xin xác nhận** trước khi chạm vào file test.
3. **Cổng kiểm duyệt đầu ra (Zero-Leak Output Gate):**
   - **KHÔNG** gửi báo cáo hoàn thành hay output cuối cùng cho người dùng khi vẫn còn bất kỳ đầu việc nhỏ nào chưa xong hoặc còn bất kỳ test case nào FAIL.
   - Không được suy đoán "code trông đã đúng" — mọi khẳng định hoàn thành phải kèm log chạy lệnh thực tế có mã thoát `rc=0`.
4. **Tự quyết trong vòng lặp sửa lỗi (Autonomy):**
   - Được phép tự động lặp chu trình `Sửa mã nguồn -> Chạy test -> Đọc traceback -> Sửa tiếp` tối đa **5 lần** cho mỗi đầu việc nhỏ mà không dừng lại hỏi xác nhận.
   - Chỉ dừng lại hỏi người dùng khi: vượt quá 5 lần sửa vẫn FAIL, cần sửa file test đã khóa, hoặc gặp thao tác xóa dữ liệu không thể hoàn tác / rủi ro lộ thông tin trong `.env`.

---

## 2. Quy trình thực thi 5 bước bắt buộc

### Bước 1: Phân rã đầu việc nhỏ (Subtask Decomposition)
- Tách yêu cầu lớn thành danh sách các đầu việc nhỏ độc lập (Subtask 1, Subtask 2, ...).
- Xác định rõ đầu vào, đầu ra kỳ vọng và trường hợp biên (edge cases) cho từng đầu việc trước khi viết code.

### Bước 2: Viết & Khóa file test riêng (Write & Lock Tests)
- Tạo file test riêng phủ đủ 3 nhóm cho từng đầu việc nhỏ:
  1. **Happy path:** Luồng hoạt động chuẩn.
  2. **Edge cases:** Dữ liệu rỗng, trùng lặp, giá trị biên.
  3. **Error / Fallback handling:** Lỗi kết nối, thiếu trường dữ liệu, timeout.
- Chạy `shasum -a 256 <đường_dẫn_file_test>` để ghi nhận mã kiểm chứng (checksum) trạng thái khóa của file test.

### Bước 3: Triển khai & Tự kiểm thử cuốn chiếu (Implement & Verify Loop)
Thực hiện tuần tự từng đầu việc nhỏ một:
1. Viết/sửa mã nguồn chính cho **Subtask $i$**.
2. Chạy riêng nhóm test của **Subtask $i$** (ví dụ `pytest <file_test> -k <subtask_i>` hoặc `python3 -m unittest ...`).
3. Nếu **FAIL**: Đọc lỗi, chỉ sửa mã nguồn chính, rồi chạy lại. Không chuyển sang Subtask $i+1$ cho đến khi Subtask $i$ đạt **PASS**.

### Bước 4: Kiểm thử hồi quy & Xác minh không sửa test (Full Regression & Integrity Check)
Sau khi hoàn thành toàn bộ các đầu việc nhỏ:
1. Chạy **toàn bộ bộ test** (gồm cả file test mới lẫn các file test cũ hiện có trong dự án) và chạy kiểm thử `--dry-run` (nếu dự án có hỗ trợ).
2. Chạy lại `shasum -a 256 <đường_dẫn_file_test>` và đối chiếu với mã kiểm chứng ở Bước 2 để chắc chắn file test **không bị chỉnh sửa** trong suốt quá trình sửa lỗi.
3. Kiểm tra `git status` và `git diff --stat` để đảm bảo không để sót file tạm hay in lộ bí mật (`.env`).

### Bước 5: Gửi Output cuối cùng (Final Delivery)
Chỉ khi Bước 4 đạt **100% PASS** và mã kiểm chứng file test trùng khớp hoàn toàn, mới tổng hợp và gửi 1 báo cáo duy nhất cho người dùng theo cấu trúc:
1. **Checklist các đầu việc nhỏ đã hoàn thành.**
2. **Tóm tắt thay đổi (`git diff --stat`).**
3. **Bằng chứng kiểm thử:** Lệnh đã chạy, số test PASS/FAIL, mã thoát `rc=0`, và kết quả `--dry-run` (nếu có).
4. **Xác nhận toàn vẹn test:** Đường dẫn file test riêng và xác nhận checksum không thay đổi kể từ lúc khóa.
