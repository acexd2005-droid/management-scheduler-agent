import os
from notion_client import Client

notion = Client(auth=os.environ["NOTION_TOKEN"])

# Cả hai bản đều nằm trong Huy Hoàng’s Space (đã kiểm tra) -> cập nhật cả hai
DATA_SOURCES = {
    "A (Kì 1 năm 4)": "4f7aff78-e049-822a-bfb9-077f2ec912c8",
    "B (Kì 2 năm 3)": "feaaff78-e049-831e-a936-074022ed30d2",
}

ROWS = [
    ("Thi cuối kỳ: An toàn thông tin", "2026-12-21", "Exam", "An toàn thông tin", "15/30",
     "Đề trắc nghiệm 100%, không tính toán, bám sát tài liệu"),
    ("Thi cuối kỳ: AI / NLP (Tự luận)", "2026-12-25T08:00:00+07:00", "Exam", "AI / NLP (RAG & SLM)", None,
     "Thi tự luận lúc 8h00 sáng — Trọng tâm RAG & Small Language Models"),
    ("Thi cuối kỳ: Môn Chuyên ngành", "2026-12-28T15:30:00+07:00", "Exam", "Chuyên ngành", None,
     "Ca thi lúc 15h30 chiều"),
    ("Mốc ôn tập & ghép bài SKD1108", "2026-12-06", "Assignment", "SKD1108", None,
     "Hoàn chỉnh nội dung và rà soát khớp nối"),
    ("Ôn tập QLDL Tài chính & INT14135", "2026-12-10", "Important date", "QLDL Tài chính", None,
     "Tổng hợp lý thuyết và luyện giải đề"),
    ("Hoàn thiện mô hình phobert_banking_v1 & Mesa 3 ABM", "2026-12-30", "Task", "NCKH", None,
     "Chạy thực nghiệm và tổng hợp kết quả cuối tháng 12"),
]


def txt(s):
    return [{"type": "text", "text": {"content": s}}]


for label, ds in DATA_SOURCES.items():
    print(f"=== Bản {label} ds={ds} ===")
    ids, cursor = [], None
    while True:
        q = notion.data_sources.query(data_source_id=ds, start_cursor=cursor, page_size=100)
        ids += [r["id"] for r in q["results"]]
        if not q.get("has_more"):
            break
        cursor = q["next_cursor"]
    print(f"  Xoá (archive) {len(ids)} dòng cũ...")
    for i in ids:
        notion.pages.update(page_id=i, in_trash=True)

    print("  Nạp dòng mới...")
    for name, date, task, course, weight, notes in ROWS:
        props = {
            "Name": {"title": txt(name)},
            "Dates": {"date": {"start": date}},
            "Task": {"multi_select": [{"name": task}]},
            "Course": {"select": {"name": course}},
            "Status": {"checkbox": False},
            "Notes": {"rich_text": txt(notes)},
        }
        if weight:
            props["Weighting"] = {"rich_text": txt(weight)}
        notion.pages.create(parent={"type": "data_source_id", "data_source_id": ds}, properties=props)
        print("   +", name)

    q = notion.data_sources.query(data_source_id=ds, page_size=100)
    print(f"  Kiểm tra: còn {len(q['results'])} dòng (mong đợi {len(ROWS)})")
