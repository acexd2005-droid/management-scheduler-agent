"""Quét read-only: cây block (kể cả table), database schema + rows."""
import os, sys
from notion_client import Client

n = Client(auth=os.environ["NOTION_TOKEN"])
seen = set()


def plain(rt):
    return "".join(x.get("plain_text", "") for x in rt or [])


def describe_db(db_id, pad):
    if db_id in seen:
        return
    seen.add(db_id)
    try:
        db = n.databases.retrieve(database_id=db_id)
    except Exception as e:
        print(pad + f"  !db {db_id}: {str(e)[:80]}")
        return
    for ds in db.get("data_sources", []):
        m = n.data_sources.retrieve(data_source_id=ds["id"])
        print(pad + f"  DB {plain(db.get('title'))!r} db={db_id} ds={ds['id']}")
        for k, p in m["properties"].items():
            t = p["type"]
            e = ""
            if t in ("select", "multi_select", "status"):
                e = [o["name"] for o in p[t]["options"]]
            elif t == "relation":
                e = p["relation"].get("data_source_id")
            print(pad + f"    - {k!r}: {t} {e}")
        q = n.data_sources.query(data_source_id=ds["id"], page_size=100)
        tk = next(k for k, p in m["properties"].items() if p["type"] == "title")
        print(pad + f"    rows={len(q['results'])} more={q.get('has_more')}")
        for r in q["results"][:40]:
            print(pad + f"     · {plain(r['properties'][tk]['title']) or '(Untitled)'!r} id={r['id']}")


def walk(bid, d=0):
    c = None
    while True:
        r = n.blocks.children.list(block_id=bid, start_cursor=c, page_size=100)
        for b in r["results"]:
            t = b["type"]
            x = b[t]
            pad = "  " * d
            s = ""
            if isinstance(x, dict):
                s = plain(x.get("rich_text")) or x.get("title", "") if not isinstance(x.get("title"), list) else plain(x["title"])
            if t == "table_row":
                s = " | ".join(plain(c_) for c_ in x["cells"])
            if t == "table":
                s = f"width={x['table_width']} header_row={x['has_column_header']} header_col={x['has_row_header']}"
            if t == "link_to_page":
                s = str(x)
            print(f"{pad}[{t}] {s[:110]!r} id={b['id']}")
            if t == "child_database":
                describe_db(b["id"], pad)
            if t == "child_page":
                continue
            if b.get("has_children"):
                walk(b["id"], d + 1)
        if not r.get("has_more"):
            break
        c = r["next_cursor"]


for pid in sys.argv[1:]:
    pg = n.pages.retrieve(page_id=pid)
    title = "".join(plain(v["title"]) for v in pg["properties"].values() if v["type"] == "title")
    print("\n" + "#" * 70 + f"\nPAGE {title!r} id={pid} parent={pg['parent']}")
    walk(pid)
