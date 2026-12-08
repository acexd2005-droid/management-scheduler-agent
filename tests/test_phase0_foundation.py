"""Unit tests độc lập cho Phase 0: SQLite store, lớp Channel, wiring daemon & công cụ Rollback/An toàn.

Bao phủ 4 Subtask x 3 nhóm kiểm thử (Happy path, Edge cases, Error/Fallback):
- Subtask 1: scripts/store.py (SQLite WAL, outbox dedupe, heartbeat, atomic consume_component).
- Subtask 2: scripts/channels/* (dispatch primary=ntfy khớp v1.4, primary=discord outbox + mirror + fallback).
- Subtask 3: config.json, reminder_daemon.py, eod_reconcile.py, run_scheduler.py (--dry-run, mac_dialog).
- Subtask 4: changes_log.py, undo_changes.py, rollback.sh --dry-run, precommit_check.sh.
"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402


class TestSubtask1SqliteStore(unittest.TestCase):
    """Subtask 0.1: SQLite store (outbox, heartbeat, component_map, schema_version)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "data" / "agent.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path_init_enqueue_fetch_heartbeat_and_component(self):
        import store
        from channels.base import MsgKind, OutMessage

        v1 = store.init_db(self.db_path)
        v2 = store.init_db(self.db_path)
        self.assertGreaterEqual(v1, 1)
        self.assertEqual(v1, v2)
        self.assertTrue(self.db_path.exists())

        with sqlite3.connect(self.db_path) as conn:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        self.assertTrue({"outbox", "heartbeat", "component_map", "schema_version"}.issubset(tables))

        msg = OutMessage(
            kind=MsgKind.REMINDER,
            channel_key="reminders",
            title="⏰ Còn ~15 phút • School",
            body="14:00–15:30 • [P1] Ôn chương 4",
        )
        oid = store.enqueue(msg, dedupe_key="rem|ev1|15", db_path=self.db_path)
        self.assertIsInstance(oid, int)

        pending = store.fetch_pending(limit=10, db_path=self.db_path)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], oid)
        self.assertEqual(pending[0]["channel_key"], "reminders")
        self.assertEqual(pending[0]["payload"]["title"], "⏰ Còn ~15 phút • School")

        store.mark_sent(oid, discord_msg_id="disc-123", db_path=self.db_path)
        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])

        t_ref = datetime(2026, 12, 8, 14, 0, 0, tzinfo=common.TZ)
        store.beat("discord_bot", ts=t_ref, db_path=self.db_path)
        got_beat = store.last_beat("discord_bot", db_path=self.db_path)
        self.assertIsNotNone(got_beat)
        self.assertEqual(int(got_beat.timestamp()), int(t_ref.timestamp()))

        sid = store.put_component(
            "ask",
            {"event_key": "School|u1|2026-12-08T14:00:00+07:00", "title": "Ôn INT14135", "category": "School", "minutes": 90},
            db_path=self.db_path,
        )
        self.assertEqual(len(sid), 10)
        comp = store.get_component(sid, db_path=self.db_path)
        self.assertIsNotNone(comp)
        self.assertEqual(comp["kind"], "ask")
        self.assertEqual(comp["ref"]["minutes"], 90)
        self.assertIsNone(comp["consumed_at"])

    def test_edge_cases_dedupe_key_and_concurrent_atomic_consume(self):
        import store
        from channels.base import MsgKind, OutMessage

        store.init_db(self.db_path)
        msg = OutMessage(kind=MsgKind.ASK, channel_key="followup", title="T1", body="B1")
        first_id = store.enqueue(msg, dedupe_key="ask|same-key", db_path=self.db_path)
        second_id = store.enqueue(msg, dedupe_key="ask|same-key", db_path=self.db_path)
        self.assertIsNotNone(first_id)
        self.assertIsNone(second_id)
        self.assertEqual(len(store.fetch_pending(limit=10, db_path=self.db_path)), 1)

        sid = store.put_component("ask", {"event_key": "k-race"}, db_path=self.db_path)
        barrier = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait()
            ok = store.consume_component(sid, db_path=self.db_path)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 7)
        self.assertIsNotNone(store.get_component(sid, db_path=self.db_path)["consumed_at"])

    def test_error_and_fallback_unknown_component_missing_beat_and_failed_attempts(self):
        import store
        from channels.base import MsgKind, OutMessage

        store.init_db(self.db_path)
        self.assertIsNone(store.last_beat("missing_worker", db_path=self.db_path))
        self.assertIsNone(store.get_component("0000000000", db_path=self.db_path))
        self.assertFalse(store.consume_component("0000000000", db_path=self.db_path))

        oid = store.enqueue(
            OutMessage(kind=MsgKind.INFO, channel_key="reminders", title="Ping", body="Body"),
            db_path=self.db_path,
        )
        self.assertEqual(store.increment_attempt(oid, db_path=self.db_path), 1)
        self.assertEqual(store.increment_attempt(oid, db_path=self.db_path), 2)
        store.mark_failed(oid, status="failed", db_path=self.db_path)
        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])


class TestSubtask2ChannelsAndDispatch(unittest.TestCase):
    """Subtask 0.2: channels.dispatch, ntfy parity với v1.4, discord outbox & fallback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path_primary_ntfy_matches_v14_exact_parameters(self):
        import channels
        from channels.base import MsgKind, OutMessage
        import store

        store.init_db(self.db_path)
        cfg = {"channels": {"primary": "ntfy", "mirror_ntfy": False, "heartbeat_timeout_sec": 180}}

        rem_msg = OutMessage(
            kind=MsgKind.REMINDER,
            channel_key="reminders",
            title="⏰ Còn ~15 phút • School",
            body="14:00–15:30 • [P1 - INT14135] Ôn chương 4",
            priority=3,
        )
        with patch("common.ntfy_publish", return_value={"status": 200}) as mock_pub:
            res = channels.dispatch(rem_msg, config=cfg, db_path=self.db_path)
        self.assertEqual(res["channel"], "ntfy")
        mock_pub.assert_called_once_with(
            "⏰ Còn ~15 phút • School",
            "14:00–15:30 • [P1 - INT14135] Ôn chương 4",
            priority=3,
            tags=None,
        )

        ev_key = "School|uid123|2026-12-08T14:00:00+07:00"
        ask_msg = OutMessage(
            kind=MsgKind.ASK,
            channel_key="followup",
            title="[P1 - INT14135] Ôn chương 4",
            body="Đã hết giờ cho block",
            priority=4,
            dedupe_key=f"ask|{ev_key}",
            meta={
                "event_key": ev_key,
                "title": "[P1 - INT14135] Ôn chương 4",
                "category": "School",
                "minutes": 90,
            },
        )
        fake_state = common._default_state()
        with (
            patch("common.ntfy_topic", return_value="test-topic-mock"),
            patch("common.state_lock"),
            patch("common.load_state", return_value=fake_state),
            patch("common.save_state"),
            patch("common.ntfy_publish", return_value={"status": 200}) as mock_ask_pub,
        ):
            channels.dispatch(ask_msg, config=cfg, db_path=self.db_path)

        mock_ask_pub.assert_called_once()
        _, kwargs = mock_ask_pub.call_args
        self.assertEqual(kwargs["title"], "Work & Study Manager • [School]")
        self.assertEqual(
            kwargs["message"],
            "Đã hết giờ cho block:\n[P1 - INT14135] Ôn chương 4\n\nBạn đã hoàn thành chưa?",
        )
        self.assertEqual(kwargs["priority"], 4)
        self.assertEqual(kwargs["tags"], ["hourglass_flowing_sand"])
        self.assertIn("Đã xong", kwargs["actions_header"])
        self.assertIn("Xong 1 phần", kwargs["actions_header"])
        self.assertIn("Chưa xong - Xếp bù", kwargs["actions_header"])

    def test_edge_cases_primary_discord_alive_enqueues_and_mirror_ntfy(self):
        import channels
        from channels.base import MsgKind, OutMessage
        import store

        store.init_db(self.db_path)
        t_now = datetime(2026, 12, 8, 15, 0, 0, tzinfo=common.TZ)
        store.beat("discord_bot", ts=t_now - timedelta(seconds=30), db_path=self.db_path)

        cfg_no_mirror = {"channels": {"primary": "discord", "mirror_ntfy": False, "heartbeat_timeout_sec": 180}}
        msg1 = OutMessage(
            kind=MsgKind.REMINDER,
            channel_key="reminders",
            title="Nhắc 1",
            body="Nội dung 1",
            dedupe_key="rem|1",
        )
        with patch("common.ntfy_publish") as mock_pub:
            r1 = channels.dispatch(msg1, config=cfg_no_mirror, db_path=self.db_path, now_dt=t_now)
        self.assertEqual(r1["channel"], "discord")
        self.assertIsInstance(r1["outbox_id"], int)
        mock_pub.assert_not_called()

        cfg_mirror = {"channels": {"primary": "discord", "mirror_ntfy": True, "heartbeat_timeout_sec": 180}}
        msg2 = OutMessage(
            kind=MsgKind.REMINDER,
            channel_key="reminders",
            title="Nhắc 2",
            body="Nội dung 2",
            dedupe_key="rem|2",
        )
        with patch("common.ntfy_publish", return_value={"status": 200}) as mock_pub2:
            r2 = channels.dispatch(msg2, config=cfg_mirror, db_path=self.db_path, now_dt=t_now)
        self.assertEqual(r2["channel"], "discord")
        self.assertTrue(r2["mirrored"])
        mock_pub2.assert_called_once()
        self.assertEqual(len(store.fetch_pending(limit=10, db_path=self.db_path)), 2)

    def test_error_and_fallback_primary_discord_stale_or_missing_heartbeat_falls_back_to_ntfy(self):
        import channels
        from channels.base import MsgKind, OutMessage
        import store

        store.init_db(self.db_path)
        t_now = datetime(2026, 12, 8, 15, 0, 0, tzinfo=common.TZ)
        cfg = {"channels": {"primary": "discord", "mirror_ntfy": False, "heartbeat_timeout_sec": 180}}
        msg = OutMessage(kind=MsgKind.EOD_REPORT, channel_key="eod", title="EOD", body="Tóm tắt")

        # 1) Chưa từng có heartbeat
        with patch("common.ntfy_publish", return_value={"status": 200}) as mock_pub:
            r_missing = channels.dispatch(msg, config=cfg, db_path=self.db_path, now_dt=t_now)
        self.assertEqual(r_missing["channel"], "ntfy")
        self.assertTrue(r_missing["fallback"])
        mock_pub.assert_called_once()
        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])

        # 2) Heartbeat đã quá hạn 181 giây
        store.beat("discord_bot", ts=t_now - timedelta(seconds=181), db_path=self.db_path)
        with patch("common.ntfy_publish", return_value={"status": 200}) as mock_pub2:
            r_stale = channels.dispatch(msg, config=cfg, db_path=self.db_path, now_dt=t_now)
        self.assertEqual(r_stale["channel"], "ntfy")
        self.assertTrue(r_stale["fallback"])
        mock_pub2.assert_called_once()
        self.assertEqual(store.fetch_pending(limit=10, db_path=self.db_path), [])


class TestSubtask3DaemonWiringAndSchedulerDryRun(unittest.TestCase):
    """Subtask 0.3: config.json mới, reminder_daemon/eod_reconcile dùng dispatch & run_scheduler --dry-run."""

    def test_happy_path_config_blocks_and_reminder_uses_dispatch(self):
        from calendar_source import Event
        import reminder_daemon as rd

        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["channels"]["primary"], "ntfy")
        self.assertIn("heartbeat_timeout_sec", cfg["channels"])
        self.assertIn("mac_dialog", cfg["channels"])
        self.assertEqual(cfg["discord"]["channel_names"]["followup"], "hậu-kiểm")
        self.assertEqual(cfg["makeup"]["event_prefix"], "[Bù]")

        t = datetime(2026, 12, 8, 13, 45, 0, tzinfo=common.TZ)
        ev = Event(
            key="School|ev1|2026-12-08T14:00:00+07:00",
            cal="School",
            category="School",
            title="[P1 - INT14135] Ôn chương 4",
            start=datetime(2026, 12, 8, 14, 0, 0, tzinfo=common.TZ),
            end=datetime(2026, 12, 8, 15, 30, 0, tzinfo=common.TZ),
        )
        st = common._default_state()
        with (
            patch.object(rd, "notify") as mock_notify,
            patch("channels.dispatch") as mock_dispatch,
        ):
            sent = rd.handle_notifications([ev], t, st, dry=False)
        self.assertEqual(sent, 1)
        mock_notify.assert_called_once()
        self.assertFalse(mock_notify.call_args.kwargs.get("push", True))
        mock_dispatch.assert_called_once()

    def test_edge_cases_mac_dialog_false_skips_osascript_popup_and_run_scheduler_dry_run(self):
        from calendar_source import Event
        import reminder_daemon as rd
        import run_scheduler as rs

        t = datetime(2026, 12, 8, 15, 36, 0, tzinfo=common.TZ)
        ev = Event(
            key="School|ev2|2026-12-08T14:00:00+07:00",
            cal="School",
            category="School",
            title="[P1 - INT14135] Ôn chương 4",
            start=datetime(2026, 12, 8, 14, 0, 0, tzinfo=common.TZ),
            end=datetime(2026, 12, 8, 15, 30, 0, tzinfo=common.TZ),
        )
        fake_st = common._default_state()
        with (
            patch.dict(rd.CONFIG, {"channels": {"primary": "discord", "mac_dialog": False}}, clear=False),
            patch.object(rd, "state_lock"),
            patch.object(rd, "load_state", return_value=fake_st),
            patch.object(rd, "save_state"),
            patch("channels.dispatch") as mock_dispatch,
            patch.object(rd, "ask_task_status") as mock_dialog,
            patch.object(rd, "run_complete_task") as mock_complete,
        ):
            asked = rd.handle_followups([ev], t, fake_st, dry=False)
        self.assertEqual(asked, 1)
        mock_dispatch.assert_called_once()
        mock_dialog.assert_not_called()
        mock_complete.assert_not_called()

        with (
            patch.object(rs, "load_state", return_value={"eod_done": {}}),
            patch.object(rs, "run") as mock_run,
        ):
            rc = rs.main(["--dry-run", "--now", "2026-12-08T22:50:00+07:00"])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_run.call_count, 2)
        for call in mock_run.call_args_list:
            self.assertIn("--dry-run", call.args[1])

    def test_error_and_fallback_dry_run_dispatches_nothing(self):
        from calendar_source import Event
        import reminder_daemon as rd

        t_rem = datetime(2026, 12, 8, 13, 50, 0, tzinfo=common.TZ)
        t_ask = datetime(2026, 12, 8, 15, 36, 0, tzinfo=common.TZ)
        ev = Event(
            key="School|ev3|2026-12-08T14:00:00+07:00",
            cal="School",
            category="School",
            title="[P1] Task dry run",
            start=datetime(2026, 12, 8, 14, 0, 0, tzinfo=common.TZ),
            end=datetime(2026, 12, 8, 15, 30, 0, tzinfo=common.TZ),
        )
        st = common._default_state()
        with patch("channels.dispatch") as mock_dispatch:
            rd.handle_notifications([ev], t_rem, st, dry=True)
            rd.handle_followups([ev], t_ask, st, dry=True)
        mock_dispatch.assert_not_called()


class TestSubtask4RollbackUndoAndPrecommit(unittest.TestCase):
    """Subtask 0.4: changes_log.py, undo_changes.py, rollback.sh --dry-run, precommit_check.sh."""

    def test_happy_path_changes_log_and_undo_changes_dry_run_and_execute(self):
        import changes_log
        import undo_changes

        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "changes.jsonl"
            changes_log.log_change(
                system="notion",
                op="create",
                page_or_ds_id="page-created-1",
                before={},
                after={"Status": {"status": {"name": "Not Started"}}},
                ts="2026-12-08T13:10:00+07:00",
                log_path=log_file,
            )
            changes_log.log_change(
                system="notion",
                op="update",
                page_or_ds_id="page-existing-2",
                before={"Status": {"status": {"name": "Not Started"}}},
                after={"Status": {"status": {"name": "Done"}}},
                ts="2026-12-08T13:15:00+07:00",
                log_path=log_file,
            )

            fake_notion = MagicMock()
            actions_dry = undo_changes.undo_since(
                "2026-12-08T13:00:00+07:00",
                dry_run=True,
                notion=fake_notion,
                log_path=log_file,
            )
            self.assertEqual(len(actions_dry), 2)
            fake_notion.pages.update.assert_not_called()

            actions_exec = undo_changes.undo_since(
                "2026-12-08T13:00:00+07:00",
                dry_run=False,
                notion=fake_notion,
                log_path=log_file,
            )
            self.assertEqual(len(actions_exec), 2)
            self.assertEqual(fake_notion.pages.update.call_count, 2)
            first_call = fake_notion.pages.update.call_args_list[0].kwargs
            second_call = fake_notion.pages.update.call_args_list[1].kwargs
            self.assertEqual(first_call["page_id"], "page-existing-2")
            self.assertEqual(first_call["properties"], {"Status": {"status": {"name": "Not Started"}}})
            self.assertEqual(second_call["page_id"], "page-created-1")
            self.assertTrue(second_call.get("archived") or second_call.get("in_trash"))

    def test_edge_cases_rollback_dry_run_with_spaced_workspace_path(self):
        script = ROOT / "scripts" / "rollback.sh"
        self.assertTrue(script.exists(), "Thiếu scripts/rollback.sh")
        r = subprocess.run(
            ["bash", str(script), "v1.4-baseline", "--dry-run"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r.returncode, 0, msg=f"stdout={r.stdout}\nstderr={r.stderr}")
        self.assertIn("DRY-RUN", r.stdout.upper())
        self.assertIn("v1.4-baseline", r.stdout)

    def test_error_and_fallback_rollback_bad_tag_and_precommit_blocks_secrets(self):
        rollback_sh = ROOT / "scripts" / "rollback.sh"
        precommit_sh = ROOT / "scripts" / "precommit_check.sh"
        self.assertTrue(precommit_sh.exists(), "Thiếu scripts/precommit_check.sh")

        r_bad = subprocess.run(
            ["bash", str(rollback_sh), "nonexistent-tag-9999", "--dry-run"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(r_bad.returncode, 0)

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init"], cwd=td, check=True, capture_output=True)
            (repo / "clean.py").write_text("x = 1\n", encoding="utf-8")
            (repo / ".env.example").write_text("NOTION_TOKEN=your_placeholder_here\n", encoding="utf-8")
            subprocess.run(["git", "add", "clean.py", ".env.example"], cwd=td, check=True)
            r_ok = subprocess.run(["bash", str(precommit_sh)], cwd=td, capture_output=True, text=True)
            self.assertEqual(r_ok.returncode, 0, msg=r_ok.stdout + r_ok.stderr)

            # Stage file có token ntn_ thật -> phải chặn rc != 0
            (repo / "leak.py").write_text('TOK = "' + 'ntn_' + '1234567890abcdefSECRET"\n', encoding="utf-8")
            subprocess.run(["git", "add", "leak.py"], cwd=td, check=True)
            r_leak = subprocess.run(["bash", str(precommit_sh)], cwd=td, capture_output=True, text=True)
            self.assertNotEqual(r_leak.returncode, 0)

            # Reset leak.py, thử stage file .env -> phải chặn rc != 0
            subprocess.run(["git", "rm", "--cached", "leak.py"], cwd=td, check=True, capture_output=True)
            (repo / ".env").write_text("A=1\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", ".env"], cwd=td, check=True)
            r_env = subprocess.run(["bash", str(precommit_sh)], cwd=td, capture_output=True, text=True)
            self.assertNotEqual(r_env.returncode, 0)


if __name__ == "__main__":
    unittest.main()
