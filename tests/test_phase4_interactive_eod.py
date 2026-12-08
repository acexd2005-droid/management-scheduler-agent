"""Unit tests độc lập cho Phase 4: Chốt sổ 22:45 tương tác theo Thread trên Discord (#chốt-sổ).

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: collect_eod_data -> EodData, render_markdown khớp hệt v1.4, to_discord_messages đủ 4 phần.
- Subtask 2: Thread theo ngày 'Chốt sổ dd/mm' — chạy 22:45 hai lần (--force) không tạo thread trùng (dedupe theo ngày).
- Subtask 3: 'Chốt tất cả gợi ý' xác nhận 2 bước (lần 1 không tạo sự kiện; lần 2 mới tạo; khung hết trống giữa chừng bỏ qua khung đó, tạo các khung còn lại và báo rõ khung bị bỏ).
- Subtask 4: Embed Tầng 2 kèm Select Menu xin đề xuất 1 việc, morning_digest tùy chọn & docs/LIVE_TEST_phase4.md.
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
import eod_reconcile as eod  # noqa: E402
import store  # noqa: E402

FAKE_OWNER_ID = 111111111111111111
MOCK_BU_CAL = "cal-bu-p4@group.calendar.google.com"
MOCK_SCHOOL_CAL = "cal-school-p4@group.calendar.google.com"


def _make_fake_inter(user_id=FAKE_OWNER_ID):
    inter = MagicMock()
    inter.user = MagicMock()
    inter.user.id = user_id
    inter.message = MagicMock()
    inter.message.embeds = []
    inter.message.edit = AsyncMock()
    inter.response = MagicMock()
    inter.response.is_done.return_value = False
    inter.response.defer = AsyncMock()
    inter.response.send_message = AsyncMock()
    inter.followup = MagicMock()
    inter.followup.send = AsyncMock()
    return inter


class TestSubtask1CollectEodDataAndParity(unittest.TestCase):
    """Subtask 4.1: collect_eod_data, render_markdown khớp v1.4 & to_discord_messages."""

    def test_happy_path_collect_eod_data_and_render_markdown_matches_v14(self):
        t = datetime(2026, 12, 8, 22, 45, tzinfo=common.TZ)
        raw_overdue = [
            {"id": "t-int", "title": "[P1 - INT14135] Ôn DeFi", "category": "School", "due": "2026-12-07", "minutes": 60},
            {"id": "t-atbm", "title": "[P1] Ôn ATBMHTTT Ch.2", "category": "School", "due": "2026-12-07", "minutes": 90},
            {"id": "t-leave", "title": "Nghỉ phép thi cuối kỳ", "category": "Workspace", "due": "2026-12-03", "minutes": 60},
        ]
        st = {
            "pending": [
                {"id": "chk1", "title": "[P1 - SKD1108] Nộp bài", "category": "School", "status": "pending_check", "created": "2026-12-08T17:00:00+07:00"}
            ],
            "events": {
                "School|done1|2026-12-08": {
                    "title": "Bài xong sáng nay",
                    "category": "School",
                    "status": "completed",
                    "resolved": True,
                    "updated": "2026-12-08T10:30:00+07:00",
                }
            },
            "asks": {},
            "eod_done": {},
        }
        with (
            patch.object(eod, "load_eod_overdue_items", return_value=(raw_overdue, None)),
            patch.object(eod, "busy_intervals", return_value=([], [])),
        ):
            data = eod.collect_eod_data(t, st=st)

        self.assertEqual([x["id"] for x in data.active_window], ["t-int"])
        self.assertEqual([x["id"] for x in data.backlog_deferred], ["t-atbm"])
        self.assertEqual(len(data.checks), 1)
        self.assertEqual(data.completed_today_count, 1)
        self.assertEqual(data.total_needed_minutes_48h, 60)
        self.assertGreater(data.total_free_minutes_48h, 60)

        md_new = eod.render_markdown(data)
        md_v14 = eod.render_eod_report(
            t,
            data.active_window,
            data.backlog_deferred,
            data.suggestions,
            data.checks,
            errors=data.errors,
            ignored_items=data.ignored_items,
        )
        self.assertEqual(md_new, md_v14)

    def test_edge_cases_to_discord_messages_structure_when_populated_and_empty(self):
        t = datetime(2026, 12, 8, 22, 45, tzinfo=common.TZ)
        with (
            patch.object(eod, "load_eod_overdue_items", return_value=([], None)),
            patch.object(eod, "busy_intervals", return_value=([], [])),
        ):
            empty_data = eod.collect_eod_data(t, st=common._default_state())
        bundle = eod.to_discord_messages(empty_data)
        self.assertEqual(bundle["thread_name"], "Chốt sổ 08/12")
        self.assertEqual(bundle["date"], "2026-12-08")
        self.assertEqual(bundle["batch_plan"], [])
        self.assertEqual(bundle["tier2_items"], [])

    def test_error_and_fallback_notion_error_propagated_into_eod_data(self):
        t = datetime(2026, 12, 8, 22, 45, tzinfo=common.TZ)
        with (
            patch.object(eod, "load_eod_overdue_items", return_value=([], "Notion Tasks DB: offline")),
            patch.object(eod, "busy_intervals", return_value=([], ["School: timeout"])),
        ):
            data = eod.collect_eod_data(t, st=common._default_state())
        self.assertIn("Notion Tasks DB: offline", data.errors)
        self.assertIn("School: timeout", data.errors)


class TestSubtask2DailyThreadDedupe(unittest.IsolatedAsyncioTestCase):
    """Subtask 4.2: Thread theo ngày 'Chốt sổ dd/mm' — chạy 2 lần (--force) không tạo thread trùng."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_happy_path_creates_thread_first_time_and_reuses_on_second_run(self):
        import eod_discord as ed

        fake_thread = MagicMock()
        fake_thread.id = 777001
        fake_thread.name = "Chốt sổ 08/12"
        fake_thread.send = AsyncMock()

        starter_msg = MagicMock()
        starter_msg.create_thread = AsyncMock(return_value=fake_thread)

        eod_ch = MagicMock()
        eod_ch.threads = []
        eod_ch.guild = MagicMock()
        eod_ch.guild.get_thread = MagicMock(side_effect=lambda tid: fake_thread if tid == 777001 else None)
        eod_ch.send = AsyncMock(return_value=starter_msg)

        th1, created1 = await ed.get_or_create_eod_thread(
            eod_ch, "2026-12-08", "Chốt sổ 08/12", db_path=self.db_path
        )
        th2, created2 = await ed.get_or_create_eod_thread(
            eod_ch, "2026-12-08", "Chốt sổ 08/12", db_path=self.db_path
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(th1.id, th2.id)
        starter_msg.create_thread.assert_awaited_once()

    async def test_edge_cases_reuses_matching_guild_thread_by_name_if_db_cleared(self):
        import eod_discord as ed

        existing_th = MagicMock()
        existing_th.id = 888002
        existing_th.name = "Chốt sổ 09/12"

        eod_ch = MagicMock()
        eod_ch.threads = [existing_th]
        eod_ch.send = AsyncMock()

        th, created = await ed.get_or_create_eod_thread(
            eod_ch, "2026-12-09", "Chốt sổ 09/12", db_path=self.db_path
        )
        self.assertFalse(created)
        self.assertEqual(th.id, 888002)
        eod_ch.send.assert_not_awaited()

    async def test_error_and_fallback_thread_creation_forbidden_falls_back_to_channel(self):
        import eod_discord as ed

        starter_msg = MagicMock()
        starter_msg.create_thread = AsyncMock(side_effect=RuntimeError("Missing Create Public Threads permission"))

        eod_ch = MagicMock()
        eod_ch.threads = []
        eod_ch.guild = MagicMock()
        eod_ch.guild.get_thread.return_value = None
        eod_ch.send = AsyncMock(return_value=starter_msg)

        target, created = await ed.get_or_create_eod_thread(
            eod_ch, "2026-12-10", "Chốt sổ 10/12", db_path=self.db_path
        )
        self.assertFalse(created)
        self.assertIs(target, eod_ch)


class TestSubtask3BatchConfirmTwoStepsAndPartialConflict(unittest.IsolatedAsyncioTestCase):
    """Subtask 4.3: 'Chốt tất cả gợi ý' xác nhận 2 bước & bỏ qua khung hết trống giữa chừng."""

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

    async def test_happy_path_first_click_creates_zero_events_second_click_creates_all(self):
        import eod_discord as ed

        plan = [
            {
                "task": {"id": "p-1", "title": "[P1 - INT14135] Đề 1", "category": "School", "tier": "active_window", "makeup_attempts": 0},
                "blocks": [["2026-12-09T08:00:00+07:00", "2026-12-09T09:00:00+07:00"]],
            },
            {
                "task": {"id": "p-2", "title": "[P1 - INT14135] Đề 2", "category": "School", "tier": "active_window", "makeup_attempts": 0},
                "blocks": [["2026-12-09T10:00:00+07:00", "2026-12-09T11:00:00+07:00"]],
            },
        ]
        all_sid = store.put_component("eod_all", {"plan": plan}, db_path=self.db_path)

        fake_gcal = MagicMock()
        fake_gcal.freebusy.return_value.query.return_value.execute.return_value = {"calendars": {}}
        created_events = []

        def _ins(calendarId, body):
            m = MagicMock()
            rec = {"id": f"ev-{len(created_events) + 1}", **body}
            created_events.append(rec)
            m.execute.return_value = rec
            return m

        fake_gcal.events.return_value.insert.side_effect = _ins
        fake_notion = MagicMock()

        # Lần bấm 1: eod:all -> chỉ gửi tin nhắn preview xác nhận, TUYỆT ĐỐI chưa tạo sự kiện nào
        inter1 = _make_fake_inter()
        confirm_sid = await ed.process_eod_all_preview(
            inter1, all_sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path
        )
        self.assertIsNotNone(confirm_sid)
        self.assertEqual(len(created_events), 0)
        inter1.response.send_message.assert_awaited_once()

        # Lần bấm 2: eod:confirm -> tạo đủ 2 sự kiện
        inter2 = _make_fake_inter()
        summary = await ed.process_eod_all_confirm(
            inter2,
            confirm_sid,
            owner_id=FAKE_OWNER_ID,
            db_path=self.db_path,
            notion=fake_notion,
            gcal_service=fake_gcal,
            config=self._cfg(),
        )
        self.assertEqual(len(summary["created"]), 2)
        self.assertEqual(len(summary["skipped_busy"]), 0)
        self.assertEqual(len(created_events), 2)

    async def test_edge_cases_one_slot_taken_midway_skips_it_and_creates_remaining(self):
        import eod_discord as ed

        plan = [
            {
                "task": {"id": "p-busy", "title": "[P1] Việc trùng giờ 08:00", "category": "School", "tier": "active_window", "makeup_attempts": 0},
                "blocks": [["2026-12-09T08:00:00+07:00", "2026-12-09T09:00:00+07:00"]],
            },
            {
                "task": {"id": "p-free", "title": "[P1] Việc trống giờ 10:00", "category": "School", "tier": "active_window", "makeup_attempts": 0},
                "blocks": [["2026-12-09T10:00:00+07:00", "2026-12-09T11:00:00+07:00"]],
            },
        ]
        confirm_sid = store.put_component("eod_confirm", {"plan": plan}, db_path=self.db_path)

        # Khung 08:00–09:00 bị chen lịch mới, khung 10:00–11:00 vẫn trống
        fake_gcal = MagicMock()

        def _fb_query(body):
            m = MagicMock()
            tmin = body["timeMin"]
            if "T08:00" in tmin:
                m.execute.return_value = {
                    "calendars": {
                        MOCK_SCHOOL_CAL: [{"start": "2026-12-09T08:15:00+07:00", "end": "2026-12-09T08:45:00+07:00"}]
                    }
                }
            else:
                m.execute.return_value = {"calendars": {}}
            return m

        fake_gcal.freebusy.return_value.query.side_effect = _fb_query
        created_events = []

        def _ins(calendarId, body):
            m = MagicMock()
            rec = {"id": f"ev-{len(created_events) + 1}", **body}
            created_events.append(rec)
            m.execute.return_value = rec
            return m

        fake_gcal.events.return_value.insert.side_effect = _ins
        fake_notion = MagicMock()

        inter = _make_fake_inter()
        summary = await ed.process_eod_all_confirm(
            inter,
            confirm_sid,
            owner_id=FAKE_OWNER_ID,
            db_path=self.db_path,
            notion=fake_notion,
            gcal_service=fake_gcal,
            config=self._cfg(),
        )
        self.assertEqual(len(summary["created"]), 1)
        self.assertEqual(summary["created"][0]["page_id"], "p-free")
        self.assertEqual(len(summary["skipped_busy"]), 1)
        self.assertEqual(summary["skipped_busy"][0]["page_id"], "p-busy")
        self.assertIn("Việc trùng giờ 08:00", summary["message"])

    async def test_error_and_fallback_double_confirm_or_non_owner_rejected(self):
        import eod_discord as ed

        confirm_sid = store.put_component("eod_confirm", {"plan": []}, db_path=self.db_path)
        stranger = _make_fake_inter(user_id=999999999999999999)
        denied = await ed.process_eod_all_confirm(
            stranger, confirm_sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path
        )
        self.assertEqual(denied["status"], "denied")

        owner1 = _make_fake_inter()
        owner2 = _make_fake_inter()
        r1 = await ed.process_eod_all_confirm(owner1, confirm_sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        r2 = await ed.process_eod_all_confirm(owner2, confirm_sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "already_consumed")


class TestSubtask4Tier2SelectMorningDigestAndDocs(unittest.IsolatedAsyncioTestCase):
    """Subtask 4.4: Tầng 2 Select Menu xin đề xuất, morning_digest tùy chọn & docs/LIVE_TEST_phase4.md."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_happy_path_tier2_embed_has_no_slot_buttons_and_provides_select_menu(self):
        import eod_discord as ed

        tier2_items = [
            {"id": "b1", "title": "[P1] Ôn QLDL Tài chính", "category": "School", "due": "2026-12-20", "minutes": 90},
            {"id": "b2", "title": "[P3] Soạn giáo trình", "category": "Workspace", "due": "2026-12-10", "minutes": 60},
        ]
        embed, view = ed.build_tier2_embed_and_view(tier2_items, db_path=self.db_path)
        self.assertIn("QLDL Tài chính", embed.description)
        # Không có nút mk:pick trên Tầng 2, chỉ có Select Menu để chủ động xin đề xuất 1 việc
        custom_ids = [getattr(c, "custom_id", "") for c in view.children]
        self.assertTrue(all(not cid.startswith("mk:pick:") for cid in custom_ids))
        self.assertEqual(len(view.children), 1)

    async def test_edge_cases_morning_digest_formatting_and_default_disabled(self):
        import eod_discord as ed
        import json

        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(cfg.get("morning_digest", {}).get("enabled", False))

        t_morn = datetime(2026, 12, 9, 7, 45, tzinfo=common.TZ)
        txt = ed.format_morning_digest(
            t_morn,
            makeup_events_today=[{"title": "[Bù][P1 - INT14135] Bài tập 4.4", "start_hm": "09:00", "end_hm": "10:00"}],
            queued_tier1=[{"title": "[P1 - INT14135] Đề tổng hợp", "minutes": 60}],
        )
        self.assertIn("09:00–10:00", txt)
        self.assertIn("INT14135", txt)

    async def test_error_and_fallback_live_test_phase4_doc_exists(self):
        live_doc = ROOT / "docs" / "LIVE_TEST_phase4.md"
        self.assertTrue(live_doc.exists(), "Thiếu docs/LIVE_TEST_phase4.md")
        txt = live_doc.read_text(encoding="utf-8")
        self.assertIn("Chốt sổ", txt)
        self.assertIn("v2-phase-3-done", txt)


if __name__ == "__main__":
    unittest.main()
