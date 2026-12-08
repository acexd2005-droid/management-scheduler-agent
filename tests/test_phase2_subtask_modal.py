"""Unit tests độc lập cho Phase 2: Migrate Notion Schema, parse_minutes/deadline, Subtask Engine & Modal 4 ô.

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: scripts/migrate_notion_schema.py (--dry-run, idempotent lần 2 không đổi gì, backup schema JSON).
- Subtask 2: scripts/makeup/subtask.py -> parse_minutes (10..480, 1h, 1h30, 90p, 90', 0, rỗng, abc, 1h75) & resolve_deadline.
- Subtask 3: create_or_update_child (tạo mới, dedupe, giới hạn độ sâu [Tiếp tục], Done/Skipped không mở lại, kế thừa Project, lỗi mạng Notion, Mac/ntfy default minutes, overdue Queued).
- Subtask 4: PartialSubtaskModal 4 ô trên Discord (hợp lệ -> định dạng 2.D; nhập sai -> ephemeral báo ô sai + nút Nhập lại giữ dữ liệu cũ).
"""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import complete_task as ct  # noqa: E402
import store  # noqa: E402

SCHOOL_TASKS_DS = ct.DS["School_Tasks"]
SCHOOL_PROJECTS_DS = ct.DS["School_Projects"]
WORKSPACE_TASKS_DS = ct.DS["Workspace_Tasks"]
FAKE_OWNER_ID = 111111111111111111


def _v2_task_schema(ds_id: str, proj_ds_id: str) -> dict:
    return {
        "properties": {
            "Task name": {"type": "title"},
            "Status": {"type": "status"},
            "Due": {"type": "date"},
            "Priority": {"type": "select"},
            "Completed on": {"type": "date"},
            "Project": {"type": "relation", "relation": {"data_source_id": proj_ds_id}},
            "Parent": {"type": "relation", "relation": {"data_source_id": ds_id}},
            "Remaining (min)": {"type": "number"},
            "Makeup status": {"type": "select"},
            "Makeup attempts": {"type": "number"},
            "Makeup slot": {"type": "date"},
            "GCal event ID": {"type": "rich_text"},
        }
    }


def _make_v2_row(
    name: str,
    row_id: str,
    status: str = "Not Started",
    due: str | None = None,
    project_ids: list[str] | None = None,
    parent_ids: list[str] | None = None,
    makeup_status: str | None = None,
    remaining_min: int | None = None,
) -> dict:
    return {
        "id": row_id,
        "properties": {
            "Task name": {"type": "title", "title": [{"plain_text": name}]},
            "Status": {"type": "status", "status": {"name": status}},
            "Due": {"type": "date", "date": {"start": due} if due else None},
            "Project": {"type": "relation", "relation": [{"id": p} for p in (project_ids or [])]},
            "Parent": {"type": "relation", "relation": [{"id": p} for p in (parent_ids or [])]},
            "Makeup status": {
                "type": "select",
                "select": {"name": makeup_status} if makeup_status else None,
            },
            "Remaining (min)": {"type": "number", "number": remaining_min},
        },
    }


class FakeV2DataSources:
    def __init__(self, rows_by_ds=None, schemas_by_ds=None, fail_query=False):
        self.rows_by_ds = {k: list(v) for k, v in (rows_by_ds or {}).items()}
        self.schemas_by_ds = json.loads(json.dumps(schemas_by_ds or {}))
        self.fail_query = fail_query
        self.updates = []

    def retrieve(self, data_source_id: str):
        return self.schemas_by_ds[data_source_id]

    def update(self, data_source_id: str, properties: dict, **kw):
        self.updates.append({"data_source_id": data_source_id, "properties": properties})
        cur_props = self.schemas_by_ds.setdefault(data_source_id, {}).setdefault("properties", {})
        for col, spec in properties.items():
            cur_props[col] = spec
        return self.schemas_by_ds[data_source_id]

    def query(self, data_source_id: str, start_cursor=None, page_size=100, **kw):
        if self.fail_query:
            raise RuntimeError("Simulated Notion network timeout")
        rows = list(self.rows_by_ds.get(data_source_id, []))
        flt = kw.get("filter") or {}
        if flt.get("property") == "Status":
            st_flt = flt.get("status", {})
            if "equals" in st_flt:
                rows = [r for r in rows if r["properties"]["Status"]["status"]["name"] == st_flt["equals"]]
            elif "does_not_equal" in st_flt:
                rows = [r for r in rows if r["properties"]["Status"]["status"]["name"] != st_flt["does_not_equal"]]
        return {"results": rows, "has_more": False}


class FakeV2Notion:
    def __init__(self, rows_by_ds=None, schemas_by_ds=None, fail_query=False):
        self.data_sources = FakeV2DataSources(rows_by_ds, schemas_by_ds, fail_query=fail_query)
        self.created = []
        self.updated = []
        self.appended = []
        self.pages = MagicMock()
        self.pages.create.side_effect = self._create_page
        self.pages.update.side_effect = self._update_page
        self.blocks = MagicMock()
        self.blocks.children.append.side_effect = self._append_block

    def _create_page(self, **kw):
        nid = f"new-page-{len(self.created) + 1}"
        self.created.append({"id": nid, **kw})
        return {"id": nid}

    def _update_page(self, **kw):
        self.updated.append(kw)
        return {"id": kw["page_id"]}

    def _append_block(self, **kw):
        self.appended.append(kw)
        return {"results": [{"id": "blk-1"}]}


class TestSubtask1MigrateNotionSchema(unittest.TestCase):
    """Subtask 2.1: scripts/migrate_notion_schema.py (--dry-run, idempotent, additive-only)."""

    def test_happy_path_dry_run_and_idempotent_two_runs(self):
        import migrate_notion_schema as mns

        base_schemas = {
            SCHOOL_TASKS_DS: {
                "properties": {
                    "Task name": {"type": "title"},
                    "Status": {"type": "status"},
                    "Due": {"type": "date"},
                    "Priority": {"type": "select"},
                    "Completed on": {"type": "date"},
                    "Project": {"type": "relation", "relation": {"data_source_id": SCHOOL_PROJECTS_DS}},
                }
            },
            WORKSPACE_TASKS_DS: {
                "properties": {
                    "Task name": {"type": "title"},
                    "Status": {"type": "status"},
                    "Due": {"type": "date"},
                    "Priority": {"type": "select"},
                }
            },
        }
        notion = FakeV2Notion(schemas_by_ds=base_schemas)

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            clog = Path(td) / "changes.jsonl"

            # 1) Dry-run: trả đủ 6 cột sẽ thêm nhưng KHÔNG gọi data_sources.update
            plan = mns.migrate_data_sources(notion, dry_run=True, backup_dir=bdir, changes_log_path=clog)
            expected_cols = {
                "Parent",
                "Remaining (min)",
                "Makeup status",
                "Makeup attempts",
                "Makeup slot",
                "GCal event ID",
            }
            self.assertEqual(set(plan["School_Tasks"]), expected_cols)
            self.assertEqual(set(plan["Workspace_Tasks"]), expected_cols)
            self.assertEqual(len(notion.data_sources.updates), 0)

            # 2) Chạy thật lần 1: thêm đúng 6 cột, lưu file backup JSON & changes.jsonl
            added1 = mns.migrate_data_sources(notion, dry_run=False, backup_dir=bdir, changes_log_path=clog)
            self.assertEqual(set(added1["School_Tasks"]), expected_cols)
            self.assertEqual(len(notion.data_sources.updates), 2)
            self.assertTrue(any(p.name.startswith("notion_schema_") for p in bdir.glob("*.json")))
            self.assertTrue(clog.exists())

            # 3) Chạy thật lần 2: idempotent -> không thêm gì, không gọi update thêm lần nào
            added2 = mns.migrate_data_sources(notion, dry_run=False, backup_dir=bdir, changes_log_path=clog)
            self.assertEqual(added2["School_Tasks"], [])
            self.assertEqual(added2["Workspace_Tasks"], [])
            self.assertEqual(len(notion.data_sources.updates), 2)

    def test_edge_cases_partial_existing_columns_never_deletes_old_columns(self):
        import migrate_notion_schema as mns

        partial_schema = {
            SCHOOL_TASKS_DS: {
                "properties": {
                    "Task name": {"type": "title"},
                    "Custom column": {"type": "rich_text"},
                    "Parent": {"type": "relation", "relation": {"data_source_id": SCHOOL_TASKS_DS}},
                    "Remaining (min)": {"type": "number"},
                }
            }
        }
        notion = FakeV2Notion(schemas_by_ds=partial_schema)
        added = mns.migrate_data_sources(
            notion,
            ds_map={"School_Tasks": SCHOOL_TASKS_DS},
            dry_run=False,
        )
        self.assertEqual(
            set(added["School_Tasks"]),
            {"Makeup status", "Makeup attempts", "Makeup slot", "GCal event ID"},
        )
        upd_props = notion.data_sources.updates[0]["properties"]
        self.assertNotIn("Parent", upd_props)
        self.assertNotIn("Custom column", upd_props)
        self.assertTrue(all(v is not None for v in upd_props.values()))

    def test_error_and_fallback_retrieve_error_propagates_without_partial_backup(self):
        import migrate_notion_schema as mns

        notion = MagicMock()
        notion.data_sources.retrieve.side_effect = RuntimeError("Notion 502 Bad Gateway")
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            with self.assertRaises(RuntimeError):
                mns.migrate_data_sources(notion, dry_run=False, backup_dir=bdir)
            self.assertEqual(list(bdir.glob("*.json")), [])


class TestSubtask2ParseMinutesAndDeadline(unittest.TestCase):
    """Subtask 2.2: parse_minutes() và resolve_deadline()."""

    def test_happy_path_parse_minutes_formats_and_resolve_deadline(self):
        from makeup.subtask import parse_minutes, resolve_deadline

        self.assertEqual(parse_minutes("60"), 60)
        self.assertEqual(parse_minutes("1h"), 60)
        self.assertEqual(parse_minutes("1h30"), 90)
        self.assertEqual(parse_minutes("90p"), 90)
        self.assertEqual(parse_minutes("90'"), 90)
        self.assertEqual(parse_minutes("2h15p"), 135)
        self.assertEqual(parse_minutes("1.5h"), 90)

        ref_day = date(2026, 12, 8)
        self.assertEqual(resolve_deadline("12/12", "[P1] Ôn ATBMHTTT", today=ref_day), "2026-12-12")
        # Để trống -> lấy theo EXAM_DATES của môn thi (ATBMHTTT: 2026-12-21)
        self.assertEqual(resolve_deadline("", "[P1] Ôn ATBMHTTT Ch.3", today=ref_day), "2026-12-21")
        # Không gắn môn thi -> hôm nay + 2 ngày
        self.assertEqual(resolve_deadline("", "[P3] Soạn giáo trình lớp tối", today=ref_day), "2026-12-10")

    def test_edge_cases_boundaries_10_and_480_and_iso_deadline(self):
        from makeup.subtask import parse_minutes, resolve_deadline

        self.assertEqual(parse_minutes("10"), 10)
        self.assertEqual(parse_minutes("480"), 480)
        self.assertEqual(parse_minutes("8h"), 480)
        self.assertEqual(resolve_deadline("2026-12-19", "Việc chung", today=date(2026, 12, 8)), "2026-12-19")

    def test_error_and_fallback_invalid_minutes_and_invalid_deadlines(self):
        from makeup.subtask import parse_minutes, resolve_deadline

        for bad in ["0", "", "   ", None, "abc", "1h75", "9", "481", "-20", "9h"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_minutes(bad)

        for bad_dl in ["32/12", "15/13", "ngay-mai", "2026-02-30"]:
            with self.subTest(bad_dl=bad_dl):
                with self.assertRaises(ValueError):
                    resolve_deadline(bad_dl, "Việc A", today=date(2026, 12, 8))


class TestSubtask3CreateOrUpdateChildAndCompleteTask(unittest.TestCase):
    """Subtask 2.3: create_or_update_child, giới hạn độ sâu, dedupe, overdue Queued & fallback Mac/ntfy."""

    def _make_notion(self, school_rows=None):
        schemas = {
            SCHOOL_TASKS_DS: _v2_task_schema(SCHOOL_TASKS_DS, SCHOOL_PROJECTS_DS),
            WORKSPACE_TASKS_DS: _v2_task_schema(WORKSPACE_TASKS_DS, ct.DS["Workspace_Projects"]),
        }
        proj_rows = [
            {
                "id": "proj-int",
                "properties": {"Project name": {"type": "title", "title": [{"plain_text": "Blockchain INT14135"}]}},
            }
        ]
        return FakeV2Notion(
            rows_by_ds={SCHOOL_TASKS_DS: school_rows or [], SCHOOL_PROJECTS_DS: proj_rows},
            schemas_by_ds=schemas,
        )

    def test_happy_path_create_new_child_inherits_project_and_dedupe_updates_existing(self):
        from makeup.subtask import create_or_update_child

        parent = _make_v2_row(
            "[P1 - INT14135] Ôn chương 4",
            row_id="parent-1",
            status="Not Started",
            project_ids=["proj-custom-1"],
        )
        notion = self._make_notion([parent])

        res = create_or_update_child(
            notion,
            parent_title="[P1 - INT14135] Ôn chương 4",
            category="School",
            remaining_text="Bài tập 4.4–4.6",
            minutes=60,
            deadline="2026-12-10",
            note="Đã đọc lý thuyết 4.1–4.3",
            ts_short="08/12 15:30",
            dry=False,
        )
        self.assertEqual(res["child_page_id"], "new-page-1")
        self.assertEqual(res["parent_page_id"], "parent-1")
        self.assertFalse(res["deduped"])

        # Gốc chuyển In Progress + ghi note body
        self.assertEqual(notion.updated[0]["page_id"], "parent-1")
        self.assertEqual(notion.updated[0]["properties"]["Status"], {"status": {"name": "In Progress"}})
        self.assertEqual(notion.appended[0]["block_id"], "parent-1")

        # Task con có đủ thuộc tính v2 + kế thừa Project từ gốc
        c_props = notion.created[0]["properties"]
        self.assertEqual(c_props["Task name"]["title"][0]["text"]["content"], "[Tiếp tục] Bài tập 4.4–4.6")
        self.assertEqual(c_props["Status"], {"status": {"name": "Not Started"}})
        self.assertEqual(c_props["Priority"], {"select": {"name": "High"}})
        self.assertEqual(c_props["Due"], {"date": {"start": "2026-12-10"}})
        self.assertEqual(c_props["Parent"], {"relation": [{"id": "parent-1"}]})
        self.assertEqual(c_props["Project"], {"relation": [{"id": "proj-custom-1"}]})
        self.assertEqual(c_props["Remaining (min)"], {"number": 60})
        self.assertEqual(c_props["Makeup status"], {"select": {"name": "Queued"}})
        self.assertEqual(c_props["Makeup attempts"], {"number": 0})

        # Dedupe: gọi lại với task con đang mở (Queued) -> cập nhật Remaining, Due, Makeup status=Queued
        existing_child = _make_v2_row(
            "[Tiếp tục] Bài tập 4.4–4.6",
            row_id="child-existing",
            status="Not Started",
            parent_ids=["parent-1"],
            makeup_status="Proposed",
            remaining_min=60,
        )
        notion2 = self._make_notion([parent, existing_child])
        res2 = create_or_update_child(
            notion2,
            parent_title="[P1 - INT14135] Ôn chương 4",
            category="School",
            remaining_text="Bài tập 4.4–4.6",
            minutes=45,
            deadline="2026-12-11",
            note="",
            ts_short="08/12 16:00",
            dry=False,
        )
        self.assertTrue(res2["deduped"])
        self.assertEqual(res2["child_page_id"], "child-existing")
        self.assertEqual(len(notion2.created), 0)
        child_upd = [u for u in notion2.updated if u["page_id"] == "child-existing"][0]
        self.assertEqual(child_upd["properties"]["Remaining (min)"], {"number": 45})
        self.assertEqual(child_upd["properties"]["Due"], {"date": {"start": "2026-12-11"}})
        self.assertEqual(child_upd["properties"]["Makeup status"], {"select": {"name": "Queued"}})

    def test_edge_cases_depth_limit_skipped_not_reopened_overdue_queued_and_mac_default_minutes(self):
        from makeup.subtask import create_or_update_child

        # 1) Gốc cũng là [Tiếp tục] có Parent='root-0' -> task con mới trỏ thẳng về 'root-0', chỉ 1 tiền tố [Tiếp tục]
        continue_parent = _make_v2_row(
            "[Tiếp tục] Phần 2 chương 4",
            row_id="child-lvl1",
            status="In Progress",
            parent_ids=["root-0"],
            project_ids=["proj-int"],
        )
        # Cũng có 1 task con cũ trùng tên nhưng Makeup status = Skipped -> KHÔNG được mở lại, phải tạo mới
        skipped_child = _make_v2_row(
            "[Tiếp tục] Phần 3 chương 4",
            row_id="child-skipped",
            status="Not Started",
            parent_ids=["root-0"],
            makeup_status="Skipped",
        )
        notion = self._make_notion([continue_parent, skipped_child])
        res = create_or_update_child(
            notion,
            parent_title="[Tiếp tục] Phần 2 chương 4",
            category="School",
            remaining_text="[Tiếp tục] Phần 3 chương 4",
            minutes=50,
            deadline="2026-12-10",
        )
        self.assertFalse(res["deduped"])
        self.assertEqual(res["parent_page_id"], "root-0")
        created_props = notion.created[0]["properties"]
        self.assertEqual(created_props["Task name"]["title"][0]["text"]["content"], "[Tiếp tục] Phần 3 chương 4")
        self.assertEqual(created_props["Parent"], {"relation": [{"id": "root-0"}]})

        # 2) Mac dialog / ntfy gọi mark_partial không truyền remaining_minutes -> lấy default_makeup_minutes
        notion_mac = self._make_notion([continue_parent])
        ct.mark_partial(
            notion_mac,
            "[Tiếp tục] Phần 2 chương 4",
            "School",
            "08/12 17:00",
            False,
            note="Làm trên Mac",
            next_task="Phần 4 chương 4",
            base_date=date(2026, 12, 8),
        )
        mac_sub_props = notion_mac.created[0]["properties"]
        self.assertEqual(
            mac_sub_props["Remaining (min)"],
            {"number": common.CONFIG["eod"]["default_makeup_minutes"]},
        )
        self.assertEqual(mac_sub_props["Makeup status"], {"select": {"name": "Queued"}})

        # 3) Nhánh overdue cũng đưa vào Makeup status = Queued và Remaining (min) = minutes
        notion_ovd = self._make_notion([])
        ct.mark_overdue(notion_ovd, "[P1 - INT14135] Đề thi thử #1", "School", 75, "18:00 08/12/2026", False, today_iso="2026-12-08")
        ovd_props = notion_ovd.created[0]["properties"]
        self.assertEqual(ovd_props["Makeup status"], {"select": {"name": "Queued"}})
        self.assertEqual(ovd_props["Remaining (min)"], {"number": 75})

    def test_error_and_fallback_notion_network_error_does_not_corrupt_state(self):
        import actions
        from makeup.subtask import create_or_update_child

        bad_notion = FakeV2Notion(
            rows_by_ds={SCHOOL_TASKS_DS: []},
            schemas_by_ds={SCHOOL_TASKS_DS: _v2_task_schema(SCHOOL_TASKS_DS, SCHOOL_PROJECTS_DS)},
            fail_query=True,
        )
        with self.assertRaises(RuntimeError):
            create_or_update_child(
                bad_notion,
                parent_title="Ôn INT14135",
                category="School",
                remaining_text="Bài tập cuối",
                minutes=60,
                deadline="2026-12-10",
            )

        ev_key = "School|err-p2|2026-12-08T14:00:00+07:00"
        st = common._default_state()
        st["asks"][ev_key] = {"title": "Ôn INT14135", "category": "School", "minutes": 60, "resolved": False}
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=False),
        ):
            r = actions.handle_status(
                ev_key,
                "partial",
                note="Lý thuyết",
                next_task="Bài tập",
                remaining_minutes=60,
                deadline="2026-12-10",
            )
        self.assertFalse(r["ok"])
        self.assertIn("Lỗi Notion", r["message"])
        self.assertFalse(st.get("events", {}).get(ev_key, {}).get("resolved", False))


class TestSubtask4DiscordPartialModalV2(unittest.IsolatedAsyncioTestCase):
    """Subtask 2.4: Modal 'Xong 1 phần' 4 ô, kiểm tra lỗi + nút Nhập lại & phản hồi định dạng 2.D."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _fake_inter(self, user_id=FAKE_OWNER_ID, message=None):
        inter = MagicMock()
        inter.user = MagicMock()
        inter.user.id = user_id
        inter.message = message or MagicMock()
        inter.message.embeds = []
        inter.message.edit = AsyncMock()
        inter.response = MagicMock()
        inter.response.is_done.return_value = False
        inter.response.send_message = AsyncMock()
        inter.response.defer = AsyncMock()
        inter.response.send_modal = AsyncMock()
        inter.followup = MagicMock()
        inter.followup.send = AsyncMock()
        return inter

    async def test_happy_path_four_field_modal_formats_spec_2d_response(self):
        import discord_views as dv

        ev_key = "School|p2-m1|2026-12-08T14:00:00+07:00"
        payload = {
            "kind": "ask",
            "channel_key": "followup",
            "title": "Ôn chương 4",
            "meta": {"event_key": ev_key, "title": "[P1 - INT14135] Ôn chương 4", "category": "School", "minutes": 90},
        }
        embed, _, sid = dv.build_followup_embed_and_view(payload, db_path=self.db_path)
        st = common._default_state()
        st["asks"][ev_key] = {
            "title": "[P1 - INT14135] Ôn chương 4",
            "category": "School",
            "minutes": 90,
            "resolved": False,
        }
        msg_mock = MagicMock()
        msg_mock.embeds = [embed]
        msg_mock.edit = AsyncMock()

        inter_click = self._fake_inter(message=msg_mock)
        with patch("common.load_state", return_value=st):
            await dv.process_ask_click(inter_click, "partial", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)

        modal = inter_click.response.send_modal.await_args.args[0]
        self.assertTrue(hasattr(modal, "done_input"))
        self.assertTrue(hasattr(modal, "remaining_input"))
        self.assertTrue(hasattr(modal, "minutes_input"))
        self.assertTrue(hasattr(modal, "deadline_input"))

        modal.done_input._value = "lý thuyết 4.1–4.3"
        modal.remaining_input._value = "Bài tập 4.4–4.6"
        modal.minutes_input._value = "1h"
        modal.deadline_input._value = "10/12"

        inter_sub = self._fake_inter(message=msg_mock)
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct,
        ):
            await modal.on_submit(inter_sub)

        mock_ct.assert_called_once()
        self.assertEqual(mock_ct.call_args.kwargs["remaining_minutes"], 60)
        self.assertEqual(mock_ct.call_args.kwargs["deadline"], "2026-12-10")
        sent_txt = inter_sub.followup.send.await_args.args[0]
        self.assertIn("Xong 1 phần", sent_txt)
        self.assertIn("[Tiếp tục] Bài tập 4.4–4.6", sent_txt)
        self.assertIn("60 phút", sent_txt)
        self.assertIn("10/12", sent_txt)
        self.assertIn("hàng đợi bù", sent_txt)

    async def test_edge_cases_invalid_modal_inputs_return_ephemeral_and_retry_view_with_old_values(self):
        import discord_views as dv

        ev_key = "School|p2-m2|2026-12-08T16:00:00+07:00"
        sid = store.put_component(
            "ask",
            {"event_key": ev_key, "title": "[P1] Ôn ATBMHTTT", "category": "School", "minutes": 60},
            db_path=self.db_path,
        )
        st = common._default_state()
        st["asks"][ev_key] = {"title": "[P1] Ôn ATBMHTTT", "category": "School", "minutes": 60, "resolved": False}

        inter_click = self._fake_inter()
        with patch("common.load_state", return_value=st):
            await dv.process_ask_click(inter_click, "partial", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        modal = inter_click.response.send_modal.await_args.args[0]
        modal.done_input._value = "Đã làm phần mở đầu"
        modal.remaining_input._value = "ab"  # quá ngắn (< 3 ký tự)
        modal.minutes_input._value = "1h75"  # sai phút

        inter_sub = self._fake_inter()
        with (
            patch("common.load_state", return_value=st),
            patch("common.run_complete_task") as mock_ct,
        ):
            await modal.on_submit(inter_sub)

        mock_ct.assert_not_called()
        # short_id chưa bị consume để người dùng còn bấm Nhập lại được
        self.assertIsNone(store.get_component(sid, db_path=self.db_path)["consumed_at"])
        inter_sub.response.send_message.assert_awaited_once()
        err_kwargs = inter_sub.response.send_message.await_args.kwargs
        self.assertTrue(err_kwargs.get("ephemeral"))
        retry_view = err_kwargs.get("view")
        self.assertIsNotNone(retry_view)

        # Bấm nút 'Nhập lại' trên retry_view -> mở lại modal giữ sẵn dữ liệu cũ
        retry_btn = retry_view.children[0]
        inter_retry = self._fake_inter()
        await retry_btn.callback(inter_retry)
        inter_retry.response.send_modal.assert_awaited_once()
        reopened = inter_retry.response.send_modal.await_args.args[0]
        self.assertEqual(reopened.done_input.value, "Đã làm phần mở đầu")
        self.assertEqual(reopened.remaining_input.value, "ab")
        self.assertEqual(reopened.minutes_input.value, "1h75")

    async def test_error_and_fallback_live_test_phase2_doc_exists(self):
        live_doc = ROOT / "docs" / "LIVE_TEST_phase2.md"
        self.assertTrue(live_doc.exists(), "Thiếu docs/LIVE_TEST_phase2.md")
        txt = live_doc.read_text(encoding="utf-8")
        self.assertIn("migrate_notion_schema.py --dry-run", txt)
        self.assertIn("v2-phase-1-done", txt)


if __name__ == "__main__":
    unittest.main()
