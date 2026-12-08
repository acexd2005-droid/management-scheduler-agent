"""Prompt hệ thống, ví dụ few-shot và bộ lọc tối thiểu hóa dữ liệu gửi sang LLM (SPEC v2 — 5.B)."""
import json
from typing import Any

SYSTEM_INSTRUCTIONS = """Bạn là bộ phân tích ý định (intent parser) cho trợ lý quản lý lịch học và làm việc cá nhân.
Nhiệm vụ DUY NHẤT của bạn là đọc câu tiếng Việt của người dùng cùng ngữ cảnh tối thiểu và trả về ĐÚNG 1 JSON object hợp lệ (không giải thích thêm) theo schema:
{
  "intent": "complete | partial | overdue | schedule_makeup | reschedule | cancel_makeup | query_today | query_queue | query_exam | unknown",
  "task_query": "chuỗi ngắn để dò tên task (rỗng nếu là câu hỏi chung)",
  "category": "School | Workspace | Habit | null",
  "done_note": "ghi chú phần đã làm hoặc null",
  "remaining": "tên phần việc còn lại cần làm tiếp hoặc null",
  "minutes": "số phút nguyên hoặc null",
  "preferred_time": "today_evening | tomorrow_morning | tomorrow_afternoon | <ISO datetime> | null",
  "deadline": "YYYY-MM-DD | null",
  "confidence": 0.0_to_1.0
}
Quy tắc:
- Không bịa tên task không liên quan. Nếu mơ hồ, đặt confidence < 0.6 hoặc intent = "unknown".
- Môn thi/BTL -> School; dạy học/soạn giáo trình/chấm bài -> Workspace; gym/đá bóng/thói quen -> Habit.
"""

FEW_SHOT_EXAMPLES: list[dict[str, Any]] = [
    {
        "user": "xong lý thuyết blockchain rồi, còn bài tập chương 4 chắc 1 tiếng, để mai sáng",
        "output": {
            "intent": "partial",
            "task_query": "INT14135 blockchain lý thuyết",
            "category": "School",
            "done_note": "xong lý thuyết",
            "remaining": "Bài tập chương 4",
            "minutes": 60,
            "preferred_time": "tomorrow_morning",
            "deadline": None,
            "confidence": 0.94,
        },
    },
    {
        "user": "hoàn thành chuẩn hóa APA 7th báo cáo SKD1108 rồi nhé",
        "output": {
            "intent": "complete",
            "task_query": "Chuẩn hóa APA 7th SKD1108",
            "category": "School",
            "done_note": None,
            "remaining": None,
            "minutes": None,
            "preferred_time": None,
            "deadline": None,
            "confidence": 0.96,
        },
    },
    {
        "user": "chưa kịp làm bài tập chương 4 DeFi, thiếu tầm 60 phút",
        "output": {
            "intent": "overdue",
            "task_query": "Bài tập chương 4 DeFi",
            "category": "School",
            "done_note": None,
            "remaining": None,
            "minutes": 60,
            "preferred_time": None,
            "deadline": None,
            "confidence": 0.90,
        },
    },
    {
        "user": "bao giờ thi môn QTRR và còn mấy ngày?",
        "output": {
            "intent": "query_exam",
            "task_query": "QTRR",
            "category": "School",
            "done_note": None,
            "remaining": None,
            "minutes": None,
            "preferred_time": None,
            "deadline": None,
            "confidence": 0.98,
        },
    },
]


def sanitize_open_tasks_for_llm(tasks: list[dict[str, Any]], limit: int = 30) -> list[dict[str, Any]]:
    """Chỉ giữ tối đa 30 task với đúng 4 trường an toàn {title, category, due, remaining_minutes}.
    Tuyệt đối loại bỏ ID Notion, token, project_ids và nội dung body task.
    """
    out: list[dict[str, Any]] = []
    for t in (tasks or [])[: max(0, int(limit))]:
        rem = t.get("remaining_minutes") if t.get("remaining_minutes") is not None else t.get("minutes")
        due_raw = t.get("due")
        out.append({
            "title": str(t.get("title") or "").strip()[:200],
            "category": str(t.get("category") or "School"),
            "due": str(due_raw)[:10] if due_raw else None,
            "remaining_minutes": int(rem) if rem is not None else None,
        })
    return out


def build_llm_prompt(
    user_text: str,
    now_iso: str,
    exam_dates: dict[str, str],
    open_tasks: list[dict[str, Any]],
) -> str:
    """Tạo prompt hoàn chỉnh gửi sang LLM với ngữ cảnh tối thiểu và ví dụ few-shot."""
    safe_tasks = sanitize_open_tasks_for_llm(open_tasks, limit=30)
    few_shot_str = "\n".join(
        f"Ví dụ {i}:\nNgười dùng: {ex['user']}\nJSON: {json.dumps(ex['output'], ensure_ascii=False)}"
        for i, ex in enumerate(FEW_SHOT_EXAMPLES, 1)
    )
    ctx = {
        "now": now_iso,
        "exam_dates": dict(exam_dates or {}),
        "open_tasks": safe_tasks,
    }
    return (
        f"{SYSTEM_INSTRUCTIONS}\n\n"
        f"{few_shot_str}\n\n"
        f"Ngữ cảnh hiện tại:\n{json.dumps(ctx, ensure_ascii=False, indent=2)}\n\n"
        f"Người dùng: {user_text.strip()}\nJSON:"
    )
