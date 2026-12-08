"""Unit tests độc lập cho Phase 3: Chấm điểm ưu tiên, Tìm khung giờ bù, GCal Writer (có rollback) & Khép vòng [Bù].

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: scripts/makeup/scoring.py (exam_urgency, priority, overdue_days, length_penalty, past exam, hòa điểm).
- Subtask 2: scripts/makeup/slots.py (tránh fixed_blocks, buffer 10p, day_start/day_end, chia khối >90p, tránh Proposed, hết chỗ).
- Subtask 3: scripts/gcal_auth.py, gcal_writer.py, cleanup_makeup_events.py (scope calendar.events, created_by=msa-v2, hết trống không tạo, Notion lỗi -> xóa sự kiện vừa tạo).
- Subtask 4: scripts/makeup/engine.py & Discord interactions (bấm 2 lần chỉ tạo 1 sự kiện, hậu kiểm [Bù] theo page_id, gợi ý Done gốc, attempts>=3 escalation, propose/eod không bao giờ tự gọi create_event).
"""
from datetime import datetime, timedelta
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
MOCK_BU_CAL = "cal-bu-mock@group.calendar.google.com"
MOCK_SCHOOL_CAL = "cal-school-mock@group.calendar.google.com"


def _make_fake_gcal_service(busy_map: dict | None = None, existing_events: list[dict] | None = None):
    service = MagicMock()
    created_events: list[dict] = []
    deleted_ids: list[str] = []

    fb_resp = {"calendars": {cid: {"busy": spans} for cid, spans in (busy_map or {}).items()}}
    service.freebusy.return_value.query.return_value.execute.return_value = fb_resp

    def _insert(calendarId, body):
        m = MagicMock()
        eid = f"gcal-ev-{len(created_events) + 1}"
        rec = {"id": eid, "calendarId": calendarId, **body}
        created_events.append(rec)
        m.execute.return_value = rec
        return m

    def _delete(calendarId, eventId):
        m = MagicMock()
        deleted_ids.append(eventId)
        m.execute.return_value = {}
        return m

    def _list(calendarId, **kw):
        m = MagicMock()
        m.execute.return_value = {"items": list(existing_events or [])}
        return m

    def _get(calendarId, eventId):
        m = MagicMock()
        found = next((e for e in (existing_events or []) + created_events if e["id"] == eventId), None)
        m.execute.return_value = found
        return m

    events_ep = MagicMock()
    events_ep.insert.side_effect = _insert
    events_ep.delete.side_effect = _delete
    events_ep.list.side_effect = _list
    events_ep.get.side_effect = _get
    service.events.return_value = events_ep

    service._created_events = created_events
    service._deleted_ids = deleted_ids
    return service


class TestSubtask1MakeupScoring(unittest.TestCase):
    """Subtask 3.1: scripts/makeup/scoring.py (hàm thuần tính điểm ưu tiên & sắp xếp ổn định)."""

    def test_happy_path_exam_urgency_priority_overdue_and_length_penalty(self):
        from makeup.scoring import rank_makeup_tasks, score_task

        exams = {"INT14135": "2026-12-10", "ATBMHTTT": "2026-12-21"}
        # Hôm nay 2026-12-08: INT14135 còn 2 ngày -> exam_urgency = (5-2)/5 = 0.6
        # P1 -> 1.0, Due 2026-12-06 -> trễ 2 ngày -> 2/7, Remaining 60p -> 60/240 = 0.25
        t_urgent = {
            "id": "t1",
            "title": "[P1 - INT14135] Ôn chương 4",
            "category": "School",
            "priority": "High",
            "due": "2026-12-06",
            "remaining_minutes": 60,
        }
        scored = score_task(t_urgent, "2026-12-08", exam_dates=exams)
        expected = 3.0 * 0.6 + 2.0 * 1.0 + 1.0 * (2.0 / 7.0) - 0.5 * 0.25
        self.assertAlmostEqual(scored["score"], expected, places=5)
        self.assertEqual(scored["tier"], "active_window")

        t_far = {
            "id": "t2",
            "title": "[P1] Ôn ATBMHTTT Ch.2",
            "category": "School",
            "due": "2026-12-08",
            "remaining_minutes": 120,
        }
        ranked = rank_makeup_tasks([t_far, t_urgent], "2026-12-08", exam_dates=exams)
        self.assertEqual([x["id"] for x in ranked], ["t1", "t2"])
        self.assertEqual(ranked[1]["tier"], "backlog_deferred")

    def test_edge_cases_past_exam_no_subject_future_due_and_tie_breaking(self):
        from makeup.scoring import rank_makeup_tasks, score_task

        exams = {"SKD1108": "2026-12-08"}
        # Ngày 12/12: SKD1108 đã thi xong (-4 ngày) -> exam_urgency = 0
        past_task = {
            "id": "past",
            "title": "Đọc lại tài liệu SKD1108",
            "category": "School",
            "priority": "Medium",
            "due": "2026-12-20",  # Due tương lai -> overdue_days = 0
            "remaining_minutes": 60,
        }
        sc_past = score_task(past_task, "2026-12-12", exam_dates=exams)
        self.assertEqual(sc_past["exam_urgency"], 0.0)
        self.assertEqual(sc_past["overdue_days_val"], 0.0)

        # Hòa điểm: xét Due sớm hơn trước, rồi đến tên theo bảng chữ cái
        tie_b = {"id": "b", "title": "Bài tập Z", "category": "Workspace", "priority": "High", "due": "2026-12-15", "remaining_minutes": 60}
        tie_a2 = {"id": "a2", "title": "Bài tập B", "category": "Workspace", "priority": "High", "due": "2026-12-14", "remaining_minutes": 60}
        tie_a1 = {"id": "a1", "title": "Bài tập A", "category": "Workspace", "priority": "High", "due": "2026-12-14", "remaining_minutes": 60}
        ranked = rank_makeup_tasks([tie_b, tie_a2, tie_a1], "2026-12-12", exam_dates={})
        self.assertEqual([x["id"] for x in ranked], ["a1", "a2", "b"])

    def test_error_and_fallback_tier1_only_filters_backlog_and_ignored(self):
        from makeup.scoring import rank_makeup_tasks

        items = [
            {"id": "leave", "title": "Nghỉ phép thi cuối kỳ", "category": "Workspace", "due": "2026-12-08", "remaining_minutes": 60},
            {"id": "p3", "title": "[P3] Soạn giáo án", "category": "Workspace", "due": "2026-12-08", "remaining_minutes": 60},
            {"id": "p1", "title": "[P1] Việc khẩn hôm nay", "category": "Workspace", "due": "2026-12-08", "remaining_minutes": 45},
        ]
        t1 = rank_makeup_tasks(items, "2026-12-08", tier1_only=True)
        self.assertEqual([x["id"] for x in t1], ["p1"])


class TestSubtask2SlotProposer(unittest.TestCase):
    """Subtask 3.2: scripts/makeup/slots.py (fixed_blocks, buffer 10p, chia khối >90p, tránh Proposed)."""

    def test_happy_path_propose_diverse_slots_respects_fixed_blocks_and_buffer(self):
        from makeup.slots import propose

        # Thứ Tư 2026-12-09 (weekday=2) có fixed_block 'Dạy TOEIC 500' 20:00–21:30
        t_now = datetime(2026, 12, 9, 19, 0, tzinfo=common.TZ)
        task = {"id": "m1", "title": "[Tiếp tục] Bài tập 4.4", "remaining_minutes": 60}
        # Bận từ 19:00–19:20 -> có buffer 10p -> sớm nhất từ 19:30, nhưng 20:00-10p=19:50 chỉ còn 20p (<60p) -> phải né ca dạy 20:00–21:30!
        busy = [
            (
                datetime(2026, 12, 9, 19, 0, tzinfo=common.TZ),
                datetime(2026, 12, 9, 19, 20, tzinfo=common.TZ),
                "Ăn tối",
            )
        ]
        options = propose(task, t_now, busy, n=3)
        self.assertGreaterEqual(len(options), 2)
        toeic_s = datetime(2026, 12, 9, 20, 0, tzinfo=common.TZ)
        toeic_e = datetime(2026, 12, 9, 21, 30, tzinfo=common.TZ)
        buf = timedelta(minutes=10)

        for opt in options:
            self.assertEqual(len(opt), 1)
            s, e = opt[0]
            self.assertEqual(int((e - s).total_seconds() // 60), 60)
            self.assertGreaterEqual(s.hour, 8)
            self.assertLessEqual((e.hour, e.minute), (22, 0))
            # Không được đè lên ca dạy TOEIC 20:00–21:30 (kể cả đệm 10p)
            self.assertTrue(e <= toeic_s - buf or s >= toeic_e + buf)

    def test_edge_cases_splits_over_max_block_and_avoids_other_proposed_slots(self):
        from makeup.slots import propose

        t_now = datetime(2026, 12, 9, 8, 0, tzinfo=common.TZ)
        long_task = {"id": "m-long", "title": "Làm đề tổng hợp", "remaining_minutes": 150}
        opts = propose(long_task, t_now, busy=[], n=2)
        self.assertGreaterEqual(len(opts), 1)
        first_opt = opts[0]
        # 150 phút > max_block 90 -> chia thành nhiều khối (vd 90 + 60) tổng đúng 150 phút
        self.assertGreaterEqual(len(first_opt), 2)
        total_m = sum(int((e - s).total_seconds() // 60) for s, e in first_opt)
        self.assertEqual(total_m, 150)
        for s, e in first_opt:
            self.assertLessEqual(int((e - s).total_seconds() // 60), 90)

        # Khung 08:00–09:00 đã nằm trong Proposed của task khác -> không được đề xuất trùng
        taken_prop = [
            (
                datetime(2026, 12, 9, 8, 0, tzinfo=common.TZ),
                datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ),
            )
        ]
        short_task = {"id": "m-short", "title": "Ôn ngắn", "remaining_minutes": 60}
        opts_no_clash = propose(short_task, t_now, busy=[], proposed_slots=taken_prop, n=2)
        for opt in opts_no_clash:
            for s, e in opt:
                self.assertTrue(e <= taken_prop[0][0] or s >= taken_prop[0][1])

    def test_error_and_fallback_returns_empty_when_all_days_full(self):
        from makeup.slots import propose

        t_now = datetime(2026, 12, 9, 8, 0, tzinfo=common.TZ)
        full_busy = [
            (
                datetime(2026, 12, 9, 7, 0, tzinfo=common.TZ),
                datetime(2026, 12, 13, 23, 0, tzinfo=common.TZ),
                "Kín lịch toàn bộ 72h",
            )
        ]
        self.assertEqual(propose({"id": "x", "remaining_minutes": 60}, t_now, full_busy), [])


class TestSubtask3GCalWriterRollbackAndCleanup(unittest.TestCase):
    """Subtask 3.3: gcal_auth scope, gcal_writer (msa-v2 tag, freebusy check, rollback khi Notion lỗi) & cleanup."""

    def _cfg(self):
        cfg = dict(common.CONFIG)
        cfg["calendars"] = {"School": {"id": MOCK_SCHOOL_CAL, "category": "School", "ics_env": "ICS_URL_SCHOOL"}}
        cfg["makeup"] = dict(common.CONFIG["makeup"], calendar_id=MOCK_BU_CAL)
        return cfg

    def test_happy_path_scope_create_delete_and_cleanup_dry_run(self):
        import cleanup_makeup_events as cme
        import gcal_auth
        import gcal_writer as gw

        self.assertEqual(gcal_auth.SCOPES, ["https://www.googleapis.com/auth/calendar.events"])

        svc = _make_fake_gcal_service()
        cfg = self._cfg()
        s = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        e = datetime(2026, 12, 9, 10, 0, tzinfo=common.TZ)

        created = gw.create_event(
            (s, e),
            "[Bù][P1 - INT14135] Bài tập 4.4",
            description="Task bù",
            private_props={"makeup_page_id": "page-123", "category": "School", "attempt": "1"},
            service=svc,
            config=cfg,
        )
        self.assertEqual(created["id"], "gcal-ev-1")
        priv = created["extendedProperties"]["private"]
        self.assertEqual(priv["created_by"], "msa-v2")
        self.assertEqual(priv["makeup_page_id"], "page-123")

        # Cleanup script chỉ xóa sự kiện có created_by=msa-v2 kể từ --since
        existing = [
            {
                "id": "ev-v2",
                "summary": "[Bù] Bài tập",
                "created": "2026-12-08T14:00:00+07:00",
                "start": {"dateTime": "2026-12-09T09:00:00+07:00"},
                "extendedProperties": {"private": {"created_by": "msa-v2"}},
            },
            {
                "id": "ev-user",
                "summary": "Lịch cá nhân của tôi",
                "created": "2026-12-08T14:05:00+07:00",
                "start": {"dateTime": "2026-12-09T11:00:00+07:00"},
                "extendedProperties": {"private": {}},
            },
        ]
        svc_clean = _make_fake_gcal_service(existing_events=existing)
        dry_list = cme.cleanup_since("2026-12-08T13:30:00+07:00", dry_run=True, service=svc_clean, config=cfg)
        self.assertEqual([x["id"] for x in dry_list], ["ev-v2"])
        self.assertEqual(svc_clean._deleted_ids, [])

        exec_list = cme.cleanup_since("2026-12-08T13:30:00+07:00", dry_run=False, service=svc_clean, config=cfg)
        self.assertEqual([x["id"] for x in exec_list], ["ev-v2"])
        self.assertEqual(svc_clean._deleted_ids, ["ev-v2"])

    def test_edge_cases_slot_not_free_refuses_to_create_event(self):
        import gcal_writer as gw

        s = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        e = datetime(2026, 12, 9, 10, 0, tzinfo=common.TZ)
        busy_map = {
            MOCK_SCHOOL_CAL: [{"start": "2026-12-09T09:30:00+07:00", "end": "2026-12-09T10:30:00+07:00"}]
        }
        svc = _make_fake_gcal_service(busy_map=busy_map)
        with self.assertRaises(gw.SlotTakenError):
            gw.create_event((s, e), "[Bù] Trùng lịch", service=svc, config=self._cfg())
        self.assertEqual(svc._created_events, [])

    def test_error_and_fallback_notion_update_failure_deletes_created_gcal_event(self):
        from makeup.engine import book_makeup_option

        svc = _make_fake_gcal_service()
        bad_notion = MagicMock()
        bad_notion.pages.update.side_effect = RuntimeError("Notion 500 Internal Error")

        s = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        e = datetime(2026, 12, 9, 10, 0, tzinfo=common.TZ)
        task = {
            "id": "page-child-1",
            "title": "[Tiếp tục] Bài tập 4.4",
            "category": "School",
            "subject": "INT14135",
            "tier": "active_window",
            "makeup_attempts": 0,
        }
        res = book_makeup_option(bad_notion, svc, task, [(s, e)], config=self._cfg())
        self.assertFalse(res["ok"])
        # Đã tạo 1 sự kiện nhưng Notion lỗi -> phải xóa ngay sự kiện vừa tạo (rollback)
        self.assertEqual(len(svc._created_events), 1)
        self.assertEqual(svc._deleted_ids, ["gcal-ev-1"])


class TestSubtask4ClosedLoopFollowupEscalationAndNoAutoCreate(unittest.IsolatedAsyncioTestCase):
    """Subtask 3.4: Bấm 2 lần chỉ tạo 1 event, hậu kiểm [Bù] theo page_id, attempts>=3 & không tự tạo event."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    def _cfg(self):
        cfg = dict(common.CONFIG)
        cfg["calendars"] = {"School": {"id": MOCK_SCHOOL_CAL, "category": "School", "ics_env": "ICS_URL_SCHOOL"}}
        cfg["makeup"] = dict(common.CONFIG["makeup"], calendar_id=MOCK_BU_CAL)
        return cfg

    async def test_happy_path_double_click_creates_only_one_event_and_cancel_keeps_attempts(self):
        import discord_views as dv
        from makeup.engine import cancel_scheduled_makeup

        svc = _make_fake_gcal_service()
        fake_notion = MagicMock()
        fake_notion.pages.update.return_value = {"id": "page-c1"}

        s = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        e = datetime(2026, 12, 9, 10, 0, tzinfo=common.TZ)
        sid = store.put_component(
            "proposal",
            {
                "task": {
                    "id": "page-c1",
                    "title": "[Tiếp tục] Bài tập 4.4",
                    "category": "School",
                    "subject": "INT14135",
                    "tier": "active_window",
                    "makeup_attempts": 1,
                },
                "blocks": [[s.isoformat(), e.isoformat()]],
            },
            db_path=self.db_path,
        )

        def _mk_inter():
            i = MagicMock()
            i.user = MagicMock()
            i.user.id = FAKE_OWNER_ID
            i.message = MagicMock()
            i.message.embeds = []
            i.message.edit = AsyncMock()
            i.response = MagicMock()
            i.response.is_done.return_value = False
            i.response.defer = AsyncMock()
            i.response.send_message = AsyncMock()
            i.followup = MagicMock()
            i.followup.send = AsyncMock()
            return i

        inter1 = _mk_inter()
        inter2 = _mk_inter()

        r1 = await dv.process_makeup_pick(
            inter1, sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path, notion=fake_notion, gcal_service=svc, config=self._cfg()
        )
        r2 = await dv.process_makeup_pick(
            inter2, sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path, notion=fake_notion, gcal_service=svc, config=self._cfg()
        )
        self.assertEqual(r1, "scheduled")
        self.assertEqual(r2, "already_consumed")
        self.assertEqual(len(svc._created_events), 1)
        self.assertIn("[P1", svc._created_events[0]["summary"])

        # Hủy lịch -> xóa event, chuyển Queued, KHÔNG giảm attempts
        c_res = cancel_scheduled_makeup(fake_notion, svc, "page-c1", ["gcal-ev-1"], config=self._cfg())
        self.assertTrue(c_res["ok"])
        self.assertEqual(svc._deleted_ids, ["gcal-ev-1"])
        last_upd_props = fake_notion.pages.update.call_args.kwargs["properties"]
        self.assertEqual(last_upd_props["Makeup status"], {"select": {"name": "Queued"}})
        self.assertNotIn("Makeup attempts", last_upd_props)

    async def test_edge_cases_makeup_followup_updates_by_page_id_and_escalation_at_3_attempts(self):
        from makeup.engine import handle_makeup_followup, prepare_proposal_or_escalation

        fake_notion = MagicMock()
        # Task con có Parent = 'parent-root'; mọi task con khác của parent-root đều đã Done
        child_page = {
            "id": "child-99",
            "properties": {
                "Task name": {"type": "title", "title": [{"plain_text": "[Tiếp tục] Bài tập 4.4"}]},
                "Status": {"type": "status", "status": {"name": "In Progress"}},
                "Parent": {"type": "relation", "relation": [{"id": "parent-root"}]},
                "Makeup attempts": {"type": "number", "number": 2},
            },
        }
        fake_notion.pages.retrieve.return_value = child_page
        # Truy vấn các task con chưa Done cùng Parent -> rỗng (tức mọi task con đã Done)
        fake_notion.data_sources.query.return_value = {"results": [], "has_more": False}

        res_done = handle_makeup_followup(
            fake_notion,
            action="completed",
            page_id="child-99",
            category="School",
        )
        self.assertTrue(res_done["ok"])
        self.assertTrue(res_done["suggest_parent_done"])
        self.assertEqual(res_done["parent_page_id"], "parent-root")
        # Chỉ update child-99 sang Done, KHÔNG tự ý update parent-root sang Done
        updated_ids = [c.kwargs["page_id"] for c in fake_notion.pages.update.call_args_list]
        self.assertEqual(updated_ids, ["child-99"])

        # Xong 1 phần trên sự kiện [Bù] -> cập nhật Remaining trên chính child-99, không tạo cháu
        res_part = handle_makeup_followup(
            fake_notion,
            action="partial",
            page_id="child-99",
            category="School",
            remaining_minutes=35,
            note="Đã giải xong 2 bài",
        )
        self.assertTrue(res_part["ok"])
        fake_notion.pages.create.assert_not_called()

        # attempts >= 3 -> trả escalation thay vì tự đề xuất
        t_now = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        esc = prepare_proposal_or_escalation(
            {"id": "child-99", "title": "[Tiếp tục] Bài tập 4.4", "category": "School", "makeup_attempts": 3, "remaining_minutes": 60},
            t_now,
            busy=[],
            db_path=self.db_path,
        )
        self.assertEqual(esc["kind"], "escalation")

    async def test_error_and_fallback_propose_and_eod_never_call_create_event(self):
        import eod_reconcile as eod
        from makeup.engine import prepare_proposal_or_escalation
        from makeup.slots import propose

        t_now = datetime(2026, 12, 9, 9, 0, tzinfo=common.TZ)
        task = {"id": "p-safe", "title": "[P1] Ôn INT14135", "category": "School", "remaining_minutes": 60, "makeup_attempts": 0}

        with patch("gcal_writer.create_event") as mock_create:
            propose(task, t_now, busy=[])
            prepare_proposal_or_escalation(task, t_now, busy=[], db_path=self.db_path)
            with (
                patch.object(eod, "load_state", return_value={"pending": [], "eod_done": {}, "events": {}, "asks": {}}),
                patch.object(eod, "load_eod_overdue_items", return_value=([task], None)),
                patch.object(eod, "busy_intervals", return_value=([], [])),
            ):
                eod.main(["--dry-run", "--no-dialog", "--now", "2026-12-09T22:45:00+07:00"])

        mock_create.assert_not_called()

        self.assertTrue((ROOT / "docs" / "SETUP_GOOGLE.md").exists(), "Thiếu docs/SETUP_GOOGLE.md")
        self.assertTrue((ROOT / "docs" / "LIVE_TEST_phase3.md").exists(), "Thiếu docs/LIVE_TEST_phase3.md")


if __name__ == "__main__":
    unittest.main()
