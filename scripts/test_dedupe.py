"""Kiểm thử nhánh dedupe của mark_overdue bằng Notion client giả (không gọi API, không ghi gì)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)) + "/scripts")
import complete_task as ct


def row(name, rid="row1"):
    return {"id": rid, "properties": {"Task name": {"type": "title", "title": [{"plain_text": name}]}}}


class FakeDS:
    def __init__(self, rows): self.rows = rows
    def query(self, **kw): return {"results": self.rows, "has_more": False}


class FakeNotion:
    def __init__(self, rows): self.data_sources = FakeDS(rows)


# 1) đã có task mở trùng tên -> chỉ cập nhật
n1 = FakeNotion([row("[Quá hạn - Cần xếp bù] Thi thử ATBMHTTT #2"), row("Task thường khác")])
print("CASE tồn tại  :", ct.mark_overdue(n1, "Thi thử ATBMHTTT #2", "School", 90, "t", True))
# 2) gần khớp (đã bỏ bớt/ thêm chữ) -> vẫn coi là tồn tại
n2 = FakeNotion([row("[Quá hạn - Cần xếp bù] Thi thử ATBMHTTT #2 (15:30–17:00)")])
print("CASE gần khớp :", ct.mark_overdue(n2, "Thi thử ATBMHTTT #2", "School", 90, "t", True))
# 3) chỉ có task thường trùng tên nhưng KHÔNG có tiền tố -> tạo mới
n3 = FakeNotion([row("Thi thử ATBMHTTT #2")])
print("CASE không tiền tố:", ct.mark_overdue(n3, "Thi thử ATBMHTTT #2", "School", 90, "t", True))
# 4) khác hẳn -> tạo mới
n4 = FakeNotion([row("[Quá hạn - Cần xếp bù] Dạy TOEIC 500")])
print("CASE khác tên :", ct.mark_overdue(n4, "Thi thử ATBMHTTT #2", "School", 90, "t", True))
