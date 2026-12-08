import os
from notion_client import Client

# ==============================================================================
# CẤU HÌNH KẾT NỐI
# ==============================================================================
NOTION_TOKEN = os.getenv("NOTION_TOKEN", "ntn_YOUR_INTEGRATION_SECRET_HERE")
PARENT_PAGE_ID = os.getenv("PARENT_PAGE_ID", "YOUR_TARGET_PAGE_ID_HERE")
PAGE_TITLE = "Command Center • Công việc, Học tập & Thói quen"

notion = Client(auth=NOTION_TOKEN)


# ------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------
def rt(text, color=None, bold=False, italic=False, code=False):
    ann = {"bold": bold, "italic": italic, "code": code}
    if color:
        ann["color"] = color
    return {"type": "text", "text": {"content": text}, "annotations": ann}


def callout(text, emoji, color, badge=None):
    parts = [rt(text, bold=True)]
    if badge:
        parts.append(rt("   " + badge, code=True))
    return {
        "object": "block", "type": "callout",
        "callout": {"rich_text": parts, "icon": {"type": "emoji", "emoji": emoji}, "color": color},
    }


def paragraph(parts):
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": parts}}


def bullet(text):
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": [rt(text)]}}


def link_page(pid):
    return {"object": "block", "type": "link_to_page",
            "link_to_page": {"type": "page_id", "page_id": pid}}


def divider():
    return {"object": "block", "type": "divider", "divider": {}}


def cell(text, color=None, bold=False):
    return [rt(text, color=color, bold=bold)] if text else []


def table(rows, width):
    return {
        "object": "block", "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": True,
            "has_row_header": False,
            "children": [
                {"object": "block", "type": "table_row", "table_row": {"cells": r}} for r in rows
            ],
        },
    }


def column(children):
    return {"object": "block", "type": "column", "column": {"children": children}}


def column_list(cols):
    return {"object": "block", "type": "column_list", "column_list": {"children": cols}}


def create_db(**kwargs):
    """Notion API mới: properties nằm trong initial_data_source."""
    props = kwargs.pop("properties")
    db = notion.databases.create(**kwargs, initial_data_source={"properties": props})
    db["data_source_id"] = db["data_sources"][0]["id"]
    return db


def trash_old_pages():
    """Đưa các trang Command Center cũ (do script tạo trước đó) vào thùng rác."""
    res = notion.search(query="Command Center", filter={"property": "object", "value": "page"})
    pid_norm = PARENT_PAGE_ID.replace("-", "")
    for p in res.get("results", []):
        parent = p.get("parent", {})
        if parent.get("type") != "page_id" or parent["page_id"].replace("-", "") != pid_norm:
            continue
        title = "".join(t.get("plain_text", "") for t in p["properties"].get("title", {}).get("title", []))
        if title.startswith("Command Center") and not p.get("in_trash"):
            notion.pages.update(page_id=p["id"], in_trash=True)
            print("   đã xoá bản cũ:", p["id"])


# ------------------------------------------------------------------------------
# Dữ liệu mẫu (theo thiết kế đã thống nhất)
# ------------------------------------------------------------------------------
DAYS = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6"]

# (khung giờ, [(text, màu) x5])
SCHEDULE = [
    ("9:00–11:30", [
        ("Deep Work\nÔn ATTT", "orange_background"),
        ("Deep Work\nPhoBERT", "yellow_background"),
        ("Deep Work\nRAG/SLM", "green_background"),
        ("Deep Work\nMesa 3", "orange_background"),
        ("Deep Work\nÔn 28/12", "yellow_background"),
    ]),
    ("11:30–14:00", [
        ("Gym: Push\n(Từ 10h+)", "yellow_background"),
        ("Nghỉ ngơi\nChăm mèo", "orange_background"),
        ("Gym: Pull\n(Từ 10h+)", "yellow_background"),
        ("Nghỉ ngơi\nChăm mèo", "orange_background"),
        ("Gym: Legs\n(Từ 10h+)", "yellow_background"),
    ]),
    ("14:00–17:00", [
        ("Slide ATTT\nPhần KT", "pink_background"),
        ("Code ABM\nThanh khoản", "blue_background"),
        ("Tự luận\nSLM Notes", "purple_background"),
        ("Đề cương\nD1–D3", "blue_background"),
        ("Chương 1–2\nMôn 28/12", "purple_background"),
    ]),
    ("19:30–21:00", [
        ("Dạy IELTS\nOnline", "blue_background"),
        ("Dạy Lớp 30B", "blue_background"),
        ("Dạy TOEIC 500", "blue_background"),
        ("Dạy bù\nTOEIC 500", "blue_background"),
        ("Dạy IELTS\nKèm 1-1", "blue_background"),
    ]),
    ("21:00–23:00", [
        ("Soạn bài &\nAudit 22h", "pink_background"),
        ("Soạn bài &\nAudit 22h", "pink_background"),
        ("Soạn bài &\nAudit 22h", "pink_background"),
        ("Soạn bài &\nAudit 22h", "pink_background"),
        ("⚽ Đá bóng\n21h–23h", "green_background"),
    ]),
]

# (nhiệm vụ, hoàn thành, phân loại, hạn chót)
TASKS = [
    ("Ôn kỹ phần Kỹ thuật & đề Trắc nghiệm ATTT (15/30)", False, "School", "21/12 (0–18)"),
    ("Hệ thống hóa Tự luận AI/NLP: RAG & SLM", False, "School", "25/12 (08:00)"),
    ("Chia 6 chương ôn môn Chuyên ngành ca 15h30", False, "School", "28/12 (15:30)"),
    ("Soạn giáo án IELTS + 2 Handouts & chạy audit_and_sync.py", True, "Workspace", "Hôm nay 22:00"),
    ("Dạy bù lớp TOEIC 500 tối T5 & tổng kết lớp 30B", False, "Workspace", "Thứ 5 19:30"),
    ("Fine-tune phobert_banking_v1 (max_len=256) & ABM Mesa 3", False, "School", "Tuần này"),
    ("Tập Gym Push/Pull/Leg & chuẩn bị pate Boss mèo 5kg", True, "Habit", "Hôm nay"),
]
CAT_COLOR = {"School": "green_background", "Workspace": "blue_background", "Habit": "pink_background"}

HABIT_DAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
HABITS = [
    ("Tập Gym (Push / Pull / Leg)", [1, 0, 1, 0, 1, 0, 0]),
    ("Deep Work sáng (9:00–11:30)", [1, 1, 1, 1, 0, 0, 0]),
    ("Soạn bài & audit_and_sync.py (22h)", [1, 1, 1, 1, 0, 0, 0]),
    ("Chăm Boss mèo 5kg (S/O + Pate)", [1, 1, 1, 1, 1, 0, 0]),
    ("Đọc paper / Code Python Mesa 3", [1, 1, 0, 1, 0, 0, 0]),
]

CLASSES = [
    ("🛡️ An toàn thông tin", "21/12", "red"),
    ("🤖 Tự luận RAG/SLM", "25/12", "purple"),
    ("💻 Chuyên ngành 15h30", "28/12", "blue"),
    ("📈 phobert_banking_v1", "", "red"),
    ("🏦 Mesa 3 ABM Ngân hàng", "", "green"),
    ("📊 Khóa luận D1–D3", "", "orange"),
]


def build_command_center():
    print("0/6 Dọn bản Command Center cũ (nếu có)...")
    trash_old_pages()

    print("1/6 Đang khởi tạo trang chính Command Center...")
    main_page = notion.pages.create(
        parent={"type": "page_id", "page_id": PARENT_PAGE_ID},
        icon={"type": "emoji", "emoji": "✍️"},
        cover={"type": "external", "external": {
            "url": "https://images.unsplash.com/photo-1499750310107-5fef28a66643?auto=format&fit=crop&w=1600&q=80"}},
        properties={"title": [rt(PAGE_TITLE)]},
        children=[
            paragraph([rt("Hoàng Tiến Huy • Năm 4 FinTech PTIT • Giảng viên IELTS/TOEIC • "
                          "Dev Intern CTA (Nghỉ phép T12) → Upcoming BA SHB", color="gray")]),
        ],
    )
    main_id = main_page["id"]

    print("2/6 Đang tạo các trang không gian con...")
    spaces = [
        ("School (PTIT & NCKH)", "🎓", [
            callout("Lịch thi cuối kỳ PTIT (12/2026) • Mục tiêu A+", "🎯", "blue_background", "GPA 3.31"),
            bullet("21/12: An toàn thông tin (Trắc nghiệm 15/30 - Không tính toán)"),
            bullet("25/12 (08:00): AI / NLP Tự luận (RAG & Small Language Models)"),
            bullet("28/12 (15:30): Môn chuyên ngành (Luyện đề từ con số 0)"),
            callout("Dự án Nghiên cứu & Khóa luận", "🔬", "purple_background"),
            bullet("phobert_banking_v1: Sentiment ngân hàng VN (CafeF & Vietstock, max_len=256)"),
            bullet("Mesa 3 ABM: Mô phỏng truyền dẫn lãi suất & thanh khoản ngân hàng"),
            bullet("Khóa luận: Micro-credit scoring dữ liệu thay thế (Tập D1–D3)"),
        ]),
        ("Workspace (Dạy học, Dev & BA)", "💼", [
            callout("Giảng dạy Online (IELTS / TOEIC)", "📚", "orange_background"),
            bullet("Lịch cố định tối: IELTS / TOEIC (19:30–21:30) | Lớp 30B (Buổi cuối)"),
            bullet("Lớp TOEIC 500: Học bù tối Thứ 5 (Lịch gốc Thứ 4 & Chủ nhật)"),
            bullet("22:00–23:00 hằng ngày: Soạn giáo trình + 2 Handouts & chạy audit_and_sync.py"),
            callout("Dev Intern (CTA) & Lộ trình BA SHB", "💻", "green_background", "IELTS • CTA • SHB"),
            bullet("CTA Intern: Đang nghỉ phép hết T12 ôn thi (.NET 4.8 / Toyota.AppealBoard, Vue.js)"),
            bullet("SHB Business Analyst: Chuẩn bị hồ sơ & kiến thức Domain Banking sau tốt nghiệp"),
        ]),
        ("Habit (Gym P/P/L & Chăm mèo)", "🎯", [
            callout("Vận động & Thể lực", "🏋️", "pink_background", "Gym & Boss 5kg"),
            bullet("Gym Push / Pull / Leg: Tập khung từ 10:00 sáng trở đi (các ngày trống lịch thi)"),
            bullet("Đá bóng cố định: Tối Thứ 6 (21:00–23:00)"),
            callout("Chăm sóc Boss Mèo (Đực 5kg)", "🐈", "yellow_background"),
            bullet("Hạt khô: Royal Canin Urinary S/O + Mr.Vet T3 Urinary Care"),
            bullet("Pate tự nấu: Thịt lợn + Bí đỏ + Gan gà"),
        ]),
        ("Database & Formula 2.0", "⚙️", [
            callout("Database & Formula 2.0", "⚙️", "gray_background"),
            paragraph([rt("Khu vực ghi chú công thức Notion & cấu trúc database.", color="gray")]),
        ]),
    ]
    page_ids = []
    for title, emoji, blocks in spaces:
        pg = notion.pages.create(
            parent={"type": "page_id", "page_id": main_id},
            icon={"type": "emoji", "emoji": emoji},
            properties={"title": [rt(title)]},
            children=blocks,
        )
        page_ids.append(pg["id"])
    school_id, work_id, habit_id, formula_id = page_ids

    print("3/6 Đang dựng bố cục 3 cột...")
    nav_blocks = [
        callout("Điều hướng", "🧭", "purple_background"),
        link_page(main_id),
        link_page(school_id),
        link_page(work_id),
        link_page(habit_id),
        link_page(formula_id),
        paragraph([]),
        callout("Lớp học & Dự án (Class)", "🏫", "blue_background"),
    ]
    for name, date, color in CLASSES:
        parts = [rt(name, color=color, bold=True)]
        if date:
            parts.append(rt("   " + date, color="gray"))
        nav_blocks.append(paragraph(parts))

    res = notion.blocks.children.append(
        block_id=main_id,
        children=[column_list([
            column(nav_blocks),
            column([callout("Lịch trình (Schedule)", "🗓️", "green_background", "Deep Work + Fixed")]),
            column([callout("Nhiệm vụ & Ôn thi (To-Do)", "📝", "orange_background", "2/7 xong")]),
        ])],
    )
    cl_id = res["results"][0]["id"]
    col_ids = [c["id"] for c in notion.blocks.children.list(block_id=cl_id)["results"]]

    # --- Cột 2: Lịch trình dạng bảng ---
    sched_rows = [[cell("Time", bold=True)] + [cell(d, bold=True) for d in DAYS]]
    for slot, items in SCHEDULE:
        sched_rows.append([cell(slot, color="gray")] + [cell(t, color=c) for t, c in items])
    notion.blocks.children.append(block_id=col_ids[1], children=[
        table(sched_rows, 6),
        paragraph([rt("🚗 Khung 17:00–18:00: Tránh kẹt xe giờ cao điểm    CTA: Nghỉ phép T12", color="gray")]),
        paragraph([rt("👉 Gõ /linked chọn DB_Schedule để thay bằng bảng database", italic=True, color="gray")]),
    ])

    # --- Cột 3: To-Do + Habit dạng bảng ---
    task_rows = [[cell("☑", bold=True), cell("Nhiệm vụ", bold=True), cell("Phân loại", bold=True), cell("Hạn chót", bold=True)]]
    for title, done, cat, due in TASKS:
        task_rows.append([
            cell("☑" if done else "☐"),
            [rt(title, color="gray" if done else None)] if not done else [
                {"type": "text", "text": {"content": title}, "annotations": {"strikethrough": True, "color": "gray"}}],
            cell(cat, color=CAT_COLOR[cat], bold=True),
            cell(due),
        ])
    habit_rows = [[cell("Thói quen hằng ngày", bold=True)] + [cell(d, bold=True) for d in HABIT_DAYS]]
    for name, states in HABITS:
        habit_rows.append([cell(name)] + [cell("☑" if s else "☐") for s in states])

    notion.blocks.children.append(block_id=col_ids[2], children=[
        table(task_rows, 4),
        paragraph([rt("👉 Gõ /linked chọn DB_Master_Tasks để thêm/tick nhiệm vụ trực tiếp", italic=True, color="gray")]),
        callout("Thói quen (Habit Tracker)", "🎯", "pink_background", "54% tuần"),
        table(habit_rows, 8),
        paragraph([rt("👉 Gõ /linked chọn DB_Habits để tick thói quen trực tiếp", italic=True, color="gray")]),
    ])

    print("4/6 Đang dựng 3 thẻ 'Mở không gian' ở cuối trang...")
    notion.blocks.children.append(block_id=main_id, children=[
        divider(),
        column_list([
            column([callout("Mở không gian", "🎓", "purple_background", "GPA 3.31"), link_page(school_id)]),
            column([callout("Mở không gian", "💼", "green_background", "IELTS • CTA • SHB"), link_page(work_id)]),
            column([callout("Mở không gian", "🎯", "pink_background", "Gym & Boss 5kg"), link_page(habit_id)]),
        ]),
        divider(),
        callout("Database gốc (dùng /linked để hiển thị trong các cột phía trên)", "🗄️", "gray_background"),
    ])

    print("5/6 Đang khởi tạo 3 Database gốc (Schedule, Master Tasks, Habits)...")
    # DB_Schedule
    db_s = create_db(
        parent={"type": "page_id", "page_id": main_id},
        title=[rt("DB_Schedule")], is_inline=True,
        properties={"Time": {"title": {}}, **{d: {"rich_text": {}} for d in DAYS}},
    )
    for slot, items in SCHEDULE:
        notion.pages.create(
            parent={"type": "data_source_id", "data_source_id": db_s["data_source_id"]},
            properties={
                "Time": {"title": [rt(slot)]},
                **{d: {"rich_text": [rt(t.replace("\n", " "))]} for d, (t, _) in zip(DAYS, items)},
            },
        )

    # DB_Master_Tasks
    db_t = create_db(
        parent={"type": "page_id", "page_id": main_id},
        title=[rt("DB_Master_Tasks")], is_inline=True,
        properties={
            "Nhiệm vụ": {"title": {}},
            "Hoàn thành": {"checkbox": {}},
            "Phân loại": {"select": {"options": [
                {"name": "School", "color": "green"},
                {"name": "Workspace", "color": "blue"},
                {"name": "Habit", "color": "pink"},
            ]}},
            "Hạn chót": {"rich_text": {}},
        },
    )
    for title, done, cat, due in TASKS:
        notion.pages.create(
            parent={"type": "data_source_id", "data_source_id": db_t["data_source_id"]},
            properties={
                "Nhiệm vụ": {"title": [rt(title)]},
                "Hoàn thành": {"checkbox": done},
                "Phân loại": {"select": {"name": cat}},
                "Hạn chót": {"rich_text": [rt(due)]},
            },
        )

    # DB_Habits
    db_h = create_db(
        parent={"type": "page_id", "page_id": main_id},
        title=[rt("DB_Habits")], is_inline=True,
        properties={"Thói quen hằng ngày": {"title": {}}, **{d: {"checkbox": {}} for d in HABIT_DAYS}},
    )
    for name, states in HABITS:
        notion.pages.create(
            parent={"type": "data_source_id", "data_source_id": db_h["data_source_id"]},
            properties={
                "Thói quen hằng ngày": {"title": [rt(name)]},
                **{d: {"checkbox": bool(s)} for d, s in zip(HABIT_DAYS, states)},
            },
        )

    print("6/6 Hoàn tất! Truy cập Notion để bật Serif + Full width và gắn Linked View.")


if __name__ == "__main__":
    build_command_center()
