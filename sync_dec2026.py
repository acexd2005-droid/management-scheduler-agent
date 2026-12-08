"""Đồng bộ lịch ôn thi / dạy học / habit tháng 12/2026 vào Notion."""
import os
from datetime import date, timedelta
from notion_client import Client

n = Client(auth=os.environ["NOTION_TOKEN"])
TZ = "+07:00"

SCHOOL = {"ds_proj": "53eaff78-e049-8228-964c-07d4c3f77cc3", "ds_task": "7f7aff78-e049-8288-8bd2-87eb3620863c"}
WORK = {"ds_proj": "8acaff78-e049-83b7-bf0b-875c78fce2ff", "ds_task": "47caff78-e049-82f8-98e4-87918dddcbc5"}
WEEK_TABLE = "42baff78-e049-80c1-80bb-f58fd4f1840f"
HABIT_PAGE = "052aff78-e049-8317-b061-01051bb3111c"


def t(s):
    return [{"type": "text", "text": {"content": s}}]


def dt(d, hm=None, end_hm=None, end_d=None):
    """date object. d='2026-12-08', hm='08:00', end_hm='09:30'."""
    if hm:
        v = {"start": f"{d}T{hm}:00{TZ}"}
        if end_hm:
            v["end"] = f"{end_d or d}T{end_hm}:00{TZ}"
    else:
        v = {"start": d}
        if end_d:
            v["end"] = end_d
    return v


def trash_rows(ds, label):
    ids, c = [], None
    while True:
        q = n.data_sources.query(data_source_id=ds, start_cursor=c, page_size=100)
        ids += [r["id"] for r in q["results"]]
        if not q.get("has_more"):
            break
        c = q["next_cursor"]
    for i in ids:
        n.pages.update(page_id=i, in_trash=True)
    print(f"  [{label}] đã chuyển {len(ids)} dòng mẫu vào thùng rác")


def add_project(space, name, dates, status, priority, summary):
    p = n.pages.create(
        parent={"type": "data_source_id", "data_source_id": space["ds_proj"]},
        properties={
            "Project name": {"title": t(name)},
            "Status": {"status": {"name": status}},
            "Priority": {"select": {"name": priority}},
            "Dates": {"date": dates},
            "Summary": {"rich_text": t(summary)},
        },
    )
    return p["id"]


def add_task(space, proj_id, name, due, priority="Medium", status="Not Started"):
    n.pages.create(
        parent={"type": "data_source_id", "data_source_id": space["ds_task"]},
        properties={
            "Task name": {"title": t(name)},
            "Status": {"status": {"name": status}},
            "Due": {"date": due},
            "Priority": {"select": {"name": priority}},
            "Project": {"relation": [{"id": proj_id}]},
        },
    )


# ============================ A. SCHOOL ============================
def sync_school():
    print("== A. School ==")
    trash_rows(SCHOOL["ds_task"], "Tasks")
    trash_rows(SCHOOL["ds_proj"], "Projects")
    S = SCHOOL

    p = add_project(S, "SKD1108 • Báo cáo & Thi P1", dt("2026-12-03", end_d="2026-12-08"), "In Progress", "High",
                    "Thi 08/12 (08:00–09:30). Nộp 02 quyển báo cáo bản cứng + Phiếu đánh giá có chữ ký gốc tại ca thi; "
                    "tải 2 file PDF lên Drive trong 24h.")
    add_task(S, p, "Hoàn thiện, chuẩn hóa APA 7th, Word (≤40 trang) & in ấn", dt("2026-12-03", end_d="2026-12-07"), "High")
    add_task(S, p, "[THI P1 - SKD1108] Nộp 02 quyển báo cáo + Phiếu đánh giá có chữ ký gốc", dt("2026-12-08", "08:00", "09:30"), "High")
    add_task(S, p, "Tải 2 file PDF lên Drive (trong 24h)", dt("2026-12-08", end_d="2026-12-09"), "High")

    p = add_project(S, "INT14135 • Tiền số & Công nghệ Blockchain", dt("2026-12-08", end_d="2026-12-10"), "Planning", "High",
                    "Thi tự luận 10/12 (08:00–09:30) tại phòng 302-A2.")
    add_task(S, p, "Ôn lý thuyết DeFi/CAP, giải tay Uniswap/Curve/Aave/IL", dt("2026-12-08", end_d="2026-12-09"))
    add_task(S, p, "Thi thử bấm giờ 75p Blockchain", dt("2026-12-09"))
    add_task(S, p, "[THI P1] Tiền số & Công nghệ Blockchain (INT14135) • P.302-A2", dt("2026-12-10", "08:00", "09:30"), "High")

    p = add_project(S, "ATBMHTTT • An toàn & Bảo mật HTTT", dt("2026-12-10", end_d="2026-12-21"), "Planning", "High",
                    "Thi trắc nghiệm 100% ngày 21/12 (15:30–17:00), không tính toán, bám sát giáo trình (trọng số 15/30).")
    add_task(S, p, "Quét toàn bộ 5 chương ATBMHTTT", dt("2026-12-10", end_d="2026-12-16"))
    add_task(S, p, "Luyện trọn bộ ngân hàng trắc nghiệm Ch.1–5", dt("2026-12-10", end_d="2026-12-20"))
    for i, d in enumerate(["2026-12-17", "2026-12-18", "2026-12-20"], 1):
        add_task(S, p, f"Thi thử bấm giờ ATBMHTTT #{i} (15:30–17:00)", dt(d, "15:30", "17:00"))
    add_task(S, p, "[THI P1] An toàn và Bảo mật HTTT (ATBMHTTT) • Trắc nghiệm", dt("2026-12-21", "15:30", "17:00"), "High")

    p = add_project(S, "QLDL Tài chính quy mô lớn", dt("2026-12-10", end_d="2026-12-25"), "Planning", "High",
                    "Thi tự luận 90p ngày 25/12 (08:00–09:30): Vector/PCA/t-SNE, RAG, SLM, Alpaca/yfinance, Redpanda/Flink.")
    add_task(S, p, "Phủ lý thuyết: Vector/PCA/t-SNE, RAG, SLM, Alpaca/yfinance, Redpanda/Flink", dt("2026-12-10", end_d="2026-12-15"))
    add_task(S, p, "Thi thử viết tay QLDL Tài chính #1", dt("2026-12-16"))
    add_task(S, p, "Thi thử viết tay QLDL Tài chính #2", dt("2026-12-20"))
    add_task(S, p, "Tổng duyệt QLDL Tài chính", dt("2026-12-22", end_d="2026-12-24"))
    add_task(S, p, "[THI P1] Quản lý dữ liệu tài chính quy mô lớn • Tự luận 90p", dt("2026-12-25", "08:00", "09:30"), "High")

    p = add_project(S, "QTRR • Quản trị rủi ro tài chính", dt("2026-12-22", "09:00", "17:00", "2026-12-28"), "Planning", "High",
                    "Thi viết tự luận 90p ngày 28/12 (15:30–17:00): 10 câu đề cương + bài tập Tỷ giá, Futures, Miller-Orr, IRS, BSM.")
    add_task(S, p, "Thuộc dàn ý 10 câu tự luận QTRR", dt("2026-12-22", end_d="2026-12-27"))
    add_task(S, p, "Thi thử bấm giờ 90p QTRR: D22 Đề 2", dt("2026-12-25"))
    add_task(S, p, "Thi thử bấm giờ 90p QTRR: D22 Đề 4", dt("2026-12-26"))
    add_task(S, p, "Thi thử bấm giờ 90p QTRR: D21 Đề 4", dt("2026-12-27"))
    add_task(S, p, "[THI P1] Quản trị rủi ro tài chính (QTRR) • Tự luận 90p", dt("2026-12-28", "15:30", "17:00"), "High")

    p1 = add_project(S, "NCKH • phobert_banking_v1", dt("2026-12-03", end_d="2026-12-30"), "In Progress", "Medium",
                     "Sentiment ngân hàng VN (CafeF & Vietstock, max_len=256).")
    add_task(S, p1, "Chạy thực nghiệm & tổng hợp kết quả phobert_banking_v1", dt("2026-12-30"))
    p2 = add_project(S, "NCKH • Mesa 3 ABM", dt("2026-12-03", end_d="2026-12-30"), "In Progress", "Medium",
                     "Mô phỏng truyền dẫn lãi suất & thanh khoản ngân hàng thương mại.")
    add_task(S, p2, "Hoàn thiện Mô phỏng Mesa 3 ABM & tổng hợp kết quả", dt("2026-12-30"))
    add_project(S, "Khóa luận • Micro-credit scoring", dt("2026-12-03", end_d="2026-12-31"), "In Progress", "Medium",
                "Mô hình chấm điểm tín dụng vi mô dùng dữ liệu thay thế (tập D1–D3).")
    print("  School: xong")


# ============================ B. WORKSPACE ============================
def sync_workspace():
    print("== B. Workspace ==")
    trash_rows(WORK["ds_task"], "Tasks")
    trash_rows(WORK["ds_proj"], "Projects")
    W = WORK

    cta = add_project(W, "Dev Intern CTA (P2)", dt("2026-12-03", end_d="2026-12-31"), "Paused", "Medium",
                      "Nghỉ phép đến hết 31/12/2026 để thi cuối kỳ; quay lại lịch cố định T3–T6 đến 15:00 từ tháng 01/2027. "
                      "Tech stack: .NET Framework 4.8, Vue.js, Docker.")
    add_task(W, cta, "Nghỉ phép thi cuối kỳ (đến hết 31/12/2026)", dt("2026-12-03", end_d="2026-12-31"))
    add_task(W, cta, "Quay lại lịch cố định T3–T6 đến 15:00 (từ tháng 01/2027)", dt("2027-01-05"))

    teach = add_project(W, "Giảng dạy tiếng Anh (P3)", dt("2026-12-03", end_d="2026-12-31"), "In Progress", "Medium",
                        "Lịch cố định hằng tuần đến hết 31/12/2026.")
    pipe = add_project(W, "Teaching Pipeline hằng ngày (P3)", dt("2026-12-03", end_d="2026-12-31"), "In Progress", "Medium",
                       "Soạn giáo trình + 2 Handouts IELTS/TOEIC, chạy audit_and_sync.py đồng bộ Google Drive "
                       "(Bản MD & Bản Docs) & chốt sổ Notion.")

    # weekday: Mon=0 ... Sun=6
    weekly = {
        2: [("[P3] Dạy TOEIC 500", "20:00", "21:30")],
        3: [("[P3] Dạy Anh Tuấn 1:1", "18:30", "19:15")],
        4: [("[P3] Dạy Hải Quỳnh 1:1", "14:00", "15:00")],
        5: [("[P3] Dạy Hải Quỳnh 1:1", "08:45", "10:10"), ("[P3] Dạy Anh Tuấn 1:1", "18:30", "19:15")],
        6: [("[P3] Dạy Thuỳ Dương 1:1", "13:00", "14:00"), ("[P3] Dạy TOEIC 500", "20:00", "21:30")],
    }
    d, end = date(2026, 12, 3), date(2026, 12, 31)
    while d <= end:
        ds = d.isoformat()
        for name, a, b in weekly.get(d.weekday(), []):
            add_task(W, teach, name, dt(ds, a, b))
        if ds == "2026-12-03":
            add_task(W, teach, "[P3] Dạy bù TOEIC 500 (thay buổi Thứ 4)", dt(ds, "20:00", "21:30"))
        if d.weekday() == 4:
            add_task(W, pipe, "[P3] Soạn giáo trình + 2 Handouts & audit_and_sync.py (sau giờ đá bóng)", dt(ds, "23:00", "23:30"))
        else:
            add_task(W, pipe, "[P3] Soạn giáo trình + 2 Handouts & audit_and_sync.py", dt(ds, "22:00", "22:45"))
        d += timedelta(days=1)
    print("  Workspace: xong")


# ============================ C. BẢNG TUẦN (General space) ============================
def cell(s):
    return [{"type": "text", "text": {"content": s}}] if s else []


def sync_week_table():
    print("== C. Bảng thời khóa biểu tuần ==")
    rows = []
    c = None
    while True:
        r = n.blocks.children.list(block_id=WEEK_TABLE, start_cursor=c, page_size=100)
        rows += r["results"]
        if not r.get("has_more"):
            break
        c = r["next_cursor"]
    header, old = rows[0], rows[1:]
    for b in old:
        n.blocks.delete(block_id=b["id"])
    print(f"  đã xóa {len(old)} dòng cũ (giữ header)")

    new = [
        ("09:00 – 11:30", ["Deep Work / Ôn thi P1"] * 5 + ["Dạy Hải Quỳnh 1:1 (08:45–10:10)", "Deep Work / Ôn thi P1"]),
        ("14:00 – 17:00", ["Ôn thi P1 / Ca thi chiều (21/12, 28/12)", "Ôn thi P1 / Gym 15:30", "Ôn thi P1 / Gym 15:30",
                           "Ôn thi P1 / Gym 15:30", "Dạy Hải Quỳnh 1:1 (14:00) / Ôn thi", "Gym / Ôn thi",
                           "Dạy Thuỳ Dương 1:1 (13:00) / Ôn thi"]),
        ("18:30 – 21:30", ["Ôn thi / Tự do", "Ôn thi / Tự do", "Dạy TOEIC 500 (20:00–21:30)", "Dạy Anh Tuấn 1:1 (18:30–19:15)",
                           "Đá bóng (21:00–23:00)", "Dạy Anh Tuấn 1:1 (18:30–19:15)", "Dạy TOEIC 500 (20:00–21:30)"]),
        ("22:00 – 23:00", ["Soạn bài & audit_and_sync.py • Chốt sổ"] * 4 + ["23:00–23:30 Soạn bài & Chốt sổ (sau đá bóng)",
                          "Soạn bài & audit_and_sync.py • Chốt sổ", "Soạn bài & audit_and_sync.py • Chốt sổ"]),
    ]
    children = [{"object": "block", "type": "table_row",
                 "table_row": {"cells": [cell(slot)] + [cell(x) for x in vals]}} for slot, vals in new]
    n.blocks.children.append(block_id=WEEK_TABLE, children=children, after=header["id"])
    print("  đã thêm 4 khung nhịp sinh học mới")


# ============================ D. HABIT TRACKER ============================
def sync_habit_page():
    print("== D. Habit Tracker page ==")
    def b(typ, s):
        return {"object": "block", "type": typ, typ: {"rich_text": t(s)}}
    n.blocks.children.append(block_id=HABIT_PAGE, children=[
        {"object": "block", "type": "divider", "divider": {}},
        b("heading_2", "Thói quen tháng 12/2026"),
        b("bulleted_list_item", "⚽ Đá bóng cố định: Tối Thứ 6 21:00–23:00 (04/12, 11/12, 18/12, 25/12)"),
        b("bulleted_list_item", "💪 Gym / Thể thao (Push / Pull / Leg): từ 10:00 sáng trở đi; khung 15:30–16:45 các ngày không trùng ca thi chiều"),
        b("bulleted_list_item", "🐈 Boss mèo đực 5kg: hạt Royal Canin Urinary S/O + Mr.Vet T3 Urinary Care, kết hợp pate tự nấu (thịt lợn + bí đỏ + gan gà)"),
    ])
    print("  đã thêm ghi chú (không đụng vào dữ liệu Habit Tracker cũ)")


if __name__ == "__main__":
    sync_school()
    sync_workspace()
    sync_week_table()
    sync_habit_page()
    print("HOÀN TẤT")
