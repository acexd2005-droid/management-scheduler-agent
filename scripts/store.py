"""Lớp truy cập SQLite store (data/agent.db): outbox, heartbeat, component_map, schema_version."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any

from common import ROOT, TZ, now

DEFAULT_DB_PATH = ROOT / "data" / "agent.db"
BASE32_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"

SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS outbox (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  kind           TEXT NOT NULL,
  channel_key    TEXT NOT NULL,
  payload_json   TEXT NOT NULL,
  dedupe_key     TEXT UNIQUE,
  status         TEXT NOT NULL DEFAULT 'pending',
  attempts       INTEGER NOT NULL DEFAULT 0,
  discord_msg_id TEXT,
  created_at     TEXT NOT NULL,
  sent_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_outbox_status_id ON outbox(status, id);

CREATE TABLE IF NOT EXISTS heartbeat (
  name TEXT PRIMARY KEY,
  ts   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS component_map (
  short_id    TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,
  ref_json    TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  consumed_at TEXT
);

CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER NOT NULL
);
"""

SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS proposals (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  page_id     TEXT NOT NULL,
  task_title  TEXT NOT NULL,
  category    TEXT NOT NULL,
  slots_json  TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'proposed',
  created_at  TEXT NOT NULL,
  expires_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_status_exp ON proposals(status, expires_at);
"""

SCHEMA_V3_SQL = """
CREATE TABLE IF NOT EXISTS eod_threads (
  day_iso    TEXT PRIMARY KEY,
  thread_id  TEXT NOT NULL,
  created_at TEXT NOT NULL
);
"""

SCHEMA_V4_SQL = """
CREATE TABLE IF NOT EXISTS llm_usage (
  day_iso TEXT PRIMARY KEY,
  calls   INTEGER NOT NULL DEFAULT 0
);
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, SCHEMA_V1_SQL),
    (2, SCHEMA_V2_SQL),
    (3, SCHEMA_V3_SQL),
    (4, SCHEMA_V4_SQL),
]


def resolve_db_path(db_path: Path | str | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_override = os.getenv("MSA_DB_PATH", "").strip()
    if env_override:
        return Path(env_override)
    return DEFAULT_DB_PATH


@contextmanager
def _connect(db_path: Path | str | None = None):
    p = resolve_db_path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 15000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        yield conn
    finally:
        conn.close()


def _begin_immediate(conn: sqlite3.Connection) -> None:
    delay = 0.005
    for attempt in range(25):
        try:
            conn.execute("BEGIN IMMEDIATE;")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            if attempt == 24:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 0.1)


def init_db(db_path: Path | str | None = None) -> int:
    """Khởi tạo cơ sở dữ liệu SQLite và chạy migration theo schema_version (idempotent)."""
    with _connect(db_path) as conn:
        _begin_immediate(conn)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);")
            row = conn.execute("SELECT version FROM schema_version LIMIT 1;").fetchone()
            cur_ver = int(row["version"]) if row is not None else 0
            for target_ver, sql_script in MIGRATIONS:
                if cur_ver < target_ver:
                    for stmt in [s.strip() for s in sql_script.split(";") if s.strip()]:
                        conn.execute(stmt)
                    cur_ver = target_ver
            if row is None:
                conn.execute("INSERT INTO schema_version (version) VALUES (?);", (cur_ver,))
            else:
                conn.execute("UPDATE schema_version SET version = ?;", (cur_ver,))
            conn.execute("COMMIT;")
            return cur_ver
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def _ensure_ready(db_path: Path | str | None = None) -> Path:
    p = resolve_db_path(db_path)
    if not p.exists():
        init_db(p)
    return p


def enqueue(
    msg: Any,
    dedupe_key: str | None = None,
    db_path: Path | str | None = None,
) -> int | None:
    """Đưa thông điệp vào bảng outbox. Trùng dedupe_key -> trả về None, không ghi dòng thứ hai."""
    p = _ensure_ready(db_path)
    payload = msg.to_dict() if hasattr(msg, "to_dict") else dict(msg)
    kind = str(payload.get("kind", "info"))
    channel_key = str(payload.get("channel_key", "reminders"))
    dkey = dedupe_key if dedupe_key is not None else payload.get("dedupe_key")
    created_at = now().isoformat(timespec="seconds")
    payload_json = json.dumps(payload, ensure_ascii=False)

    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO outbox
                    (kind, channel_key, payload_json, dedupe_key, status, attempts, created_at)
                VALUES (?, ?, ?, ?, 'pending', 0, ?);
                """,
                (kind, channel_key, payload_json, dkey, created_at),
            )
            if cur.rowcount == 0:
                conn.execute("COMMIT;")
                return None
            oid = int(cur.lastrowid)
            conn.execute("COMMIT;")
            return oid
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def fetch_pending(limit: int = 20, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    p = _ensure_ready(db_path)
    with _connect(p) as conn:
        rows = conn.execute(
            """
            SELECT id, kind, channel_key, payload_json, dedupe_key, status, attempts,
                   discord_msg_id, created_at, sent_at
            FROM outbox
            WHERE status = 'pending'
            ORDER BY id ASC
            LIMIT ?;
            """,
            (int(limit),),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["payload"] = json.loads(item["payload_json"])
        out.append(item)
    return out


def mark_sent(
    outbox_id: int,
    discord_msg_id: str | None = None,
    db_path: Path | str | None = None,
) -> None:
    p = _ensure_ready(db_path)
    sent_at = now().isoformat(timespec="seconds")
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute(
                "UPDATE outbox SET status = 'sent', discord_msg_id = ?, sent_at = ? WHERE id = ?;",
                (discord_msg_id, sent_at, int(outbox_id)),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def increment_attempt(outbox_id: int, db_path: Path | str | None = None) -> int:
    p = _ensure_ready(db_path)
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute("UPDATE outbox SET attempts = attempts + 1 WHERE id = ?;", (int(outbox_id),))
            row = conn.execute("SELECT attempts FROM outbox WHERE id = ?;", (int(outbox_id),)).fetchone()
            conn.execute("COMMIT;")
            return int(row["attempts"]) if row else 0
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def mark_failed(
    outbox_id: int,
    status: str = "failed",
    db_path: Path | str | None = None,
) -> None:
    p = _ensure_ready(db_path)
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute(
                "UPDATE outbox SET status = ? WHERE id = ?;",
                (status, int(outbox_id)),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def beat(
    name: str = "discord_bot",
    ts: datetime | None = None,
    db_path: Path | str | None = None,
) -> str:
    p = _ensure_ready(db_path)
    dt = ts if ts is not None else now()
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    ts_iso = (dt.astimezone(TZ) if aware else dt.replace(tzinfo=TZ)).isoformat(timespec="seconds")
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute(
                """
                INSERT INTO heartbeat (name, ts) VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET ts = excluded.ts;
                """,
                (name, ts_iso),
            )
            conn.execute("COMMIT;")
            return ts_iso
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def last_beat(name: str = "discord_bot", db_path: Path | str | None = None) -> datetime | None:
    p = _ensure_ready(db_path)
    with _connect(p) as conn:
        row = conn.execute("SELECT ts FROM heartbeat WHERE name = ?;", (name,)).fetchone()
    if not row or not row["ts"]:
        return None
    raw = str(row["ts"]).strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    aware = dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
    return dt.astimezone(TZ) if aware else dt.replace(tzinfo=TZ)


def _gen_short_id(length: int = 10) -> str:
    return "".join(secrets.choice(BASE32_ALPHABET) for _ in range(length))


def put_component(
    kind: str,
    ref: dict[str, Any],
    short_id: str | None = None,
    db_path: Path | str | None = None,
) -> str:
    p = _ensure_ready(db_path)
    ref_json = json.dumps(ref or {}, ensure_ascii=False)
    created_at = now().isoformat(timespec="seconds")
    with _connect(p) as conn:
        for _ in range(10):
            sid = short_id or _gen_short_id(10)
            _begin_immediate(conn)
            try:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO component_map (short_id, kind, ref_json, created_at, consumed_at)
                    VALUES (?, ?, ?, ?, NULL);
                    """,
                    (sid, kind, ref_json, created_at),
                )
                conn.execute("COMMIT;")
                if cur.rowcount == 1:
                    return sid
                if short_id is not None:
                    return sid
            except Exception:
                conn.execute("ROLLBACK;")
                raise
    raise RuntimeError("Không thể sinh short_id duy nhất cho component_map")


def get_component(short_id: str, db_path: Path | str | None = None) -> dict[str, Any] | None:
    p = _ensure_ready(db_path)
    with _connect(p) as conn:
        row = conn.execute(
            "SELECT short_id, kind, ref_json, created_at, consumed_at FROM component_map WHERE short_id = ?;",
            (short_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "short_id": row["short_id"],
        "kind": row["kind"],
        "ref": json.loads(row["ref_json"]),
        "created_at": row["created_at"],
        "consumed_at": row["consumed_at"],
    }


def consume_component(short_id: str, db_path: Path | str | None = None) -> bool:
    """Tiêu thụ short_id một cách nguyên tử (atomic): chỉ đúng lần gọi đầu tiên trả về True."""
    if not short_id:
        return False
    p = _ensure_ready(db_path)
    consumed_at = now().isoformat(timespec="seconds")
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            cur = conn.execute(
                "UPDATE component_map SET consumed_at = ? WHERE short_id = ? AND consumed_at IS NULL;",
                (consumed_at, short_id),
            )
            won = cur.rowcount == 1
            conn.execute("COMMIT;")
            return won
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def save_proposal(
    page_id: str,
    task_title: str,
    category: str,
    options: list[list[tuple[datetime, datetime]]],
    ttl_hours: int = 24,
    now_dt: datetime | None = None,
    db_path: Path | str | None = None,
) -> int:
    from datetime import timedelta

    p = _ensure_ready(db_path)
    init_db(p)
    ref_t = now_dt if now_dt is not None else now()
    created_at = ref_t.isoformat(timespec="seconds")
    expires_at = (ref_t + timedelta(hours=int(ttl_hours))).isoformat(timespec="seconds")
    serialized = [[[s.isoformat(), e.isoformat()] for s, e in opt] for opt in (options or [])]
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute(
                "UPDATE proposals SET status = 'superseded' WHERE page_id = ? AND status = 'proposed';",
                (str(page_id),),
            )
            cur = conn.execute(
                """
                INSERT INTO proposals (page_id, task_title, category, slots_json, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, 'proposed', ?, ?);
                """,
                (str(page_id), str(task_title), str(category), json.dumps(serialized), created_at, expires_at),
            )
            pid = int(cur.lastrowid)
            conn.execute("COMMIT;")
            return pid
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def list_active_proposed_slots(
    now_dt: datetime | None = None,
    exclude_page_id: str | None = None,
    db_path: Path | str | None = None,
) -> list[tuple[datetime, datetime]]:
    p = _ensure_ready(db_path)
    init_db(p)
    ref_iso = (now_dt if now_dt is not None else now()).isoformat(timespec="seconds")
    with _connect(p) as conn:
        rows = conn.execute(
            "SELECT page_id, slots_json FROM proposals WHERE status = 'proposed' AND expires_at > ?;",
            (ref_iso,),
        ).fetchall()
    spans: list[tuple[datetime, datetime]] = []
    for r in rows:
        if exclude_page_id and r["page_id"] == str(exclude_page_id):
            continue
        opts = json.loads(r["slots_json"])
        for opt in opts:
            for s_raw, e_raw in opt:
                spans.append((datetime.fromisoformat(s_raw), datetime.fromisoformat(e_raw)))
    return spans


def get_eod_thread(day_iso: str, db_path: Path | str | None = None) -> str | None:
    p = _ensure_ready(db_path)
    init_db(p)
    with _connect(p) as conn:
        row = conn.execute("SELECT thread_id FROM eod_threads WHERE day_iso = ?;", (day_iso,)).fetchone()
    return str(row["thread_id"]) if row and row["thread_id"] else None


def save_eod_thread(day_iso: str, thread_id: str, db_path: Path | str | None = None) -> None:
    p = _ensure_ready(db_path)
    init_db(p)
    ts_iso = now().isoformat(timespec="seconds")
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            conn.execute(
                """
                INSERT INTO eod_threads (day_iso, thread_id, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(day_iso) DO UPDATE SET thread_id = excluded.thread_id;
                """,
                (day_iso, str(thread_id), ts_iso),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise


def increment_llm_usage(
    day_iso: str,
    max_calls: int = 200,
    db_path: Path | str | None = None,
) -> tuple[bool, int]:
    """Tăng bộ đếm LLM theo ngày một cách nguyên tử; trả (False, cur_calls) nếu vượt hạn mức."""
    p = _ensure_ready(db_path)
    init_db(p)
    limit = int(max_calls)
    with _connect(p) as conn:
        _begin_immediate(conn)
        try:
            row = conn.execute("SELECT calls FROM llm_usage WHERE day_iso = ?;", (day_iso,)).fetchone()
            cur_calls = int(row["calls"]) if row else 0
            if cur_calls >= limit:
                conn.execute("COMMIT;")
                return False, cur_calls
            new_calls = cur_calls + 1
            conn.execute(
                """
                INSERT INTO llm_usage (day_iso, calls) VALUES (?, ?)
                ON CONFLICT(day_iso) DO UPDATE SET calls = excluded.calls;
                """,
                (day_iso, new_calls),
            )
            conn.execute("COMMIT;")
            return True, new_calls
        except Exception:
            conn.execute("ROLLBACK;")
            raise
