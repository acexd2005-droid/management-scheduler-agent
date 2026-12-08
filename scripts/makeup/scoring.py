"""Hàm thuần tính điểm ưu tiên và sắp xếp ổn định cho hàng đợi bù (SPEC v2 — 3.B)."""
from datetime import date
import re
from typing import Any

import common
import eod_reconcile as eod


def _priority_value(task: dict[str, Any]) -> float:
    """P1 -> 1.0 ; High -> 0.8 ; P2 / Medium -> 0.5 ; P3 / Low -> 0.2."""
    title = str(task.get("title") or "")
    raw_prio = str(task.get("priority") or "").strip().lower()

    if eod._is_urgent_p1(title) or raw_prio == "p1":
        return 1.0
    if re.search(r"\[\s*p3\b", title, flags=re.IGNORECASE) or raw_prio in ("p3", "low"):
        return 0.2
    if raw_prio == "high":
        return 0.8
    if re.search(r"\[\s*p2\b", title, flags=re.IGNORECASE) or raw_prio in ("p2", "medium"):
        return 0.5
    return 0.5


def score_task(
    task: dict[str, Any],
    today_iso: str,
    exam_dates: dict[str, str] | None = None,
    weights: dict[str, float] | None = None,
    window_days: int | None = None,
) -> dict[str, Any]:
    """Tính điểm ưu tiên và gán tầng (active_window | backlog_deferred | ignored) cho một việc cần bù."""
    ref_iso = eod._valid_iso_date(today_iso) or common.now().date().isoformat()
    ref_date = date.fromisoformat(ref_iso)
    win = int(window_days if window_days is not None else common.CONFIG["eod"].get("sliding_window_days", 5))
    exam_map = exam_dates if exam_dates is not None else eod.EXAM_DATES
    cfg_weights = ((common.CONFIG.get("makeup") or {}).get("weights")) or {}
    w = {
        "exam_urgency": float((weights or cfg_weights).get("exam_urgency", 3.0)),
        "priority": float((weights or cfg_weights).get("priority", 2.0)),
        "overdue_days": float((weights or cfg_weights).get("overdue_days", 1.0)),
        "length_penalty": float((weights or cfg_weights).get("length_penalty", 0.5)),
    }

    entry = dict(task)
    if eod.is_ignored_notice_task(entry):
        entry.update({
            "tier": "ignored",
            "subject": None,
            "exam_date": None,
            "days_to_exam": None,
            "exam_urgency": 0.0,
            "priority_val": 0.0,
            "overdue_days_val": 0.0,
            "length_penalty_val": 0.0,
            "score": -999.0,
        })
        return entry

    subj, ex_iso = eod.detect_exam_subject(entry, exam_dates=exam_map, today_iso=ref_iso)
    days_to_exam: int | None = None
    exam_urgency = 0.0
    if subj and ex_iso:
        days_to_exam = (date.fromisoformat(ex_iso) - ref_date).days
        if 0 <= days_to_exam <= win:
            tier = "active_window"
            exam_urgency = max(0.0, (win - days_to_exam) / float(win)) if win > 0 else 1.0
        else:
            tier = "backlog_deferred"
            exam_urgency = 0.0
    else:
        tier = "active_window" if eod._is_urgent_p1(str(entry.get("title") or "")) else "backlog_deferred"

    priority_val = _priority_value(entry)

    due_iso = eod._valid_iso_date(entry.get("due"))
    if due_iso:
        diff_days = (ref_date - date.fromisoformat(due_iso)).days
        overdue_days_val = min(7, max(0, diff_days)) / 7.0
    else:
        overdue_days_val = 0.0

    rem_min = int(
        entry.get("remaining_minutes")
        or entry.get("minutes")
        or common.CONFIG["eod"]["default_makeup_minutes"]
    )
    length_penalty_val = min(1.0, max(0, rem_min) / 240.0)

    total_score = (
        w["exam_urgency"] * exam_urgency
        + w["priority"] * priority_val
        + w["overdue_days"] * overdue_days_val
        - w["length_penalty"] * length_penalty_val
    )

    entry.update({
        "tier": tier,
        "subject": subj,
        "exam_date": ex_iso,
        "days_to_exam": days_to_exam,
        "exam_urgency": exam_urgency,
        "priority_val": priority_val,
        "overdue_days_val": overdue_days_val,
        "length_penalty_val": length_penalty_val,
        "remaining_minutes": rem_min,
        "score": total_score,
    })
    return entry


def rank_makeup_tasks(
    tasks: list[dict[str, Any]],
    today_iso: str,
    exam_dates: dict[str, str] | None = None,
    weights: dict[str, float] | None = None,
    window_days: int | None = None,
    tier1_only: bool = False,
) -> list[dict[str, Any]]:
    """Chấm điểm, lọc thẻ thông báo (và lọc Tầng 1 nếu tier1_only=True), sắp xếp ổn định."""
    scored_list: list[dict[str, Any]] = []
    for it in tasks or []:
        sc = score_task(
            it,
            today_iso=today_iso,
            exam_dates=exam_dates,
            weights=weights,
            window_days=window_days,
        )
        if sc["tier"] == "ignored":
            continue
        if tier1_only and sc["tier"] != "active_window":
            continue
        scored_list.append(sc)

    scored_list.sort(
        key=lambda x: (
            -round(float(x["score"]), 6),
            (str(x.get("due") or "9999-12-31"))[:10],
            str(x.get("title") or "").lower(),
            str(x.get("id") or ""),
        )
    )
    return scored_list
