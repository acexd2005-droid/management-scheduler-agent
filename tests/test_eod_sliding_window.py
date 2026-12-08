"""Unit tests độc lập cho cơ chế Cửa sổ trượt (Sliding Window <= 5 ngày trước thi) trong eod_reconcile.py.

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: Bảng mốc thi EXAM_DATES trong config.json & nhận diện môn học detect_exam_subject.
- Subtask 2: Bộ lọc bỏ qua thẻ thông báo / sự kiện dài ngày is_ignored_notice_task (Nghỉ phép, ...).
- Subtask 3: Phân tầng partition_overdue_tasks (Tầng 1 active_window vs Tầng 2 backlog_deferred).
- Subtask 4: Phân bổ slot 48h độc quyền cho Tầng 1, bảng Tầng 2 cuối báo cáo & luồng main --dry-run.
"""
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import eod_reconcile as eod  # noqa: E402

SCHOOL_TASKS_DS = eod.DS["School_Tasks"]
SCHOOL_PROJECTS_DS = eod.DS["School_Projects"]
WORKSPACE_TASKS_DS = eod.DS["Workspace_Tasks"]
BACKLOG_LABEL = "Dự phòng — Chỉ lấy làm nếu xong sớm toàn bộ Tầng 1"


def make_notion_task(
    name: str,
    row_id: str,
    status: str = "In Progress",
    due_start: str = "2026-12-05",
    due_end: str | None = None,
    project_ids: list[str] | None = None,
) -> dict:
    due_obj = {"start": due_start}
    if due_end:
        due_obj["end"] = due_end
    return {
        "id": row_id,
        "properties": {
            "Task name": {"type": "title", "title": [{"plain_text": name}]},
            "Status": {"type": "status", "status": {"name": status}},
            "Due": {"type": "date", "date": due_obj if due_start else None},
            "Project": {
                "type": "relation",
                "relation": [{"id": pid} for pid in (project_ids or [])],
            },
        },
    }


def make_notion_project(name: str, row_id: str) -> dict:
    return {
        "id": row_id,
        "properties": {
            "Project name": {"type": "title", "title": [{"plain_text": name}]},
        },
    }


class StubDataSources:
    def __init__(self, rows_by_ds=None, fail_ds_ids=None):
        self.rows_by_ds = rows_by_ds or {}
        self.fail_ds_ids = set(fail_ds_ids or [])

    def query(self, data_source_id: str, start_cursor=None, page_size=100, **kw):
        if data_source_id in self.fail_ds_ids:
            raise RuntimeError(f"Simulated failure for {data_source_id}")
        return {"results": list(self.rows_by_ds.get(data_source_id, [])), "has_more": False}


class StubNotion:
    def __init__(self, rows_by_ds=None, fail_ds_ids=None):
        self.data_sources = StubDataSources(rows_by_ds=rows_by_ds, fail_ds_ids=fail_ds_ids)


class TestSubtask1ExamDatesAndSubjectDetection(unittest.TestCase):
    """Subtask 1: Khai báo EXAM_DATES & nhận diện môn học từ tiêu đề / Project relation."""

    def test_happy_path_config_exam_dates_and_five_subjects(self):
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        exam_cfg = cfg.get("EXAM_DATES") or cfg.get("exam_dates") or {}
        self.assertEqual(exam_cfg.get("SKD1108"), "2026-12-08")
        self.assertEqual(exam_cfg.get("INT14135"), "2026-12-10")
        self.assertEqual(exam_cfg.get("Blockchain"), "2026-12-10")
        self.assertEqual(exam_cfg.get("ATBMHTTT"), "2026-12-21")
        self.assertEqual(exam_cfg.get("QLDL Tài chính"), "2026-12-25")
        self.assertEqual(exam_cfg.get("QTRR"), "2026-12-28")

        cases = [
            ("[P1 - SKD1108] Ghép hoàn chỉnh & thống nhất nội dung", "SKD1108", "2026-12-08"),
            ("[P1 - INT14135] Hệ thống hóa lý thuyết DeFi", "INT14135", "2026-12-10"),
            ("Thi thử bấm giờ 75p Blockchain", "INT14135", "2026-12-10"),
            ("Quét toàn bộ 5 chương ATBMHTTT", "ATBMHTTT", "2026-12-21"),
            ("[P1] Ôn thi QLDL Tài chính - M1.2: PCA & t-SNE", "QLDL Tài chính", "2026-12-25"),
            ("Thi thử bấm giờ 90p QTRR: D22 Đề 2", "QTRR", "2026-12-28"),
        ]
        for title, exp_subj, exp_date in cases:
            with self.subTest(title=title):
                subj, ex_date = eod.detect_exam_subject(title)
                self.assertEqual((subj, ex_date), (exp_subj, exp_date))

    def test_edge_cases_project_relation_fallback_and_multi_subject_earliest_exam(self):
        # 1) Không có mã môn trong tiêu đề nhưng có tên thẻ Project qua Relation
        apa_item = {
            "title": "Hoàn thiện, chuẩn hóa APA 7th, Word (≤40 trang) & in ấn",
            "project_titles": ["SKD1108 • Báo cáo & Thi P1"],
        }
        self.assertEqual(eod.detect_exam_subject(apa_item), ("SKD1108", "2026-12-08"))

        # 2) Task gộp 2 môn (SKD1108 & Blockchain): chọn môn có ngày thi sắp tới gần nhất
        combo = "[P1] Dự phòng ghép bài SKD1108 & Ôn Blockchain"
        self.assertEqual(eod.detect_exam_subject(combo, today_iso="2026-12-07"), ("SKD1108", "2026-12-08"))
        self.assertEqual(eod.detect_exam_subject(combo, today_iso="2026-12-09"), ("INT14135", "2026-12-10"))

        # 3) Tiêu đề viết thường không dấu
        self.assertEqual(
            eod.detect_exam_subject("[p1] on thi qldl tai chinh m3 slm"),
            ("QLDL Tài chính", "2026-12-25"),
        )

    def test_error_and_fallback_empty_or_malformed_exam_dates(self):
        self.assertEqual(eod.detect_exam_subject(""), (None, None))
        self.assertEqual(eod.detect_exam_subject("[P3] Soạn giáo trình + 2 Handouts"), (None, None))

        custom_dates = {"BadSubj": "invalid-date", "SKD1108": "2026-12-08"}
        self.assertEqual(eod.detect_exam_subject("Ôn tập BadSubj", exam_dates=custom_dates), (None, None))
        self.assertEqual(
            eod.detect_exam_subject("Ôn tập SKD1108", exam_dates=custom_dates),
            ("SKD1108", "2026-12-08"),
        )


class TestSubtask2IgnoreNoticeAndLongEventFilter(unittest.TestCase):
    """Subtask 2: Bỏ qua các thẻ mang tính chất thông báo / sự kiện dài ngày (Nghỉ phép, ...)."""

    def test_happy_path_ignores_nghi_phep_and_notice_cards(self):
        self.assertTrue(eod.is_ignored_notice_task({"title": "Nghỉ phép thi cuối kỳ (đến hết 31/12/2026)"}))
        self.assertTrue(eod.is_ignored_notice_task({"title": "[Thông báo] Lịch nghỉ Tết Dương lịch"}))
        self.assertTrue(eod.is_ignored_notice_task({"title": "Tạm nghỉ thực tập CTA tháng 12"}))

    def test_edge_cases_preserves_multi_day_study_tasks_and_ignores_long_generic_spans(self):
        # Task học tập kéo dài 4–10 ngày KHÔNG được bị lọc nhầm
        skd_task = {
            "title": "Hoàn thiện, chuẩn hóa APA 7th, Word (≤40 trang) & in ấn",
            "due": "2026-12-03",
            "due_end": "2026-12-07",
            "project_titles": ["SKD1108 • Báo cáo & Thi P1"],
        }
        atbm_task = {
            "title": "Luyện trọn bộ ngân hàng trắc nghiệm Ch.1–5",
            "due": "2026-12-10",
            "due_end": "2026-12-20",
            "project_titles": ["ATBMHTTT • An toàn & Bảo mật HTTT"],
        }
        code_task = {"title": "Sửa lỗi gửi thông báo rạng sáng", "due": "2026-12-04"}
        self.assertFalse(eod.is_ignored_notice_task(skd_task))
        self.assertFalse(eod.is_ignored_notice_task(atbm_task))
        self.assertFalse(eod.is_ignored_notice_task(code_task))

        # Sự kiện dài ngày (>= 14 ngày) không phải môn thi / [P1] -> bỏ qua
        long_event = {
            "title": "Giai đoạn tạm dừng ca chiều tháng 12",
            "due": "2026-12-01",
            "due_end": "2026-12-31",
        }
        self.assertTrue(eod.is_ignored_notice_task(long_event))

    def test_error_and_fallback_missing_fields_or_bad_due_dates(self):
        self.assertTrue(eod.is_ignored_notice_task({}))
        self.assertTrue(eod.is_ignored_notice_task({"title": "   "}))
        malformed = {"title": "[P1 - SKD1108] Đọc chéo báo cáo", "due": "bad-start", "due_end": "bad-end"}
        self.assertFalse(eod.is_ignored_notice_task(malformed))


class TestSubtask3SlidingWindowPartitioning(unittest.TestCase):
    """Subtask 3: Phân tách Tầng 1 (active_window <= 5 ngày) và Tầng 2 (backlog_deferred > 5 ngày / [P3])."""

    def test_happy_path_splits_tier1_skd1108_int14135_and_tier2_qldl_atbmhttt_qtrr_p3(self):
        raw_items = [
            {
                "id": "t-int",
                "title": "[Quá hạn - Cần xếp bù] [P1 - INT14135] Ôn lý thuyết nền tảng: Đồng thuận, Kiến trúc & CAP",
                "category": "School",
                "due": "2026-12-03",
                "minutes": 60,
            },
            {
                "id": "t-qldl",
                "title": "[Quá hạn - Cần xếp bù] [P1] Ôn thi QLDL Tài chính - M1.2: Giảm chiều dữ liệu PCA & t-SNE",
                "category": "School",
                "due": "2026-12-04",
                "minutes": 90,
            },
            {
                "id": "t-skd",
                "title": "[Quá hạn - Cần xếp bù] [P1 - SKD1108] Ghép hoàn chỉnh & thống nhất nội dung",
                "category": "School",
                "due": "2026-12-04",
                "minutes": 150,
            },
            {
                "id": "t-atbm",
                "title": "[Quá hạn - Cần xếp bù] Quét toàn bộ 5 chương ATBMHTTT",
                "category": "School",
                "due": "2026-12-05",
                "minutes": 90,
            },
            {
                "id": "t-qtrr",
                "title": "[Quá hạn - Cần xếp bù] Thuộc dàn ý 10 câu tự luận QTRR",
                "category": "School",
                "due": "2026-12-05",
                "minutes": 60,
            },
            {
                "id": "t-p3",
                "title": "[P3] Soạn giáo trình + 2 Handouts & audit_and_sync.py",
                "category": "Workspace",
                "due": "2026-12-05",
                "minutes": 60,
            },
            {
                "id": "t-leave",
                "title": "Nghỉ phép thi cuối kỳ (đến hết 31/12/2026)",
                "category": "Workspace",
                "due": "2026-12-03",
                "due_end": "2026-12-31",
                "minutes": 60,
            },
        ]

        tier1, tier2, ignored = eod.partition_overdue_tasks(raw_items, "2026-12-07")
        # Tầng 1 chỉ gồm SKD1108 (08/12) và INT14135 (10/12), ưu tiên SKD1108 xếp trước
        self.assertEqual([x["id"] for x in tier1], ["t-skd", "t-int"])
        # Tầng 2 gồm ATBMHTTT, QLDL Tài chính (dù có tag [P1]), QTRR và việc [P3]
        self.assertEqual({x["id"] for x in tier2}, {"t-qldl", "t-atbm", "t-qtrr", "t-p3"})
        # Thẻ Nghỉ phép bị loại hoàn toàn khỏi cả 2 tầng
        self.assertEqual([x["id"] for x in ignored], ["t-leave"])

    def test_edge_cases_boundary_day_0_day_5_day_6_past_exam_and_urgent_p1_no_subject(self):
        items = [
            {"id": "atbm", "title": "[P1] Ôn ATBMHTTT Ch.1", "category": "School", "due": "2026-12-15", "minutes": 60},
            {"id": "skd-old", "title": "[P1 - SKD1108] Mục cũ", "category": "School", "due": "2026-12-07", "minutes": 60},
            {"id": "p1-gen", "title": "[P1] Nộp hồ sơ học vụ khẩn", "category": "School", "due": "2026-12-15", "minutes": 30},
            {"id": "habit", "title": "Tập gym 45p", "category": "Habit", "due": "2026-12-15", "minutes": 45},
        ]
        # Ngày 15/12: ATBMHTTT (21/12) còn 6 ngày -> Tầng 2; [P1] không gắn môn xa -> Tầng 1
        t1_d6, t2_d6, _ = eod.partition_overdue_tasks(items, "2026-12-15")
        self.assertEqual([x["id"] for x in t1_d6], ["p1-gen"])
        self.assertEqual({x["id"] for x in t2_d6}, {"atbm", "skd-old", "habit"})

        # Ngày 16/12: ATBMHTTT (21/12) còn đúng 5 ngày -> nhảy vào Tầng 1; SKD1108 (08/12) đã qua -> ở lại Tầng 2
        t1_d5, t2_d5, _ = eod.partition_overdue_tasks(items, "2026-12-16")
        self.assertEqual([x["id"] for x in t1_d5], ["atbm", "p1-gen"])
        self.assertEqual({x["id"] for x in t2_d5}, {"skd-old", "habit"})

        # Đúng ngày thi (còn 0 ngày): vẫn thuộc Tầng 1
        t1_d0, _, _ = eod.partition_overdue_tasks(
            [{"id": "atbm-d0", "title": "[THI P1] ATBMHTTT", "category": "School", "due": "2026-12-21", "minutes": 90}],
            "2026-12-21",
        )
        self.assertEqual([x["id"] for x in t1_d0], ["atbm-d0"])

    def test_error_and_fallback_empty_input_and_notion_project_lookup_failure(self):
        self.assertEqual(eod.partition_overdue_tasks([], "2026-12-07"), ([], [], []))

        # Khi School_Projects có dữ liệu: task không ghi mã môn trong tên vẫn nhận diện được qua Relation
        s_rows = [
            make_notion_task(
                "Hoàn thiện, chuẩn hóa APA 7th, Word (≤40 trang) & in ấn",
                row_id="s-apa",
                due_start="2026-12-03",
                due_end="2026-12-07",
                project_ids=["proj-skd"],
            )
        ]
        p_rows = [make_notion_project("SKD1108 • Báo cáo & Thi P1", "proj-skd")]
        notion_ok = StubNotion(rows_by_ds={SCHOOL_TASKS_DS: s_rows, SCHOOL_PROJECTS_DS: p_rows, WORKSPACE_TASKS_DS: []})
        fetched_ok = eod.fetch_notion_overdue_tasks(notion_ok, "2026-12-07")
        t1_ok, _, _ = eod.partition_overdue_tasks(fetched_ok, "2026-12-07")
        self.assertEqual([x["id"] for x in t1_ok], ["s-apa"])

        # Khi truy vấn bảng Projects bị lỗi mạng: không làm crash fetch_notion_overdue_tasks
        notion_proj_err = StubNotion(
            rows_by_ds={SCHOOL_TASKS_DS: s_rows, WORKSPACE_TASKS_DS: []},
            fail_ds_ids={SCHOOL_PROJECTS_DS},
        )
        fetched_fallback = eod.fetch_notion_overdue_tasks(notion_proj_err, "2026-12-07")
        self.assertEqual(len(fetched_fallback), 1)
        self.assertEqual(fetched_fallback[0]["id"], "s-apa")


class TestSubtask4SlotAllocationAndReportOutput(unittest.TestCase):
    """Subtask 4: Slot 48h chỉ cấp cho Tầng 1, bảng Tầng 2 ở cuối báo cáo & kiểm chứng --dry-run."""

    def test_happy_path_slots_allocated_exclusively_to_tier1_and_tier2_table_at_end(self):
        raw_items = [
            {"id": "skd-1", "title": "[P1 - SKD1108] Ghép bài", "category": "School", "due": "2026-12-04", "minutes": 60},
            {"id": "qldl-1", "title": "[P1] Ôn thi QLDL Tài chính - M1.2", "category": "School", "due": "2026-12-04", "minutes": 60},
            {"id": "p3-1", "title": "[P3] Soạn giáo trình + 2 Handouts", "category": "Workspace", "due": "2026-12-05", "minutes": 60},
            {"id": "leave-1", "title": "Nghỉ phép thi cuối kỳ", "category": "Workspace", "due": "2026-12-03", "minutes": 60},
        ]
        tier1, tier2, ignored = eod.partition_overdue_tasks(raw_items, "2026-12-07")
        t0 = datetime(2026, 12, 7, 8, 0, tzinfo=eod.TZ)
        # Có 2 slot trống (mỗi slot 60p), nhưng Tầng 1 chỉ cần 60p -> slot thứ 2 KHÔNG được gán cho Tầng 2
        slots = [(t0, t0 + timedelta(minutes=60)), (t0 + timedelta(hours=2), t0 + timedelta(hours=3))]
        sug = eod.suggest(tier1, slots)
        self.assertEqual(set(sug.keys()), {"skd-1"})

        checks = [{"category": "School", "title": "[P1 - SKD1108] Định dạng Word", "created": "2026-12-06T17:18:00+07:00"}]
        report = eod.render_eod_report(
            datetime(2026, 12, 7, 22, 45, tzinfo=eod.TZ),
            tier1,
            tier2,
            sug,
            checks,
            errors=[],
            ignored_items=ignored,
        )
        self.assertEqual(report.count("👉"), 1)
        self.assertIn(BACKLOG_LABEL, report)
        self.assertNotIn("Nghỉ phép thi cuối kỳ", report)

        # Bảng Tầng 2 phải nằm ở cuối báo cáo (sau cả mục Cần xác nhận) và là bảng Markdown
        idx_check = report.index("Cần xác nhận")
        idx_tier2 = report.index(BACKLOG_LABEL)
        self.assertGreater(idx_tier2, idx_check)
        tail_section = report[idx_tier2:]
        self.assertIn("|", tail_section)
        self.assertIn("QLDL Tài chính", tail_section)
        self.assertIn("[P3] Soạn giáo trình + 2 Handouts", tail_section)
        self.assertNotIn("👉", tail_section)

    def test_edge_cases_only_tier2_tasks_or_pipe_char_in_title_or_all_empty(self):
        t_now = datetime(2026, 12, 7, 22, 45, tzinfo=eod.TZ)
        # 1) Chỉ có Tầng 2 + tiêu đề chứa ký tự '|'
        tier1, tier2, ignored = eod.partition_overdue_tasks(
            [{"id": "p3-pipe", "title": "[P3] Soạn bài | Handout 1", "category": "Workspace", "due": "2026-12-05", "minutes": 45}],
            "2026-12-07",
        )
        rep_only_t2 = eod.render_eod_report(t_now, tier1, tier2, {}, [], errors=[], ignored_items=ignored)
        self.assertNotIn("👉", rep_only_t2)
        self.assertIn(BACKLOG_LABEL, rep_only_t2)
        self.assertIn("[P3] Soạn bài \\| Handout 1", rep_only_t2)

        # 2) Hoàn toàn trống
        rep_empty = eod.render_eod_report(t_now, [], [], {}, [], errors=[], ignored_items=[])
        self.assertIn("🎉 Không có việc tồn đọng.", rep_empty)

    def test_error_and_fallback_main_dry_run_no_writes_and_handles_local_fallback(self):
        fake_overdue = [
            {"id": "1", "title": "[P1 - INT14135] Hệ thống hóa DeFi", "category": "School", "due": "2026-12-06", "minutes": 60},
            {"id": "2", "title": "[P1] Ôn thi ATBMHTTT Ch.2", "category": "School", "due": "2026-12-06", "minutes": 60},
            {"id": "3", "title": "Nghỉ phép thi cuối kỳ", "category": "Workspace", "due": "2026-12-03", "minutes": 60},
        ]
        buf = io.StringIO()
        with (
            patch.object(eod, "load_state", return_value={"pending": [], "eod_done": {}, "events": {}, "asks": {}}),
            patch.object(eod, "load_eod_overdue_items", return_value=(fake_overdue, "Notion Tasks DB: offline")),
            patch.object(eod, "busy_intervals", return_value=([], [])),
            patch.object(eod, "save_state") as mock_save,
            patch.object(eod, "ntfy_publish") as mock_ntfy,
            patch.object(eod, "notify") as mock_notify,
            patch("sys.stdout", buf),
        ):
            eod.main(["--dry-run", "--no-dialog", "--now", "2026-12-07T22:45:00+07:00"])

        out = buf.getvalue()
        self.assertIn("[DRY-RUN]", out)
        self.assertIn("INT14135", out)
        self.assertIn(BACKLOG_LABEL, out)
        self.assertIn("ATBMHTTT", out)
        self.assertNotIn("Nghỉ phép thi cuối kỳ", out)
        self.assertIn("Notion Tasks DB: offline", out)
        mock_save.assert_not_called()
        mock_ntfy.assert_not_called()
        mock_notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
