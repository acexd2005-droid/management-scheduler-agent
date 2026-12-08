"""Chỉ ĐỌC cấu trúc Notion. Không tạo/sửa/xóa dữ liệu."""
import os
from notion_client import Client

notion = Client(auth=os.environ["NOTION_TOKEN"])
TARGET = os.getenv("TARGET_PAGE_ID", "290aff78e0498259b0d08185741154c8")
NAMES = ("assignment/exam schedule", "assignments/exams")
seen_db = {}


def plain(rt):
    return "".join(t.get("plain_text", "") for t in rt or [])


def walk(block_id, depth=0, found=None):
    found = found if found is not None else []
    cursor = None
    while True:
        r = notion.blocks.children.list(block_id=block_id, start_cursor=cursor, page_size=100)
        for b in r["results"]:
            t = b["type"]
            pad = "  " * depth
            if t == "child_page":
                print(f"{pad}[child_page] {b['child_page']['title']!r}  id={b['id']}")
            elif t == "child_database":
                print(f"{pad}[child_database] {b['child_database']['title']!r}  id={b['id']}")
                found.append(b["id"])
            elif t == "link_to_page":
                l = b["link_to_page"]
                print(f"{pad}[link_to_page] {l['type']}={l.get(l['type'])}")
                if l["type"] == "database_id":
                    found.append(l["database_id"])
            elif t in ("column_list", "column", "synced_block", "toggle", "callout") and b.get("has_children"):
                print(f"{pad}[{t}] id={b['id']}")
                walk(b["id"], depth + 1, found)
        if not r.get("has_more"):
            break
        cursor = r["next_cursor"]
    return found


def describe_db(db_id):
    if db_id in seen_db:
        return
    try:
        db = notion.databases.retrieve(database_id=db_id)
    except Exception as e:
        print(f"  ! Không đọc được database {db_id}: {e}")
        return
    seen_db[db_id] = db
    print("\n" + "=" * 70)
    print(f"DATABASE {plain(db.get('title'))!r}  database_id={db['id']}")
    print(f"  parent={db.get('parent')}")
    for ds in db.get("data_sources", []):
        print(f"  data_source: {ds['name']!r} data_source_id={ds['id']}")
        meta = notion.data_sources.retrieve(data_source_id=ds["id"])
        print("  Properties:")
        for name, p in meta["properties"].items():
            t = p["type"]
            extra = ""
            if t in ("select", "multi_select", "status"):
                extra = " options=" + str([o["name"] for o in p[t].get("options", [])])
            elif t == "relation":
                extra = f" -> {p['relation'].get('data_source_id') or p['relation'].get('database_id')}"
            elif t == "formula":
                extra = f" expr={p['formula'].get('expression')}"
            print(f"    - {name!r}: {t}{extra}")
        rows, cursor = [], None
        while True:
            q = notion.data_sources.query(data_source_id=ds["id"], start_cursor=cursor, page_size=100)
            rows += q["results"]
            if not q.get("has_more"):
                break
            cursor = q["next_cursor"]
        print(f"  Tổng số dòng: {len(rows)}")
        title_key = next(k for k, p in meta["properties"].items() if p["type"] == "title")
        for r in rows[:10]:
            props = r["properties"]
            date = next((plain_date(v) for v in props.values() if v["type"] == "date" and v["date"]), "")
            print(f"    · {plain(props[title_key]['title']) or '(Untitled)'!r}  date={date}  id={r['id']}")


def plain_date(v):
    d = v["date"]
    return d["start"] + (f" -> {d['end']}" if d.get("end") else "")


print(f"=== Quét trang {TARGET} ===")
page = notion.pages.retrieve(page_id=TARGET)
print("Title:", plain(next((p["title"] for p in page["properties"].values() if p["type"] == "title"), [])))
db_ids = walk(TARGET)
for i in db_ids:
    describe_db(i)

print("\n=== notion.search: database tên Assignment/Exam Schedule / Assignments/Exams ===")
cursor = None
while True:
    s = notion.search(query="Assign", start_cursor=cursor, page_size=100)
    for o in s["results"]:
        if o["object"] in ("database", "data_source"):
            title = plain(o.get("title")).lower()
            if any(n in title for n in NAMES) or "assign" in title or "exam" in title:
                print(f"  tìm thấy {o['object']} {plain(o.get('title'))!r} id={o['id']}")
                if o["object"] == "database":
                    describe_db(o["id"])
                else:
                    pid = o.get("parent", {}).get("database_id")
                    if pid:
                        describe_db(pid)
    if not s.get("has_more"):
        break
    cursor = s["next_cursor"]
