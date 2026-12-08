"""Unit tests độc lập cho Phase 5: Lớp LLM hội thoại tiếng Việt tự nhiên ở #trợ-lý (luôn xác nhận trước khi ghi).

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: scripts/llm/prompts.py (ẩn ID/token/body, tối đa 30 task), schema.py (pydantic JSON), store.py quota 200/ngày.
- Subtask 2: Bộ 22 câu mẫu tiếng Việt (mock LLM trả JSON cố định) -> parse -> dò task -> hiện xác nhận / trả lời query / hỏi lại / chọn nhiều ứng viên.
- Subtask 3: JSON hỏng, thiếu trường, timeout, vượt hạn mức -> fallback không ghi gì; khẳng định 0 lời gọi ghi Notion/Calendar trước khi bấm 'Đúng, làm đi'.
- Subtask 4: Discord #trợ-lý filter (chỉ owner, chỉ kênh trợ-lý khi llm.enabled=true), nút llm:ok / llm:edit / llm:no & docs/LIVE_TEST_phase5.md.
"""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import store  # noqa: E402

FAKE_OWNER_ID = 111111111111111111
FAKE_STRANGER_ID = 222222222222222222
MOCK_BU_CAL = "cal-bu-p5@group.calendar.google.com"
MOCK_SCHOOL_CAL = "cal-school-p5@group.calendar.google.com"

SAMPLE_OPEN_TASKS = [
    {"id": "pg-bc-1", "title": "[P1 - INT14135] Ôn INT14135 lý thuyết & bài tập", "category": "School", "due": "2026-12-09", "remaining_minutes": 90, "private_body": "Ghi chú cá nhân không được gửi LLM"},
    {"id": "pg-skd-1", "title": "[P1 - SKD1108] Chuẩn hóa APA 7th báo cáo", "category": "School", "due": "2026-12-08", "remaining_minutes": 60},
    {"id": "pg-atbm-1", "title": "Thi thử bấm giờ ATBMHTTT đề số 1", "category": "School", "due": "2026-12-18", "remaining_minutes": 75},
    {"id": "pg-atbm-2", "title": "Thi thử bấm giờ ATBMHTTT đề số 2", "category": "School", "due": "2026-12-19", "remaining_minutes": 75},
    {"id": "pg-qldl-1", "title": "[P1] Ôn QLDL Tài chính PCA & t-SNE", "category": "School", "due": "2026-12-22", "remaining_minutes": 90},
    {"id": "pg-qtrr-1", "title": "Thuộc dàn ý 10 câu tự luận QTRR", "category": "School", "due": "2026-12-26", "remaining_minutes": 60},
    {"id": "pg-ws-1", "title": "[P3] Soạn giáo trình lớp TOEIC buổi tối", "category": "Workspace", "due": "2026-12-10", "remaining_minutes": 60},
    {"id": "pg-ws-2", "title": "Chấm bài tập về nhà lớp giao tiếp", "category": "Workspace", "due": "2026-12-09", "remaining_minutes": 45},
    {"id": "pg-hb-1", "title": "Tập gym 45 phút buổi chiều", "category": "Habit", "due": "2026-12-08", "remaining_minutes": 45},
    {"id": "pg-mk-1", "title": "[Tiếp tục] Bài tập chương 4 DeFi", "category": "School", "due": "2026-12-09", "remaining_minutes": 60, "gcal_event_ids": ["gcal-old-1"]},
]

# Bộ 22 câu mẫu tiếng Việt tự nhiên (SPEC 5.D yêu cầu tối thiểu 20 câu)
VIETNAMESE_22_UTTERANCES = [
    ("xong lý thuyết blockchain rồi, còn bài tập chương 4 chắc 1 tiếng, để mai sáng",
     {"intent": "partial", "task_query": "Ôn INT14135 lý thuyết", "category": "School", "done_note": "xong lý thuyết", "remaining": "Bài tập chương 4", "minutes": 60, "preferred_time": "tomorrow_morning", "deadline": "2026-12-10", "confidence": 0.95},
     "confirm_proposal"),
    ("hoàn thành chuẩn hóa APA 7th báo cáo SKD1108 rồi nhé",
     {"intent": "complete", "task_query": "Chuẩn hóa APA 7th báo cáo", "category": "School", "done_note": "đã rà xong toàn bộ", "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.96},
     "confirm_proposal"),
    ("xong tập gym chiều nay rồi",
     {"intent": "complete", "task_query": "Tập gym 45 phút buổi chiều", "category": "Habit", "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.93},
     "confirm_proposal"),
    ("mình chấm xong bài tập về nhà lớp giao tiếp rồi",
     {"intent": "complete", "task_query": "Chấm bài tập về nhà lớp giao tiếp", "category": "Workspace", "done_note": "đã gửi điểm", "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.92},
     "confirm_proposal"),
    ("soạn giáo trình lớp TOEIC buổi tối mới xong slide mở đầu, còn 2 handout khoảng 45p",
     {"intent": "partial", "task_query": "Soạn giáo trình lớp TOEIC buổi tối", "category": "Workspace", "done_note": "xong slide mở đầu", "remaining": "2 handout thực hành", "minutes": 45, "preferred_time": "tomorrow_afternoon", "deadline": "2026-12-10", "confidence": 0.91},
     "confirm_proposal"),
    ("ôn QLDL Tài chính PCA mới xong phần PCA, còn t-SNE tầm 50 phút",
     {"intent": "partial", "task_query": "Ôn QLDL Tài chính PCA", "category": "School", "done_note": "xong PCA", "remaining": "Ôn t-SNE", "minutes": 50, "preferred_time": None, "deadline": "2026-12-22", "confidence": 0.90},
     "confirm_proposal"),
    ("thuộc dàn ý 10 câu tự luận QTRR mới học được 5 câu, còn 5 câu cuối 40p",
     {"intent": "partial", "task_query": "Thuộc dàn ý 10 câu tự luận QTRR", "category": "School", "done_note": "thuộc 5 câu đầu", "remaining": "5 câu tự luận cuối QTRR", "minutes": 40, "preferred_time": None, "deadline": None, "confidence": 0.89},
     "confirm_proposal"),
    ("chưa kịp làm bài tập chương 4 DeFi hôm nay, cho vào xếp bù 60p",
     {"intent": "overdue", "task_query": "Bài tập chương 4 DeFi", "category": "School", "done_note": None, "remaining": None, "minutes": 60, "preferred_time": None, "deadline": None, "confidence": 0.91},
     "confirm_proposal"),
    ("trễ phần soạn giáo trình lớp TOEIC buổi tối mất 60 phút rồi",
     {"intent": "overdue", "task_query": "Soạn giáo trình lớp TOEIC buổi tối", "category": "Workspace", "done_note": None, "remaining": None, "minutes": 60, "preferred_time": None, "deadline": None, "confidence": 0.88},
     "confirm_proposal"),
    ("chưa xong chuẩn hóa APA 7th báo cáo, thiếu tầm 30 phút",
     {"intent": "overdue", "task_query": "Chuẩn hóa APA 7th báo cáo", "category": "School", "done_note": None, "remaining": None, "minutes": 30, "preferred_time": None, "deadline": None, "confidence": 0.87},
     "confirm_proposal"),
    ("xếp lịch bù cho bài tập chương 4 DeFi vào sáng mai giúp mình",
     {"intent": "schedule_makeup", "task_query": "Bài tập chương 4 DeFi", "category": "School", "done_note": None, "remaining": None, "minutes": 60, "preferred_time": "tomorrow_morning", "deadline": None, "confidence": 0.94},
     "confirm_proposal"),
    ("đặt giờ bù ôn QLDL Tài chính PCA chiều mai 90 phút nhé",
     {"intent": "schedule_makeup", "task_query": "Ôn QLDL Tài chính PCA", "category": "School", "done_note": None, "remaining": None, "minutes": 90, "preferred_time": "tomorrow_afternoon", "deadline": None, "confidence": 0.90},
     "confirm_proposal"),
    ("dời lịch bù bài tập chương 4 DeFi sang tối nay được không",
     {"intent": "reschedule", "task_query": "Bài tập chương 4 DeFi", "category": "School", "done_note": None, "remaining": None, "minutes": 60, "preferred_time": "today_evening", "deadline": None, "confidence": 0.86},
     "confirm_proposal"),
    ("đổi giờ bù chấm bài tập về nhà lớp giao tiếp sang sáng mai",
     {"intent": "reschedule", "task_query": "Chấm bài tập về nhà lớp giao tiếp", "category": "Workspace", "done_note": None, "remaining": None, "minutes": 45, "preferred_time": "tomorrow_morning", "deadline": None, "confidence": 0.85},
     "confirm_proposal"),
    ("hủy lịch bù bài tập chương 4 DeFi giúp mình",
     {"intent": "cancel_makeup", "task_query": "Bài tập chương 4 DeFi", "category": "School", "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.93},
     "confirm_proposal"),
    ("hôm nay mình còn những việc gì cần làm?",
     {"intent": "query_today", "task_query": "", "category": None, "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.98},
     "query_reply"),
    ("liệt kê lịch và việc hôm nay cho mình xem",
     {"intent": "query_today", "task_query": "", "category": "School", "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.95},
     "query_reply"),
    ("hàng đợi bù hiện có bao nhiêu việc?",
     {"intent": "query_queue", "task_query": "", "category": None, "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.97},
     "query_reply"),
    ("xem danh sách các task đang chờ xếp bù",
     {"intent": "query_queue", "task_query": "", "category": None, "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.96},
     "query_reply"),
    ("bao giờ thi môn Blockchain INT14135 vậy?",
     {"intent": "query_exam", "task_query": "INT14135", "category": "School", "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.99},
     "query_reply"),
    ("lịch thi các môn tháng 12 còn mấy ngày nữa?",
     {"intent": "query_exam", "task_query": "", "category": "School", "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.97},
     "query_reply"),
    ("ờm hôm nay trời mưa quá nhỉ",
     {"intent": "unknown", "task_query": "", "category": None, "done_note": None, "remaining": None, "minutes": None, "preferred_time": None, "deadline": None, "confidence": 0.25},
     "clarify"),
]


class TestSubtask1PromptsSchemaAndQuota(unittest.TestCase):
    """Subtask 5.1: prompts.py (strip ID/body, <=30 tasks, few-shot), schema.py (pydantic) & quota 200/ngày."""

    def test_happy_path_prompt_strips_ids_and_body_and_caps_at_30_tasks(self):
        from llm import prompts

        self.assertGreaterEqual(len(prompts.FEW_SHOT_EXAMPLES), 3)
        many_tasks = [
            {
                "id": f"notion-uuid-hidden-{i}",
                "notion_id": f"notion-uuid-hidden-{i}",
                "title": f"Task mở số {i}",
                "category": "School",
                "due": "2026-12-10",
                "remaining_minutes": 45,
                "private_body": "Nội dung chi tiết riêng tư tuyệt đối không gửi",
            }
            for i in range(45)
        ]
        sanitized = prompts.sanitize_open_tasks_for_llm(many_tasks, limit=30)
        self.assertEqual(len(sanitized), 30)
        for item in sanitized:
            self.assertEqual(set(item.keys()), {"title", "category", "due", "remaining_minutes"})

        prompt_txt = prompts.build_llm_prompt(
            "xong task số 1 rồi",
            now_iso="2026-12-08T16:00:00+07:00",
            exam_dates={"INT14135": "2026-12-10"},
            open_tasks=many_tasks,
        )
        self.assertNotIn("notion-uuid-hidden", prompt_txt)
        self.assertNotIn("Nội dung chi tiết riêng tư", prompt_txt)
        self.assertIn("INT14135", prompt_txt)

    def test_edge_cases_pydantic_schema_accepts_fenced_json_and_daily_quota_limit(self):
        from llm.schema import validate_intent_json

        fenced = """```json
        {"intent": "partial", "task_query": "Ôn INT14135", "category": "School",
         "done_note": "lý thuyết", "remaining": "bài tập", "minutes": 60,
         "preferred_time": "tomorrow_morning", "deadline": "2026-12-10", "confidence": 0.91}
        ```"""
        parsed = validate_intent_json(fenced)
        self.assertEqual(parsed.intent, "partial")
        self.assertEqual(parsed.minutes, 60)

        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "agent.db"
            store.init_db(dbp)
            ok1, c1 = store.increment_llm_usage("2026-12-08", max_calls=2, db_path=dbp)
            ok2, c2 = store.increment_llm_usage("2026-12-08", max_calls=2, db_path=dbp)
            ok3, c3 = store.increment_llm_usage("2026-12-08", max_calls=2, db_path=dbp)
            self.assertTrue(ok1 and c1 == 1)
            self.assertTrue(ok2 and c2 == 2)
            self.assertFalse(ok3)
            self.assertEqual(c3, 2)

    def test_error_and_fallback_invalid_intent_or_confidence_out_of_bounds_rejected(self):
        from llm.schema import validate_intent_json

        for bad in [
            "not json at all",
            '{"intent": "delete_everything", "confidence": 0.9}',
            '{"intent": "complete", "confidence": 1.5}',
            '{"task_query": "thiếu intent"}',
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_intent_json(bad)


class TestSubtask2TwentyTwoVietnameseUtterancesAndMatching(unittest.TestCase):
    """Subtask 5.2: 22 câu tiếng Việt mẫu -> parse -> dò task -> preview xác nhận / query / chọn ứng viên."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)
        self.t_now = datetime(2026, 12, 8, 16, 30, tzinfo=common.TZ)

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path_22_vietnamese_utterances_end_to_end_planning(self):
        from llm.assistant import plan_assistant_turn

        self.assertGreaterEqual(len(VIETNAMESE_22_UTTERANCES), 20)
        for text, mocked_obj, expected_mode in VIETNAMESE_22_UTTERANCES:
            with self.subTest(utterance=text):
                res = plan_assistant_turn(
                    user_text=text,
                    open_tasks=SAMPLE_OPEN_TASKS,
                    t_now=self.t_now,
                    llm_fn=lambda _p, obj=mocked_obj: json.dumps(obj, ensure_ascii=False),
                    busy=[],
                    db_path=self.db_path,
                )
                self.assertEqual(res["mode"], expected_mode, msg=f"Utterance failed: {text} -> {res}")
                if expected_mode == "confirm_proposal":
                    self.assertIn("Mình hiểu là", res["message"])
                    self.assertIsNotNone(res.get("short_id"))

    def test_edge_cases_multiple_candidates_returns_select_task_and_low_confidence_clarifies(self):
        from llm.assistant import plan_assistant_turn

        # 'Thi thử bấm giờ ATBMHTTT' khớp cả đề số 1 và đề số 2 (>=0.55) -> hiện select menu chọn task
        ambig_json = {
            "intent": "complete",
            "task_query": "Thi thử bấm giờ ATBMHTTT",
            "category": "School",
            "done_note": None,
            "remaining": None,
            "minutes": None,
            "preferred_time": None,
            "deadline": None,
            "confidence": 0.90,
        }
        res_ambig = plan_assistant_turn(
            user_text="xong thi thử bấm giờ ATBMHTTT rồi",
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=self.t_now,
            llm_fn=lambda _p: json.dumps(ambig_json),
            db_path=self.db_path,
        )
        self.assertEqual(res_ambig["mode"], "select_task")
        self.assertGreaterEqual(len(res_ambig["candidates"]), 2)

        # confidence < 0.6 -> hỏi lại 1 câu ngắn, không tạo đề xuất ghi
        low_conf = dict(ambig_json, confidence=0.45)
        res_low = plan_assistant_turn(
            user_text="xong cái kia rồi",
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=self.t_now,
            llm_fn=lambda _p: json.dumps(low_conf),
            db_path=self.db_path,
        )
        self.assertEqual(res_low["mode"], "clarify")

    def test_error_and_fallback_unmatched_task_query_creates_safe_proposal_or_asks(self):
        from llm.assistant import plan_assistant_turn

        unmatched = {
            "intent": "complete",
            "task_query": "Đọc tài liệu môn Kinh tế lượng nâng cao XYZ",
            "category": "School",
            "done_note": None,
            "remaining": None,
            "minutes": None,
            "preferred_time": None,
            "deadline": None,
            "confidence": 0.88,
        }
        res = plan_assistant_turn(
            user_text="xong đọc tài liệu kinh tế lượng XYZ",
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=self.t_now,
            llm_fn=lambda _p: json.dumps(unmatched),
            db_path=self.db_path,
        )
        # Không khớp task nào đang mở -> vẫn chỉ dừng ở hỏi xác nhận / làm rõ, không tự ghi
        self.assertIn(res["mode"], ("confirm_proposal", "clarify"))


class TestSubtask3FaultFallbackAndZeroWriteBeforeConfirm(unittest.TestCase):
    """Subtask 5.3: JSON hỏng/timeout/vượt quota fallback an toàn & 0 lời gọi ghi trước khi bấm xác nhận."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)
        self.t_now = datetime(2026, 12, 8, 16, 30, tzinfo=common.TZ)

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path_strict_zero_notion_and_gcal_writes_across_all_22_utterances(self):
        from llm.assistant import plan_assistant_turn

        with (
            patch("common.run_complete_task") as mock_ct,
            patch("gcal_writer.create_event") as mock_gcal_create,
            patch("gcal_writer.delete_event") as mock_gcal_del,
            patch("makeup.subtask.create_or_update_child") as mock_sub,
        ):
            for text, mocked_obj, _ in VIETNAMESE_22_UTTERANCES:
                plan_assistant_turn(
                    user_text=text,
                    open_tasks=SAMPLE_OPEN_TASKS,
                    t_now=self.t_now,
                    llm_fn=lambda _p, obj=mocked_obj: json.dumps(obj, ensure_ascii=False),
                    busy=[],
                    db_path=self.db_path,
                )

        mock_ct.assert_not_called()
        mock_gcal_create.assert_not_called()
        mock_gcal_del.assert_not_called()
        mock_sub.assert_not_called()

    def test_edge_cases_quota_exceeded_blocks_llm_call_and_falls_back(self):
        from llm.assistant import plan_assistant_turn

        calls = []

        def _spy_llm(_p: str) -> str:
            calls.append(1)
            return json.dumps(VIETNAMESE_22_UTTERANCES[0][1])

        cfg = dict(common.CONFIG, llm={"enabled": True, "max_calls_per_day": 1, "timeout_seconds": 20})
        r1 = plan_assistant_turn("câu 1", SAMPLE_OPEN_TASKS, self.t_now, llm_fn=_spy_llm, db_path=self.db_path, config=cfg)
        r2 = plan_assistant_turn("câu 2", SAMPLE_OPEN_TASKS, self.t_now, llm_fn=_spy_llm, db_path=self.db_path, config=cfg)
        self.assertEqual(r1["mode"], "confirm_proposal")
        self.assertEqual(r2["mode"], "fallback")
        self.assertIn("/xepbu", r2["message"])
        self.assertEqual(len(calls), 1)

    def test_error_and_fallback_malformed_json_and_timeout_never_write(self):
        from llm.assistant import plan_assistant_turn

        def _timeout_llm(_p: str) -> str:
            raise TimeoutError("LLM timed out after 20s")

        with (
            patch("common.run_complete_task") as mock_ct,
            patch("gcal_writer.create_event") as mock_gcal,
        ):
            r_bad = plan_assistant_turn(
                "xong bài",
                SAMPLE_OPEN_TASKS,
                self.t_now,
                llm_fn=lambda _p: "{json hỏng thiếu ngoặc",
                db_path=self.db_path,
            )
            r_to = plan_assistant_turn(
                "xong bài",
                SAMPLE_OPEN_TASKS,
                self.t_now,
                llm_fn=_timeout_llm,
                db_path=self.db_path,
            )

        self.assertEqual(r_bad["mode"], "fallback")
        self.assertEqual(r_to["mode"], "fallback")
        self.assertIn("/xepbu", r_bad["message"])
        mock_ct.assert_not_called()
        mock_gcal.assert_not_called()


class TestSubtask4DiscordAssistantChannelAndConfirmButtons(unittest.IsolatedAsyncioTestCase):
    """Subtask 5.4: Kênh #trợ-lý owner filter, nút llm:ok / llm:edit / llm:no & docs/LIVE_TEST_phase5.md."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _fake_inter(self, user_id=FAKE_OWNER_ID):
        i = MagicMock()
        i.user = MagicMock()
        i.user.id = user_id
        i.message = MagicMock()
        i.message.embeds = []
        i.message.edit = AsyncMock()
        i.response = MagicMock()
        i.response.is_done.return_value = False
        i.response.defer = AsyncMock()
        i.response.send_message = AsyncMock()
        i.response.send_modal = AsyncMock()
        i.followup = MagicMock()
        i.followup.send = AsyncMock()
        return i

    async def test_happy_path_llm_ok_calls_shared_business_functions_and_no_cancels(self):
        from llm.assistant import plan_assistant_turn, process_llm_decision

        t_now = datetime(2026, 12, 8, 16, 30, tzinfo=common.TZ)
        plan = plan_assistant_turn(
            user_text=VIETNAMESE_22_UTTERANCES[1][0],  # complete Chuẩn hóa APA 7th
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=t_now,
            llm_fn=lambda _p: json.dumps(VIETNAMESE_22_UTTERANCES[1][1], ensure_ascii=False),
            db_path=self.db_path,
        )
        sid = plan["short_id"]

        inter_ok = self._fake_inter(FAKE_OWNER_ID)
        with patch("common.run_complete_task", return_value=True) as mock_ct:
            outcome = await process_llm_decision(
                inter_ok, "ok", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path
            )
        self.assertEqual(outcome, "executed")
        mock_ct.assert_called_once()

        # Nút 'no' (Hủy) -> consume id và không gọi bất kỳ hàm ghi nào
        plan2 = plan_assistant_turn(
            user_text=VIETNAMESE_22_UTTERANCES[2][0],
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=t_now,
            llm_fn=lambda _p: json.dumps(VIETNAMESE_22_UTTERANCES[2][1], ensure_ascii=False),
            db_path=self.db_path,
        )
        inter_no = self._fake_inter(FAKE_OWNER_ID)
        with patch("common.run_complete_task") as mock_ct2:
            out_no = await process_llm_decision(
                inter_no, "no", plan2["short_id"], owner_id=FAKE_OWNER_ID, db_path=self.db_path
            )
        self.assertEqual(out_no, "cancelled")
        mock_ct2.assert_not_called()

    async def test_edge_cases_llm_edit_opens_prefilled_modal_and_channel_filter(self):
        import discord_bot as db
        from llm.assistant import plan_assistant_turn, process_llm_decision

        # config.json mặc định phải để llm.enabled = false (chờ người dùng duyệt D4/D5)
        cfg_disk = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(cfg_disk.get("llm", {}).get("enabled", False))

        msg = MagicMock()
        msg.author.bot = False
        msg.author.id = FAKE_OWNER_ID
        msg.channel.name = "trợ-lý"

        self.assertFalse(db.should_handle_assistant_message(msg, cfg_disk, owner_id=FAKE_OWNER_ID))
        cfg_on = dict(cfg_disk, llm={"enabled": True})
        self.assertTrue(db.should_handle_assistant_message(msg, cfg_on, owner_id=FAKE_OWNER_ID))

        msg.channel.name = "nhắc-lịch"
        self.assertFalse(db.should_handle_assistant_message(msg, cfg_on, owner_id=FAKE_OWNER_ID))

        # Bấm 'Sửa' mở lại Modal đã điền sẵn
        t_now = datetime(2026, 12, 8, 16, 30, tzinfo=common.TZ)
        plan_part = plan_assistant_turn(
            user_text=VIETNAMESE_22_UTTERANCES[0][0],
            open_tasks=SAMPLE_OPEN_TASKS,
            t_now=t_now,
            llm_fn=lambda _p: json.dumps(VIETNAMESE_22_UTTERANCES[0][1], ensure_ascii=False),
            db_path=self.db_path,
        )
        inter_edit = self._fake_inter(FAKE_OWNER_ID)
        out_edit = await process_llm_decision(
            inter_edit, "edit", plan_part["short_id"], owner_id=FAKE_OWNER_ID, db_path=self.db_path
        )
        self.assertEqual(out_edit, "modal_edit")
        inter_edit.response.send_modal.assert_awaited_once()
        opened_modal = inter_edit.response.send_modal.await_args.args[0]
        self.assertEqual(opened_modal.remaining_input.value, "Bài tập chương 4")
        self.assertEqual(opened_modal.minutes_input.value, "60")

    async def test_error_and_fallback_non_owner_rejected_and_live_test_phase5_doc_exists(self):
        from llm.assistant import process_llm_decision

        sid = store.put_component("llm_proposal", {"intent": "complete", "title": "T", "category": "School"}, db_path=self.db_path)
        stranger = self._fake_inter(FAKE_STRANGER_ID)
        res = await process_llm_decision(stranger, "ok", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        self.assertEqual(res, "denied")

        live_doc = ROOT / "docs" / "LIVE_TEST_phase5.md"
        self.assertTrue(live_doc.exists(), "Thiếu docs/LIVE_TEST_phase5.md")
        self.assertIn("v2-phase-4-done", live_doc.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
