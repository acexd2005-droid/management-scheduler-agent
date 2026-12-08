"""Unit tests độc lập cho nâng cấp Notion Upsert, Project Relation & EOD Reconcile.

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: resolve_project_relation (ánh xạ từ khóa môn học -> thẻ Project).
- Subtask 2: Upsert nhánh completed & partial + ghi note vào body thẻ Task + không ghi tràn trang School/Workspace.
- Subtask 3: Upsert nhánh overdue + dedupe >= 0.85 + tắt ghi checkbox Pending cho School/Workspace (giữ Habit).
- Subtask 4: eod_reconcile đọc trực tiếp từ School_Tasks & Workspace_Tasks DB (Status != Done, Due <= hôm nay) + fallback lỗi mạng.
"""
from datetime import date
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import complete_task as ct  # noqa: E402
import eod_reconcile as eod  # noqa: E402

SCHOOL_TASKS_DS = ct.DS["School_Tasks"]
SCHOOL_PROJECTS_DS = ct.DS["School_Projects"]
WORKSPACE_TASKS_DS = ct.DS["Workspace_Tasks"]
WORKSPACE_PROJECTS_DS = ct.DS["Workspace_Projects"]
HABIT_DS = ct.DS["Habit_Tracker"]
SCHOOL_PAGE = ct.CAT_PAGE["School"]
WORKSPACE_PAGE = ct.CAT_PAGE["Workspace"]
HABIT_PAGE = ct.CAT_PAGE["Habit"]


def make_task_row(
    name: str,
    row_id: str = "task-1",
    status: str = "Not Started",
    due: str | None = None,
    project_ids: list[str] | None = None,
) -> dict:
    return {
        "id": row_id,
        "properties": {
            "Task name": {"type": "title", "title": [{"plain_text": name}]},
            "Status": {"type": "status", "status": {"name": status}},
            "Due": {"type": "date", "date": {"start": due} if due else None},
            "Project": {
                "type": "relation",
                "relation": [{"id": pid} for pid in (project_ids or [])],
            },
        },
    }


def make_project_row(name: str, row_id: str) -> dict:
    return {
        "id": row_id,
        "properties": {
            "Project name": {"type": "title", "title": [{"plain_text": name}]},
        },
    }


DEFAULT_SCHOOL_SCHEMA = {
    "properties": {
        "Task name": {"type": "title"},
        "Status": {"type": "status"},
        "Due": {"type": "date"},
        "Priority": {"type": "select"},
        "Completed on": {"type": "date"},
        "Sub-tasks": {"type": "relation", "relation": {"data_source_id": SCHOOL_TASKS_DS}},
        "Project": {"type": "relation", "relation": {"data_source_id": SCHOOL_PROJECTS_DS}},
    }
}

DEFAULT_WORKSPACE_SCHEMA = {
    "properties": {
        "Task name": {"type": "title"},
        "Status": {"type": "status"},
        "Due": {"type": "date"},
        "Priority": {"type": "select"},
        "Completed on": {"type": "date"},
        "Project": {"type": "relation", "relation": {"data_source_id": WORKSPACE_PROJECTS_DS}},
    }
}

DEFAULT_PROJECT_ROWS = [
    make_project_row("INT14135 • Tiền số & Công nghệ Blockchain", "proj-int14135"),
    make_project_row("SKD1108 • PPL NCKH", "proj-skd1108"),
    make_project_row("ATBMHTTT • An toàn & Bảo mật HTTT", "proj-atbm"),
    make_project_row("QLDL Tài chính quy mô lớn", "proj-qldl"),
    make_project_row("QTRR • Quản trị rủi ro tài chính", "proj-qtrr"),
]


class MockDataSources:
    def __init__(self, rows_by_ds=None, schemas_by_ds=None, fail_retrieve=False, fail_query=False):
        self.rows_by_ds = rows_by_ds or {}
        self.schemas_by_ds = schemas_by_ds if schemas_by_ds is not None else {
            SCHOOL_TASKS_DS: DEFAULT_SCHOOL_SCHEMA,
            WORKSPACE_TASKS_DS: DEFAULT_WORKSPACE_SCHEMA,
        }
        self.fail_retrieve = fail_retrieve
        self.fail_query = fail_query
        self.queries = []

    def retrieve(self, data_source_id: str):
        if self.fail_retrieve:
            raise RuntimeError("Simulated retrieve failure")
        if data_source_id not in self.schemas_by_ds:
            raise KeyError(f"Missing schema for {data_source_id}")
        return self.schemas_by_ds[data_source_id]

    def query(self, data_source_id: str, start_cursor=None, page_size=100, **kw):
        if self.fail_query:
            raise RuntimeError("Simulated Notion query network error")
        self.queries.append({"data_source_id": data_source_id, **kw})
        rows = list(self.rows_by_ds.get(data_source_id, []))
        flt = kw.get("filter") or {}
        if flt.get("property") == "Status":
            st_flt = flt.get("status", {})
            if "equals" in st_flt:
                rows = [
                    r for r in rows
                    if r["properties"].get("Status", {}).get("status", {}).get("name") == st_flt["equals"]
                ]
            elif "does_not_equal" in st_flt:
                rows = [
                    r for r in rows
                    if r["properties"].get("Status", {}).get("status", {}).get("name") != st_flt["does_not_equal"]
                ]
        elif "and" in flt:
            for cond in flt["and"]:
                if cond.get("property") == "Status":
                    st_flt = cond.get("status", {})
                    if "does_not_equal" in st_flt:
                        rows = [
                            r for r in rows
                            if r["properties"].get("Status", {}).get("status", {}).get("name")
                            != st_flt["does_not_equal"]
                        ]
        return {"results": rows, "has_more": False}


class MockPages:
    def __init__(self):
        self.created = []
        self.updated = []
        self._seq = 0

    def create(self, **kw):
        self._seq += 1
        new_id = f"created-card-{self._seq}"
        rec = {"id": new_id, **kw}
        self.created.append(rec)
        return {"id": new_id}

    def update(self, **kw):
        self.updated.append(kw)
        return {"id": kw.get("page_id")}


class MockBlocksChildren:
    def __init__(self, existing_blocks_by_id=None):
        self.existing = existing_blocks_by_id or {}
        self.appended = []
        self.listed = []

    def list(self, block_id: str, start_cursor=None, page_size=100):
        self.listed.append(block_id)
        return {"results": self.existing.get(block_id, []), "has_more": False}

    def append(self, block_id: str, children: list, after=None):
        self.appended.append({"block_id": block_id, "children": children, "after": after})
        return {"results": [{"id": "heading-created-1"}]}


class MockBlocks:
    def __init__(self, existing_blocks_by_id=None):
        self.children = MockBlocksChildren(existing_blocks_by_id)


class MockNotion:
    def __init__(self, rows_by_ds=None, schemas_by_ds=None, fail_retrieve=False, fail_query=False):
        self.data_sources = MockDataSources(
            rows_by_ds=rows_by_ds,
            schemas_by_ds=schemas_by_ds,
            fail_retrieve=fail_retrieve,
            fail_query=fail_query,
        )
        self.pages = MockPages()
        self.blocks = MockBlocks()


class TestSubtask1ProjectRelation(unittest.TestCase):
    """Subtask 1: Ánh xạ từ khóa môn học sang Relation bảng Projects (Safe-optional)."""

    def test_happy_path_all_five_subjects_and_canonical_names(self):
        notion = MockNotion(rows_by_ds={SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS})
        cases = [
            ("[P1 - INT14135] Hệ phi quản trị (P1)", "proj-int14135"),
            ("Thi thử bấm giờ 75p Blockchain", "proj-int14135"),
            ("[P1 - SKD1108] Chuẩn hóa Danh mục TLTK APA 7th", "proj-skd1108"),
            ("Thi thử bấm giờ ATBMHTTT #2", "proj-atbm"),
            ("[P1] Ôn thi QLDL Tài chính - M3.1: SLM", "proj-qldl"),
            ("Thi thử bấm giờ 90p QTRR: D21 Đề 4", "proj-qtrr"),
        ]
        for title, expected_id in cases:
            with self.subTest(title=title):
                col, pid, _ = ct.resolve_project_relation(notion, SCHOOL_TASKS_DS, "School", title)
                self.assertEqual(col, "Project")
                self.assertEqual(pid, expected_id)

        # Cũng khớp nếu trên Notion đặt tên đúng chuẩn ngắn gọn (Blockchain INT14135, BTL SKD1108)
        canonical_projects = [
            make_project_row("Blockchain INT14135", "p-bc"),
            make_project_row("BTL SKD1108", "p-skd"),
        ]
        notion2 = MockNotion(rows_by_ds={SCHOOL_PROJECTS_DS: canonical_projects})
        self.assertEqual(
            ct.resolve_project_relation(notion2, SCHOOL_TASKS_DS, "School", "Ôn tập INT14135")[1],
            "p-bc",
        )
        self.assertEqual(
            ct.resolve_project_relation(notion2, SCHOOL_TASKS_DS, "School", "Nộp bài SKD1108")[1],
            "p-skd",
        )

    def test_edge_cases_empty_non_school_and_no_keyword(self):
        notion = MockNotion(rows_by_ds={SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS})
        self.assertEqual(ct.resolve_project_relation(notion, SCHOOL_TASKS_DS, "School", ""), (None, None, None))
        self.assertEqual(
            ct.resolve_project_relation(notion, SCHOOL_TASKS_DS, "School", "Đọc sách kỹ năng mềm"),
            (None, None, None),
        )
        self.assertEqual(
            ct.resolve_project_relation(notion, WORKSPACE_TASKS_DS, "Workspace", "Dạy TOEIC INT14135"),
            (None, None, None),
        )

    def test_error_and_fallback_missing_relation_or_missing_card_or_api_error(self):
        # 1) Schema chưa có cột Relation sang Projects
        schema_no_rel = {
            "properties": {
                "Task name": {"type": "title"},
                "Status": {"type": "status"},
                "Sub-tasks": {"type": "relation", "relation": {"data_source_id": SCHOOL_TASKS_DS}},
            }
        }
        n_no_col = MockNotion(
            rows_by_ds={SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS},
            schemas_by_ds={SCHOOL_TASKS_DS: schema_no_rel},
        )
        self.assertEqual(
            ct.resolve_project_relation(n_no_col, SCHOOL_TASKS_DS, "School", "Ôn thi QTRR"),
            (None, None, None),
        )

        # 2) Bảng Projects chưa tạo thẻ tương ứng
        n_no_card = MockNotion(rows_by_ds={SCHOOL_PROJECTS_DS: []})
        self.assertEqual(
            ct.resolve_project_relation(n_no_card, SCHOOL_TASKS_DS, "School", "Ôn thi QTRR"),
            (None, None, None),
        )

        # 3) Lỗi mạng / retrieve exception không làm crash
        n_err = MockNotion(rows_by_ds={SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS}, fail_retrieve=True)
        self.assertEqual(
            ct.resolve_project_relation(n_err, SCHOOL_TASKS_DS, "School", "Ôn thi QTRR"),
            (None, None, None),
        )


class TestSubtask2UpsertCompleteAndPartial(unittest.TestCase):
    """Subtask 2: Upsert completed & partial + ghi note vào body thẻ Task + tắt fallback ra trang School/Workspace."""

    def test_happy_path_complete_creates_new_card_and_appends_note_to_card_body(self):
        notion = MockNotion(rows_by_ds={SCHOOL_TASKS_DS: [], SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS})
        title = "[P1 - INT14135] Hệ phi quản trị (P2): Code Stable Matching"
        res = ct.complete(
            notion,
            title,
            "School",
            "2026-12-05T21:37:00+07:00",
            "05/12 21:37",
            "21:37 05/12/2026",
            False,
            note="Đã code xong thuật toán Gale-Shapley",
        )
        self.assertEqual(len(notion.pages.created), 1)
        created = notion.pages.created[0]
        self.assertEqual(created["parent"], {"type": "data_source_id", "data_source_id": SCHOOL_TASKS_DS})
        props = created["properties"]
        self.assertEqual(props["Task name"]["title"][0]["text"]["content"], title)
        self.assertEqual(props["Status"], {"status": {"name": "Done"}})
        self.assertEqual(props["Completed on"], {"date": {"start": "2026-12-05"}})
        self.assertEqual(props["Project"], {"relation": [{"id": "proj-int14135"}]})

        # Note phải ghi vào chính thẻ vừa tạo (created-card-1), tuyệt đối không ghi ra SCHOOL_PAGE
        self.assertEqual(len(notion.blocks.children.appended), 1)
        app = notion.blocks.children.appended[0]
        self.assertEqual(app["block_id"], "created-card-1")
        self.assertNotEqual(app["block_id"], SCHOOL_PAGE)
        bullet_txt = app["children"][0]["bulleted_list_item"]["rich_text"][0]["text"]["content"]
        self.assertEqual(bullet_txt, "[05/12 21:37] Tiến độ: Đã code xong thuật toán Gale-Shapley")
        self.assertIn("Done", res)

    def test_happy_path_partial_creates_new_card_note_and_continue_subtask(self):
        notion = MockNotion(rows_by_ds={SCHOOL_TASKS_DS: [], SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS})
        title = "[P1 - SKD1108] Chuẩn hóa Danh mục TLTK APA 7th"
        ct.mark_partial(
            notion,
            title,
            "School",
            "05/12 17:26",
            False,
            note="Đã rà 15/30 tài liệu",
            next_task="Rà nốt 15 tài liệu còn lại",
            base_date=date(2026, 12, 5),
        )
        # 2 thẻ được tạo trong School_Tasks: thẻ gốc (In Progress) và thẻ phụ [Tiếp tục] (Not Started, Due=2026-12-06)
        self.assertEqual(len(notion.pages.created), 2)
        main_card, sub_card = notion.pages.created[0], notion.pages.created[1]
        self.assertEqual(main_card["properties"]["Task name"]["title"][0]["text"]["content"], title)
        self.assertEqual(main_card["properties"]["Status"], {"status": {"name": "In Progress"}})
        self.assertEqual(main_card["properties"]["Project"], {"relation": [{"id": "proj-skd1108"}]})

        self.assertEqual(
            sub_card["properties"]["Task name"]["title"][0]["text"]["content"],
            "[Tiếp tục] Rà nốt 15 tài liệu còn lại",
        )
        self.assertEqual(sub_card["properties"]["Status"], {"status": {"name": "Not Started"}})
        self.assertEqual(sub_card["properties"]["Due"], {"date": {"start": "2026-12-06"}})
        self.assertEqual(sub_card["properties"]["Priority"], {"select": {"name": "High"}})
        self.assertEqual(sub_card["properties"]["Project"], {"relation": [{"id": "proj-skd1108"}]})

        # Note chỉ append vào thẻ gốc created-card-1, không chạm vào SCHOOL_PAGE
        self.assertEqual(len(notion.blocks.children.appended), 1)
        self.assertEqual(notion.blocks.children.appended[0]["block_id"], "created-card-1")

    def test_edge_cases_existing_row_preserves_existing_project_and_dry_run_no_writes(self):
        existing_row = make_task_row(
            "Hoàn thiện Mô phỏng Mesa 3 ABM",
            row_id="existing-mesa",
            status="In Progress",
            project_ids=["proj-custom-mesa"],
        )
        notion = MockNotion(
            rows_by_ds={SCHOOL_TASKS_DS: [existing_row], SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS}
        )
        # Dry-run với task mới: không được gọi pages.create hay blocks.children.append
        ct.complete(
            notion,
            "Bài đọc mới QTRR chương 5",
            "School",
            "2026-12-05T22:00:00+07:00",
            "05/12 22:00",
            "22:00 05/12/2026",
            True,
            note="Ghi chú thử",
        )
        self.assertEqual(len(notion.pages.created), 0)
        self.assertEqual(len(notion.blocks.children.appended), 0)

        # Cập nhật dòng đã có sẵn Project -> không ghi đè Project cũ
        ct.complete(
            notion,
            "Hoàn thiện Mô phỏng Mesa 3 ABM",
            "School",
            "2026-12-05T22:05:00+07:00",
            "05/12 22:05",
            "22:05 05/12/2026",
            False,
            note="",
        )
        self.assertEqual(len(notion.pages.updated), 1)
        upd = notion.pages.updated[0]
        self.assertEqual(upd["page_id"], "existing-mesa")
        self.assertNotIn("Project", upd["properties"])
        self.assertEqual(len(notion.blocks.children.appended), 0)

    def test_error_and_fallback_workspace_unmatched_upserts_without_project_error(self):
        notion = MockNotion(rows_by_ds={WORKSPACE_TASKS_DS: []})
        ct.mark_partial(
            notion,
            "Soạn đề kiểm tra lớp TOEIC buổi tối",
            "Workspace",
            "05/12 20:00",
            False,
            note="Chưa phản hồi popup hậu kiểm (timeout/đóng)",
            base_date=date(2026, 12, 5),
        )
        self.assertEqual(len(notion.pages.created), 1)
        self.assertEqual(
            notion.pages.created[0]["parent"],
            {"type": "data_source_id", "data_source_id": WORKSPACE_TASKS_DS},
        )
        self.assertEqual(notion.blocks.children.appended[0]["block_id"], "created-card-1")
        for app in notion.blocks.children.appended:
            self.assertNotIn(app["block_id"], (SCHOOL_PAGE, WORKSPACE_PAGE))


class TestSubtask3UpsertOverdueAndNoPageCheckbox(unittest.TestCase):
    """Subtask 3: Upsert overdue + dedupe >= 0.85 + tắt ghi checkbox Pending cho School/Workspace."""

    def test_happy_path_overdue_creates_card_in_db_without_touching_school_page(self):
        notion = MockNotion(rows_by_ds={SCHOOL_TASKS_DS: [], SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS})
        ct.mark_overdue(
            notion,
            "[P1] Ôn thi QLDL Tài chính - M4: Redpanda & Flink",
            "School",
            90,
            "22:10 05/12/2026",
            False,
            ts_short="05/12 22:10",
            note="Bận lịch đột xuất",
            today_iso="2026-12-05",
        )
        # Không liệt kê hay ghi bất kỳ block to_do/heading nào lên trang School
        self.assertEqual(notion.blocks.children.listed, [])
        self.assertEqual(len(notion.pages.created), 1)
        created = notion.pages.created[0]
        props = created["properties"]
        self.assertEqual(
            props["Task name"]["title"][0]["text"]["content"],
            "[Quá hạn - Cần xếp bù] [P1] Ôn thi QLDL Tài chính - M4: Redpanda & Flink",
        )
        self.assertEqual(props["Status"], {"status": {"name": "In Progress"}})
        self.assertEqual(props["Priority"], {"select": {"name": "High"}})
        self.assertEqual(props["Due"], {"date": {"start": "2026-12-05"}})
        self.assertEqual(props["Project"], {"relation": [{"id": "proj-qldl"}]})
        # Note ghi vào body thẻ mới tạo
        self.assertEqual(len(notion.blocks.children.appended), 1)
        self.assertEqual(notion.blocks.children.appended[0]["block_id"], "created-card-1")

    def test_edge_cases_dedupe_existing_overdue_and_habit_preserves_pending_checkbox(self):
        existing_overdue = make_task_row(
            "[Quá hạn - Cần xếp bù] Thi thử ATBMHTTT #2 (15:30–17:00)",
            row_id="ovd-atbm-2",
            status="Not Started",
            due="2026-12-03",
            project_ids=[],
        )
        notion = MockNotion(
            rows_by_ds={SCHOOL_TASKS_DS: [existing_overdue], SCHOOL_PROJECTS_DS: DEFAULT_PROJECT_ROWS}
        )
        ct.mark_overdue(
            notion,
            "[Quá hạn - Cần xếp bù] Thi thử ATBMHTTT #2",
            "School",
            90,
            "22:15 05/12/2026",
            False,
            today_iso="2026-12-05",
        )
        self.assertEqual(len(notion.pages.created), 0)
        self.assertEqual(len(notion.pages.updated), 1)
        upd = notion.pages.updated[0]
        self.assertEqual(upd["page_id"], "ovd-atbm-2")
        self.assertEqual(upd["properties"]["Status"], {"status": {"name": "In Progress"}})
        self.assertEqual(upd["properties"]["Due"], {"date": {"start": "2026-12-05"}})
        self.assertEqual(upd["properties"]["Priority"], {"select": {"name": "High"}})
        self.assertEqual(upd["properties"]["Project"], {"relation": [{"id": "proj-atbm"}]})
        self.assertEqual(notion.blocks.children.appended, [])

        # Habit vẫn giữ nguyên hành vi ghi to_do dưới Pending / Cần xếp lịch bù trên HABIT_PAGE
        notion_habit = MockNotion()
        ct.mark_overdue(notion_habit, "Chạy bộ 30 phút", "Habit", 30, "22:20 05/12/2026", False)
        self.assertIn(HABIT_PAGE, notion_habit.blocks.children.listed)
        appended_targets = [a["block_id"] for a in notion_habit.blocks.children.appended]
        self.assertIn(HABIT_PAGE, appended_targets)

    def test_error_and_fallback_legacy_fake_notion_without_retrieve_still_works(self):
        class LegacyDS:
            def query(self, **kw):
                return {"results": [], "has_more": False}

        class LegacyNotion:
            def __init__(self):
                self.data_sources = LegacyDS()
                self.pages = MockPages()
                self.blocks = MockBlocks()

        legacy = LegacyNotion()
        out = ct.mark_overdue(legacy, "Thi thử ATBMHTTT #9", "School", 60, "22:30 05/12/2026", False)
        self.assertIn("[Quá hạn - Cần xếp bù] Thi thử ATBMHTTT #9", out)
        self.assertEqual(len(legacy.pages.created), 1)
        self.assertEqual(legacy.blocks.children.appended, [])


class TestSubtask4EodNotionReconcile(unittest.TestCase):
    """Subtask 4: EOD 22:45 đọc trực tiếp từ School_Tasks & Workspace_Tasks DB (Status != Done, Due <= hôm nay)."""

    def test_happy_path_fetches_due_on_or_before_today_and_ignores_school_page_blocks(self):
        school_rows = [
            make_task_row(
                "[Quá hạn - Cần xếp bù] [P1] Ôn thi QLDL Tài chính - M3.1",
                row_id="s-due-today",
                status="In Progress",
                due="2026-12-05",
            ),
            make_task_row(
                "Hoàn thiện, chuẩn hóa APA 7th",
                row_id="s-past-due",
                status="Not Started",
                due="2026-12-03",
            ),
            make_task_row(
                "Thi thử viết tay QLDL Tài chính #1",
                row_id="s-future",
                status="Not Started",
                due="2026-12-16",
            ),
            make_task_row(
                "Task đã hoàn thành hôm qua",
                row_id="s-done",
                status="Done",
                due="2026-12-04",
            ),
        ]
        ws_rows = [
            make_task_row(
                "[P3] Soạn giáo trình + 2 Handouts",
                row_id="w-due-today-dt",
                status="Not Started",
                due="2026-12-05T22:00:00.000+07:00",
            ),
        ]
        notion = MockNotion(rows_by_ds={SCHOOL_TASKS_DS: school_rows, WORKSPACE_TASKS_DS: ws_rows})
        state_pending = [
            {
                "id": "loc1",
                "title": "[P1] Ôn thi QLDL Tài chính - M3.1",
                "category": "School",
                "status": "overdue",
                "minutes": 90,
            }
        ]
        items = eod.fetch_notion_overdue_tasks(notion, "2026-12-05", state_pending=state_pending)
        ids = [it["id"] for it in items]
        self.assertEqual(ids, ["s-past-due", "s-due-today", "w-due-today-dt"])
        mins_by_id = {it["id"]: it["minutes"] for it in items}
        self.assertEqual(mins_by_id["s-due-today"], 90)
        self.assertEqual(mins_by_id["s-past-due"], ct.CONFIG["eod"]["default_makeup_minutes"])
        # Tuyệt đối không đọc block trên trang School/Workspace
        self.assertEqual(notion.blocks.children.listed, [])

    def test_edge_cases_archived_no_due_and_habit_state_preserved(self):
        school_rows = [
            make_task_row("Task không có Due", row_id="s-nodue", status="In Progress", due=None),
            make_task_row("Task đã lưu trữ", row_id="s-arch", status="Archived", due="2026-12-01"),
        ]
        notion = MockNotion(rows_by_ds={SCHOOL_TASKS_DS: school_rows, WORKSPACE_TASKS_DS: []})
        st = {
            "pending": [
                # Stale School item trong state.json đã bị xóa/Done trên Notion -> không được lọt vào
                {"id": "stale-s", "title": "Việc cũ đã xóa trên Notion", "category": "School", "status": "overdue", "minutes": 75},
                # Habit item vẫn được giữ vì Habit không nằm trong School/Workspace Tasks DB
                {"id": "hab-1", "title": "Tập gym 45p", "category": "Habit", "status": "overdue", "minutes": 45},
            ]
        }
        items, err = eod.load_eod_overdue_items("2026-12-05", st, notion=notion)
        self.assertIsNone(err)
        self.assertEqual([it["id"] for it in items], ["hab-1"])

    def test_error_and_fallback_notion_query_failure_falls_back_to_local_state(self):
        notion = MockNotion(fail_query=True)
        st = {
            "pending": [
                {"id": "fallback-1", "title": "Ôn QTRR", "category": "School", "status": "overdue", "minutes": 60},
            ]
        }
        items, err = eod.load_eod_overdue_items("2026-12-05", st, notion=notion)
        self.assertIsNotNone(err)
        self.assertIn("Notion", err)
        self.assertEqual([it["id"] for it in items], ["fallback-1"])


if __name__ == "__main__":
    unittest.main()
