"""Tìm khoảng trống và đề xuất các phương án khung giờ bù (SPEC v2 — 3.C)."""
from datetime import date, datetime, timedelta
from typing import Any

from calendar_source import get_events
import common


def parse_hm(day: date, hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=common.TZ)


def fixed_block_intervals(
    t: datetime,
    horizon: datetime,
    config: dict[str, Any] | None = None,
) -> list[tuple[datetime, datetime, str]]:
    cfg = config if config is not None else common.CONFIG
    out: list[tuple[datetime, datetime, str]] = []
    d = t.date()
    while d <= horizon.date():
        for b in cfg.get("fixed_blocks", []):
            if b["weekday"] == d.weekday():
                out.append((parse_hm(d, b["start"]), parse_hm(d, b["end"]), b["name"]))
        d += timedelta(days=1)
    return out


def busy_intervals(t: datetime, horizon: datetime, source: str | None = None):
    events, errors = get_events(t, horizon, source)
    busy = [(e.start, e.end, f"{e.cal}: {e.title}") for e in events]
    busy.extend(fixed_block_intervals(t, horizon))
    return sorted(busy), errors


def _round_up_15(dt: datetime) -> datetime:
    dt = dt.replace(second=0, microsecond=0)
    return dt + timedelta(minutes=(-dt.minute) % 15)


def free_slots(
    t: datetime,
    horizon: datetime,
    busy: list[tuple],
    min_minutes: int = 30,
    config: dict[str, Any] | None = None,
) -> list[tuple[datetime, datetime]]:
    cfg = config if config is not None else common.CONFIG
    e_cfg = cfg["eod"]
    buf = timedelta(minutes=int(e_cfg["buffer_minutes"]))
    sorted_busy = sorted(busy, key=lambda x: (x[0], x[1]))

    slots: list[tuple[datetime, datetime]] = []
    d = t.date()
    while d <= horizon.date():
        lo = max(parse_hm(d, e_cfg["day_start"]), t)
        hi = min(parse_hm(d, e_cfg["day_end"]), horizon)
        cur = lo
        for item in sorted_busy:
            s, e = item[0], item[1]
            if e + buf <= cur or s - buf >= hi:
                continue
            if s - buf > cur:
                slots.append((cur, s - buf))
            cur = max(cur, e + buf)
        if cur < hi:
            slots.append((cur, hi))
        d += timedelta(days=1)

    min_dur = timedelta(minutes=int(min_minutes))
    out: list[tuple[datetime, datetime]] = []
    for s, e in slots:
        rs = _round_up_15(s)
        if e - rs >= min_dur:
            out.append((rs, e))
    return out


def split_into_blocks(total_minutes: int, min_block: int = 25, max_block: int = 90) -> list[int]:
    """Chia tổng thời lượng cần bù thành các khối nằm trong [min_block, max_block]."""
    rem = int(total_minutes)
    if rem <= 0:
        return []
    if rem <= max_block:
        return [max(min_block, rem)]

    chunks: list[int] = []
    while rem > max_block:
        chunks.append(max_block)
        rem -= max_block
    if rem > 0:
        if rem < min_block and chunks:
            deficit = min_block - rem
            chunks[-1] -= deficit
            rem = min_block
        chunks.append(rem)
    return chunks


def _pack_chunks_from(
    windows: list[tuple[datetime, datetime]],
    chunks: list[int],
    anchor: datetime,
    buf_minutes: int,
) -> list[tuple[datetime, datetime]] | None:
    mutable = []
    for ws, we in windows:
        if we <= anchor:
            continue
        cs = _round_up_15(max(ws, anchor))
        if we > cs:
            mutable.append([cs, we])

    packed: list[tuple[datetime, datetime]] = []
    buf_td = timedelta(minutes=buf_minutes)
    for chunk_min in chunks:
        need = timedelta(minutes=chunk_min)
        placed = False
        for win in mutable:
            if win[1] - win[0] >= need:
                bs = win[0]
                be = bs + need
                packed.append((bs, be))
                win[0] = _round_up_15(be + buf_td)
                placed = True
                break
        if not placed:
            return None
    return packed


def propose(
    task: dict[str, Any],
    t_now: datetime,
    busy: list[tuple],
    proposed_slots: list[tuple[datetime, datetime]] | None = None,
    excluded_slots: list[tuple[datetime, datetime]] | None = None,
    n: int | None = None,
    config: dict[str, Any] | None = None,
    include_fixed_blocks: bool = True,
) -> list[list[tuple[datetime, datetime]]]:
    """Đề xuất tối đa n phương án khung giờ bù khác nhau về thời điểm bắt đầu."""
    cfg = config if config is not None else common.CONFIG
    mk_cfg = cfg.get("makeup") or {}
    e_cfg = cfg["eod"]

    rem_min = int(
        task.get("remaining_minutes")
        or task.get("minutes")
        or e_cfg["default_makeup_minutes"]
    )
    min_block = int(mk_cfg.get("min_block_minutes", 25))
    max_block = int(mk_cfg.get("max_block_minutes", 90))
    horizon_hours = int(mk_cfg.get("proposal_horizon_hours", 72))
    n_count = int(n if n is not None else mk_cfg.get("proposal_count", 3))
    buf_min = int(e_cfg.get("buffer_minutes", 10))

    if n_count <= 0 or rem_min <= 0:
        return []

    horizon = t_now + timedelta(hours=horizon_hours)
    all_busy: list[tuple] = list(busy or [])
    if include_fixed_blocks:
        all_busy.extend(fixed_block_intervals(t_now, horizon, config=cfg))
    for ps, pe in (proposed_slots or []):
        all_busy.append((ps, pe, "Proposed"))
    for es, ee in (excluded_slots or []):
        all_busy.append((es, ee, "Excluded"))

    windows = free_slots(t_now, horizon, all_busy, min_minutes=min_block, config=cfg)
    if not windows:
        return []

    chunks = split_into_blocks(rem_min, min_block=min_block, max_block=max_block)
    if not chunks:
        return []

    longest_win = max(windows, key=lambda w: ((w[1] - w[0]).total_seconds(), -w[0].timestamp()))
    day_start_hm = e_cfg.get("day_start", "08:00")

    anchors: list[datetime] = [
        windows[0][0],
        parse_hm(t_now.date() + timedelta(days=1), day_start_hm),
        longest_win[0],
        parse_hm(t_now.date() + timedelta(days=1), "14:00"),
        parse_hm(t_now.date() + timedelta(days=2), day_start_hm),
    ]
    for ws, we in windows:
        cur = ws
        while cur + timedelta(minutes=chunks[0]) <= we:
            anchors.append(cur)
            cur = _round_up_15(cur + timedelta(minutes=60))

    options: list[list[tuple[datetime, datetime]]] = []
    seen_first_starts: set[str] = set()
    for anc in anchors:
        if len(options) >= n_count:
            break
        opt = _pack_chunks_from(windows, chunks, anc, buf_minutes=buf_min)
        if not opt:
            continue
        first_key = opt[0][0].isoformat()
        if first_key in seen_first_starts:
            continue
        seen_first_starts.add(first_key)
        options.append(opt)

    return options
