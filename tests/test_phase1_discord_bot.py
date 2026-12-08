"""Unit tests độc lập cho Phase 1: Lớp actions dùng chung, refactor ntfy_listener, Discord Views/Modals & Bot loops.

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: scripts/actions.py & hồi quy scripts/ntfy_listener.py (3 trạng thái, pending_note 15p, chống ghi đè).
- Subtask 2: scripts/discord_views.py (owner guard, consume idempotent, disable 3 nút, modal Đã xong & Xong 1 phần).
- Subtask 3: scripts/discord_bot.py & requirements.txt (outbox delivery, retry 3 lần -> fallback ntfy, intents, --dry-run).
- Subtask 4: launchd/com.huyhoang.discordbot.plist, docs/SETUP_DISCORD.md, docs/LIVE_TEST_phase1.md.
"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import ntfy_listener as nl  # noqa: E402
import store  # noqa: E402
from channels.base import MsgKind, OutMessage  # noqa: E402

FAKE_OWNER_ID = 111111111111111111
FAKE_STRANGER_ID = 222222222222222222


def _make_fake_interaction(user_id: int, message=None):
    inter = MagicMock()
    inter.user = MagicMock()
    inter.user.id = user_id
    inter.message = message or MagicMock()
    inter.message.edit = AsyncMock()
    inter.message.embeds = []
    inter.response = MagicMock()
    inter.response.is_done.return_value = False
    inter.response.send_message = AsyncMock()
    inter.response.defer = AsyncMock()
    inter.response.send_modal = AsyncMock()
    inter.followup = MagicMock()
    inter.followup.send = AsyncMock()
    return inter


class TestSubtask1ActionsAndNtfyRegression(unittest.TestCase):
    """Subtask 1.1: actions.handle_status cho 3 action & hồi quy ntfy_listener sau refactor."""

    def test_happy_path_actions_handle_status_three_actions(self):
        import actions

        ev_key = "School|ev-act-1|2026-12-08T14:00:00+07:00"
        base_asks = {
            ev_key: {
                "title": "[P1 - INT14135] Ôn chương 4",
                "category": "School",
                "minutes": 90,
                "dry_run": False,
                "resolved": False,
            }
        }

        # 1) completed kèm note
        st1 = common._default_state()
        st1["asks"] = json.loads(json.dumps(base_asks))
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st1),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct,
        ):
            r1 = actions.handle_status(ev_key, "completed", note="Xong hết bài tập", source="discord")
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["already_resolved"])
        self.assertIn("Done", r1["message"])
        mock_ct.assert_called_once_with(
            "[P1 - INT14135] Ôn chương 4",
            "School",
            "completed",
            minutes=None,
            key=ev_key,
            note="Xong hết bài tập",
            next_task=None,
            dry_run=False,
        )
        self.assertTrue(st1["events"][ev_key]["resolved"])

        # 2) partial kèm note & next_task
        st2 = common._default_state()
        st2["asks"] = json.loads(json.dumps(base_asks))
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st2),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct2,
        ):
            r2 = actions.handle_status(
                ev_key,
                "partial",
                note="Xong mục 4.1",
                next_task="Làm tiếp mục 4.2",
                source="discord",
            )
        self.assertTrue(r2["ok"])
        mock_ct2.assert_called_once_with(
            "[P1 - INT14135] Ôn chương 4",
            "School",
            "partial",
            minutes=None,
            key=ev_key,
            note="Xong mục 4.1",
            next_task="Làm tiếp mục 4.2",
            dry_run=False,
        )

        # 3) overdue truyền đúng minutes
        st3 = common._default_state()
        st3["asks"] = json.loads(json.dumps(base_asks))
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st3),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct3,
        ):
            r3 = actions.handle_status(ev_key, "overdue", source="discord")
        self.assertTrue(r3["ok"])
        mock_ct3.assert_called_once_with(
            "[P1 - INT14135] Ôn chương 4",
            "School",
            "overdue",
            minutes=90,
            key=ev_key,
            note=None,
            next_task=None,
            dry_run=False,
        )

    def test_edge_cases_already_resolved_and_ntfy_listener_pending_note_flow(self):
        import actions

        ev_key = "School|ev-res|2026-12-08T14:00:00+07:00"
        st = common._default_state()
        st["events"][ev_key] = {"title": "Ôn QTRR", "category": "School", "status": "completed", "resolved": True}
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task") as mock_ct,
        ):
            res = actions.handle_status(ev_key, "overdue", source="discord")
        self.assertFalse(res["ok"])
        self.assertTrue(res["already_resolved"])
        self.assertEqual(res["resolved_status"], "completed")
        mock_ct.assert_not_called()

        # Hồi quy ntfy_listener: bấm nút partial tạo pending_note 15p, sau đó gửi text 'Tiến độ | Việc còn lại'
        st_ntfy = common._default_state()
        ev_k2 = "School|ev-ntfy|2026-12-08T16:00:00+07:00"
        st_ntfy["asks"][ev_k2] = {
            "title": "[P1] Ôn ATBMHTTT",
            "category": "School",
            "minutes": 60,
            "dry_run": False,
            "resolved": False,
        }
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st_ntfy),
            patch("common.save_state"),
            patch.object(nl, "state_lock"),
            patch.object(nl, "load_state", return_value=st_ntfy),
            patch.object(nl, "save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct_btn,
            patch.object(nl, "run_complete_task", return_value=True) as mock_ct_txt,
            patch.object(nl, "ntfy_publish") as mock_pub,
        ):
            nl.handle_reply({"id": "m-btn-1", "message": json.dumps({"action": "partial", "key": ev_k2})})
            self.assertIn("pending_note", st_ntfy)
            self.assertEqual(st_ntfy["pending_note"]["event_key"], ev_k2)
            mock_ct_btn.assert_called_once()

            nl.handle_reply({"id": "m-txt-2", "message": "Đã đọc Ch.1 | Đọc tiếp Ch.2"})
            mock_ct_txt.assert_called_once()
            self.assertNotIn("pending_note", st_ntfy)
            self.assertEqual(mock_pub.call_count, 2)

    def test_error_and_fallback_missing_meta_invalid_action_and_notion_failure(self):
        import actions

        st = common._default_state()
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
        ):
            r_inv = actions.handle_status("k1", "unknown_action")
            self.assertFalse(r_inv["ok"])
            r_miss = actions.handle_status("missing_key", "completed")
            self.assertFalse(r_miss["ok"])
            self.assertTrue(r_miss.get("missing_meta"))

        ev_err = "School|ev-err|2026-12-08T14:00:00+07:00"
        st["asks"][ev_err] = {"title": "Ôn Blockchain", "category": "School", "minutes": 60, "resolved": False}
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=False),
        ):
            r_fail = actions.handle_status(ev_err, "completed")
        self.assertFalse(r_fail["ok"])
        self.assertIn("Lỗi Notion", r_fail["message"])
        self.assertFalse(st.get("events", {}).get(ev_err, {}).get("resolved", False))


class TestSubtask2DiscordViewsAndModals(unittest.IsolatedAsyncioTestCase):
    """Subtask 1.2: discord_views.py (owner guard, idempotent consume, disable buttons, modals)."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_happy_path_followup_embed_overdue_click_and_completed_modal(self):
        import discord_views as dv

        ev_key = "School|ev-d1|2026-12-08T14:00:00+07:00"
        payload = {
            "kind": "ask",
            "channel_key": "followup",
            "title": "[P1 - INT14135] Ôn chương 4",
            "body": "[P1 - INT14135] Ôn chương 4 (14:00–15:30, 90 phút)\nBạn đã hoàn thành chưa?",
            "meta": {
                "event_key": ev_key,
                "title": "[P1 - INT14135] Ôn chương 4",
                "category": "School",
                "minutes": 90,
                "start_hm": "14:00",
                "end_hm": "15:30",
            },
        }
        embed, view, sid = dv.build_followup_embed_and_view(payload, db_path=self.db_path)
        self.assertIn("School", embed.title)
        self.assertEqual(len(view.children), 3)
        for child in view.children:
            self.assertLessEqual(len(child.custom_id), 100)
            self.assertTrue(child.custom_id.endswith(f":{sid}"))

        # 1) Bấm nút overdue -> defer + gọi handle_status + edit message vô hiệu hóa 3 nút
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
        inter = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock)

        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct,
        ):
            outcome = await dv.process_ask_click(
                inter, "overdue", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path
            )

        self.assertEqual(outcome, "overdue")
        inter.response.defer.assert_awaited_once()
        mock_ct.assert_called_once()
        msg_mock.edit.assert_awaited_once()
        edited_view = msg_mock.edit.await_args.kwargs["view"]
        self.assertTrue(all(btn.disabled for btn in edited_view.children))

        # 2) Bấm nút completed trên sự kiện mới -> mở modal -> submit modal
        ev_key2 = "School|ev-d2|2026-12-08T16:00:00+07:00"
        payload2 = dict(payload, meta=dict(payload["meta"], event_key=ev_key2))
        embed2, _, sid2 = dv.build_followup_embed_and_view(payload2, db_path=self.db_path)
        st["asks"][ev_key2] = {
            "title": "[P1 - INT14135] Ôn chương 4",
            "category": "School",
            "minutes": 90,
            "resolved": False,
        }
        msg_mock2 = MagicMock()
        msg_mock2.embeds = [embed2]
        msg_mock2.edit = AsyncMock()
        inter_btn = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock2)

        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
        ):
            out_modal = await dv.process_ask_click(
                inter_btn, "completed", sid2, owner_id=FAKE_OWNER_ID, db_path=self.db_path
            )
        self.assertEqual(out_modal, "modal_completed")
        inter_btn.response.send_modal.assert_awaited_once()
        modal_obj = inter_btn.response.send_modal.await_args.args[0]
        modal_obj.note_input._value = "Đã làm xong đề mẫu"

        inter_submit = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock2)
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct2,
        ):
            await modal_obj.on_submit(inter_submit)

        inter_submit.response.defer.assert_awaited_once()
        mock_ct2.assert_called_once()
        self.assertEqual(mock_ct2.call_args.kwargs["note"], "Đã làm xong đề mẫu")
        msg_mock2.edit.assert_awaited_once()
        self.assertTrue(all(btn.disabled for btn in msg_mock2.edit.await_args.kwargs["view"].children))

    async def test_edge_cases_second_click_or_mac_resolved_and_partial_modal(self):
        import discord_views as dv

        ev_key = "School|ev-dup|2026-12-08T18:00:00+07:00"
        payload = {
            "kind": "ask",
            "channel_key": "followup",
            "title": "[P1] Ôn QLDL",
            "body": "Bạn đã hoàn thành chưa?",
            "meta": {"event_key": ev_key, "title": "[P1] Ôn QLDL", "category": "School", "minutes": 60},
        }
        embed, _, sid = dv.build_followup_embed_and_view(payload, db_path=self.db_path)
        st = common._default_state()
        st["asks"][ev_key] = {"title": "[P1] Ôn QLDL", "category": "School", "minutes": 60, "resolved": False}

        # Mở modal partial (2 ô: Đã làm được & Phần còn lại)
        msg_mock = MagicMock()
        msg_mock.embeds = [embed]
        msg_mock.edit = AsyncMock()
        inter1 = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock)
        with patch("common.load_state", return_value=st):
            res1 = await dv.process_ask_click(inter1, "partial", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        self.assertEqual(res1, "modal_partial")
        modal_p = inter1.response.send_modal.await_args.args[0]
        modal_p.done_input._value = "Xong PCA"
        modal_p.remaining_input._value = "Còn t-SNE"

        inter_sub = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock)
        with (
            patch("common.state_lock"),
            patch("common.load_state", return_value=st),
            patch("common.save_state"),
            patch("common.run_complete_task", return_value=True) as mock_ct_p,
        ):
            await modal_p.on_submit(inter_sub)
        mock_ct_p.assert_called_once()
        self.assertEqual(mock_ct_p.call_args.kwargs["note"], "Xong PCA")
        self.assertEqual(mock_ct_p.call_args.kwargs["next_task"], "Còn t-SNE")

        # Bấm lần 2 sau khi đã resolved -> trả lời ephemeral 'Việc này đã được xử lý', không gọi complete_task
        inter2 = _make_fake_interaction(FAKE_OWNER_ID, message=msg_mock)
        with (
            patch("common.load_state", return_value=st),
            patch("common.run_complete_task") as mock_ct_dup,
        ):
            res2 = await dv.process_ask_click(inter2, "completed", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path)
        self.assertEqual(res2, "already_resolved")
        inter2.response.send_message.assert_awaited_once()
        self.assertTrue(inter2.response.send_message.await_args.kwargs.get("ephemeral"))
        self.assertIn("Việc này đã được xử lý", inter2.response.send_message.await_args.args[0])
        mock_ct_dup.assert_not_called()

    async def test_error_and_fallback_non_owner_blocked_and_unknown_short_id(self):
        import discord_views as dv

        sid = store.put_component(
            "ask",
            {"event_key": "School|k|1", "title": "T", "category": "School", "minutes": 60},
            db_path=self.db_path,
        )
        stranger_inter = _make_fake_interaction(FAKE_STRANGER_ID)
        with patch("common.run_complete_task") as mock_ct:
            out = await dv.process_ask_click(
                stranger_inter, "overdue", sid, owner_id=FAKE_OWNER_ID, db_path=self.db_path
            )
        self.assertEqual(out, "denied")
        stranger_inter.response.send_message.assert_awaited_once()
        self.assertTrue(stranger_inter.response.send_message.await_args.kwargs.get("ephemeral"))
        self.assertIn("Không có quyền", stranger_inter.response.send_message.await_args.args[0])
        mock_ct.assert_not_called()
        self.assertIsNone(store.get_component(sid, db_path=self.db_path)["consumed_at"])

        # short_id không tồn tại -> ephemeral báo không tìm thấy
        owner_inter = _make_fake_interaction(FAKE_OWNER_ID)
        out_missing = await dv.process_ask_click(
            owner_inter, "overdue", "zzzzzzzzzz", owner_id=FAKE_OWNER_ID, db_path=self.db_path
        )
        self.assertEqual(out_missing, "missing")
        owner_inter.response.send_message.assert_awaited_once()
        self.assertTrue(owner_inter.response.send_message.await_args.kwargs.get("ephemeral"))


class TestSubtask3DiscordBotLoopsAndConfig(unittest.IsolatedAsyncioTestCase):
    """Subtask 1.3: discord_bot.py (outbox delivery, retry 3x -> ntfy fallback, intents, --dry-run)."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        store.init_db(self.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_happy_path_deliver_outbox_reminder_and_followup_and_intents(self):
        import discord_bot as db

        intents = db.create_bot_intents({"channels": {"primary": "discord"}})
        self.assertFalse(intents.message_content)

        rem_ch = MagicMock()
        rem_sent = MagicMock()
        rem_sent.id = 9001
        rem_ch.send = AsyncMock(return_value=rem_sent)

        fol_ch = MagicMock()
        fol_sent = MagicMock()
        fol_sent.id = 9002
        fol_ch.send = AsyncMock(return_value=fol_sent)

        store.enqueue(
            OutMessage(kind=MsgKind.REMINDER, channel_key="reminders", title="⏰ Còn ~15 phút", body="14:00 • Task A"),
            dedupe_key="r1",
            db_path=self.db_path,
        )
        store.enqueue(
            OutMessage(
                kind=MsgKind.ASK,
                channel_key="followup",
                title="[P1] Task A",
                body="Hết giờ",
                meta={"event_key": "School|a|1", "title": "[P1] Task A", "category": "School", "minutes": 60},
            ),
            dedupe_key="a1",
            db_path=self.db_path,
        )

        stats = await db.deliver_outbox_batch(
            {"reminders": rem_ch, "followup": fol_ch},
            db_path=self.db_path,
        )
        self.assertEqual(stats["sent"], 2)
        rem_ch.send.assert_awaited_once()
        fol_ch.send.assert_awaited_once()
        self.assertIn("view", fol_ch.send.await_args.kwargs)
        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])

    async def test_edge_cases_guild_channel_resolution_and_cli_dry_run(self):
        import discord_bot as db

        fake_guild = MagicMock()
        ch_objs = []
        for idx, cname in enumerate(["nhắc-lịch", "hậu-kiểm", "xếp-bù", "chốt-sổ", "trợ-lý"], 1):
            c = MagicMock()
            c.id = idx
            c.name = cname
            ch_objs.append(c)
        fake_guild.text_channels = ch_objs

        mapped = db.resolve_guild_channels(fake_guild)
        self.assertEqual(set(mapped.keys()), {"reminders", "followup", "makeup", "eod", "assistant"})
        self.assertEqual(mapped["followup"].name, "hậu-kiểm")

        r = subprocess.run(
            [common.PYTHON, str(ROOT / "scripts" / "discord_bot.py"), "--dry-run"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)
        self.assertIn("DRY-RUN", r.stdout.upper())

    async def test_error_and_fallback_send_fails_three_times_falls_back_to_ntfy(self):
        import discord_bot as db

        bad_ch = MagicMock()
        bad_ch.send = AsyncMock(side_effect=RuntimeError("Discord 503 Unavailable"))

        store.enqueue(
            OutMessage(kind=MsgKind.REMINDER, channel_key="reminders", title="⏰ Nhắc lỗi", body="Nội dung"),
            dedupe_key="r-err",
            db_path=self.db_path,
        )

        with patch("channels.ntfy_channel.send", return_value={"status": 200}) as mock_ntfy:
            s1 = await db.deliver_outbox_batch({"reminders": bad_ch}, db_path=self.db_path, max_attempts=3)
            self.assertEqual(s1["retried"], 1)
            self.assertEqual(s1["fallback"], 0)
            mock_ntfy.assert_not_called()

            s2 = await db.deliver_outbox_batch({"reminders": bad_ch}, db_path=self.db_path, max_attempts=3)
            self.assertEqual(s2["retried"], 1)
            self.assertEqual(s2["fallback"], 0)

            s3 = await db.deliver_outbox_batch({"reminders": bad_ch}, db_path=self.db_path, max_attempts=3)
            self.assertEqual(s3["fallback"], 1)
            mock_ntfy.assert_called_once()

        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])


class TestSubtask4PlistRequirementsAndDocs(unittest.TestCase):
    """Subtask 1.4: requirements.txt, launchd plist mẫu & tài liệu cài đặt / live test Phase 1."""

    def test_happy_path_plist_valid_xml_and_keepalive(self):
        plist_path = ROOT / "launchd" / "com.huyhoang.discordbot.plist"
        self.assertTrue(plist_path.exists(), "Thiếu launchd/com.huyhoang.discordbot.plist")
        data = plistlib.loads(plist_path.read_bytes())
        self.assertEqual(data["Label"], "com.huyhoang.discordbot")
        self.assertTrue(data["KeepAlive"])
        self.assertEqual(data["ThrottleInterval"], 10)
        self.assertTrue(any("discord_bot.py" in arg for arg in data["ProgramArguments"]))
        self.assertIn("discord_bot.log", data["StandardOutPath"])

    def test_edge_cases_requirements_pinned_and_spaced_working_dir(self):
        req_path = ROOT / "requirements.txt"
        self.assertTrue(req_path.exists(), "Thiếu requirements.txt")
        req_txt = req_path.read_text(encoding="utf-8")
        self.assertIn("discord.py", req_txt)
        self.assertIn("notion-client", req_txt)
        self.assertIn("icalendar", req_txt)

        plist_data = plistlib.loads((ROOT / "launchd" / "com.huyhoang.discordbot.plist").read_bytes())
        self.assertEqual(plist_data["WorkingDirectory"], str(ROOT))

    def test_error_and_fallback_setup_and_live_test_docs_include_rollback_and_no_message_intent(self):
        setup_doc = ROOT / "docs" / "SETUP_DISCORD.md"
        live_doc = ROOT / "docs" / "LIVE_TEST_phase1.md"
        self.assertTrue(setup_doc.exists(), "Thiếu docs/SETUP_DISCORD.md")
        self.assertTrue(live_doc.exists(), "Thiếu docs/LIVE_TEST_phase1.md")

        setup_txt = setup_doc.read_text(encoding="utf-8")
        live_txt = live_doc.read_text(encoding="utf-8")
        self.assertIn("DISCORD_BOT_TOKEN", setup_txt)
        self.assertIn("Message Content Intent", setup_txt)
        self.assertIn("rollback.sh", live_txt)
        self.assertIn("v2-phase-0-done", live_txt)


if __name__ == "__main__":
    unittest.main()
