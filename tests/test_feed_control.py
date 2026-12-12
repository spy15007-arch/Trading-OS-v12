from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from dashboard import feed_control


class FeedControlTests(unittest.TestCase):
    def test_heartbeat_requires_timezone_aware_timestamp(self):
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        self.assertTrue(feed_control.heartbeat_is_current({"connection": "CONNECTED", "updated_at_ist": now.isoformat()}))
        self.assertFalse(feed_control.heartbeat_is_current({"connection": "CONNECTED", "updated_at_ist": (now - timedelta(seconds=90)).isoformat()}))
        self.assertFalse(feed_control.heartbeat_is_current({"connection": "STOPPED", "updated_at_ist": now.isoformat()}))
        self.assertFalse(feed_control.heartbeat_is_current({"connection": "CONNECTED", "updated_at_ist": now.replace(tzinfo=None).isoformat()}))

    def test_pid_is_read_from_provider_status(self):
        with patch.dict(feed_control.FEEDS["Angel One"], {"service_status": None, "launch_record": None}):
            self.assertEqual(feed_control.provider_pid("Angel One", {"supervisor_pid": 1234}), 1234)
        self.assertEqual(feed_control.provider_pid("m.Stock", {"launcher_pid": 1234, "runner_pid": 5678}), 5678)
        self.assertIsNone(feed_control.provider_pid("m.Stock", {}))

    def test_running_state_uses_process_pid_even_if_ticks_are_stale(self):
        with patch.dict(feed_control.FEEDS["Angel One"], {"service_status": None, "launch_record": None}), \
             patch.object(feed_control, "pid_is_running", return_value=True):
            self.assertTrue(feed_control.provider_is_running("Angel One", {"supervisor_pid": 1234, "status": "STALE"}))

    def test_connect_is_idempotent_when_process_is_running(self):
        with patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678}), \
             patch.object(feed_control, "provider_pid", return_value=5678), \
             patch.object(feed_control, "pid_is_running", return_value=True), \
             patch.object(feed_control.subprocess, "Popen") as popen:
            result = feed_control.connect_provider("m.Stock")
        self.assertEqual(result.action, "already_running")
        self.assertEqual(result.pid, 5678)
        popen.assert_not_called()

    def test_connect_does_not_duplicate_unmanaged_current_heartbeat(self):
        now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        with patch.object(feed_control, "read_provider_status", return_value={"connection": "CONNECTED", "updated_at_ist": now}), \
             patch.object(feed_control, "provider_pid", return_value=None), \
             patch.object(feed_control, "heartbeat_is_current", return_value=True), \
             patch.object(feed_control.subprocess, "Popen") as popen:
            result = feed_control.connect_provider("Angel One")
        self.assertEqual(result.action, "active_unmanaged")
        popen.assert_not_called()

    def test_connect_starts_with_new_process_group_and_writes_owner_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / "run_mstock_feed.py"
            runner.write_text("# test runner\n", encoding="utf-8")
            launch = root / "dashboard_launch.json"
            status = root / "feed_status.json"
            lock = root / "dashboard_start.lock"
            config = {
                "runner": runner, "status": status, "service_status": None,
                "launch_record": launch, "start_lock": lock, "pid_keys": ("runner_pid",),
            }
            with patch.dict(feed_control.FEEDS, {"m.Stock": config}), \
                 patch.object(feed_control, "read_provider_status", return_value={}), \
                 patch.object(feed_control, "provider_pid", return_value=None), \
                 patch.object(feed_control, "heartbeat_is_current", return_value=False), \
                 patch.object(feed_control.subprocess, "Popen", return_value=SimpleNamespace(pid=43210)) as popen:
                result = feed_control.connect_provider("m.Stock")
            self.assertEqual(result.action, "started")
            self.assertEqual(result.pid, 43210)
            popen.assert_called_once()
            record = json.loads(launch.read_text(encoding="utf-8"))
            self.assertEqual(record["pid"], 43210)
            self.assertEqual(record["control_channel"], "process_group_ctrl_break_v1")
            self.assertEqual(record["broker_order_placement"], "DISABLED")
            self.assertFalse(lock.exists())

    def test_connect_lock_prevents_parallel_duplicate_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / "dashboard_start.lock"
            lock.write_text("another process", encoding="utf-8")
            with patch.dict(feed_control.FEEDS["Angel One"], {"start_lock": lock}), \
                 patch.object(feed_control, "read_provider_status", return_value={}), \
                 patch.object(feed_control, "provider_pid", return_value=None), \
                 patch.object(feed_control, "heartbeat_is_current", return_value=False), \
                 patch.object(feed_control.subprocess, "Popen") as popen:
                result = feed_control.connect_provider("Angel One")
            self.assertEqual(result.action, "start_in_progress")
            popen.assert_not_called()

    def test_stop_already_stopped_is_idempotent(self):
        with patch.object(feed_control, "read_provider_status", return_value={}), \
             patch.object(feed_control, "provider_pid", return_value=None), \
             patch.object(feed_control, "heartbeat_is_current", return_value=False):
            result = feed_control.stop_provider("Angel One")
        self.assertEqual(result.action, "already_stopped")

    def test_legacy_stop_is_reported_without_terminating_process(self):
        with patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678}), \
             patch.object(feed_control, "provider_pid", return_value=5678), \
             patch.object(feed_control, "pid_is_running", return_value=True), \
             patch.object(feed_control, "dashboard_stop_supported", return_value=False), \
             patch.object(feed_control.os, "kill") as kill:
            result = feed_control.stop_provider("m.Stock")
        self.assertEqual(result.action, "legacy_unsupported")
        kill.assert_not_called()

    def test_stop_works_when_socket_is_disconnected(self):
        with patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678, "connection": "DISCONNECTED"}), \
             patch.object(feed_control, "provider_pid", return_value=5678), \
             patch.object(feed_control, "pid_is_running", return_value=True), \
             patch.object(feed_control, "dashboard_stop_supported", return_value=True), \
             patch.object(feed_control.os, "kill") as kill:
            result = feed_control.stop_provider("m.Stock")
        self.assertEqual(result.action, "stop_requested")
        kill.assert_called_once()

    def test_angel_stop_writes_pid_scoped_request(self):
        with tempfile.TemporaryDirectory() as directory:
            request_path = Path(directory) / "angelone_shared" / "dashboard_stop.request"
            config = dict(feed_control.FEEDS["Angel One"])
            config["launch_record"] = Path(directory) / "dashboard_launch.json"
            config["service_status"] = Path(directory) / "supervisor_status.json"
            with patch.dict(feed_control.FEEDS, {"Angel One": config}), \
                 patch.object(feed_control, "read_provider_status", return_value={"supervisor_pid": 4321}), \
                 patch.object(feed_control, "provider_pid", return_value=4321), \
                 patch.object(feed_control, "pid_is_running", return_value=True), \
                 patch.object(feed_control, "dashboard_stop_supported", return_value=True), \
                 patch.object(feed_control, "SHARED", Path(directory)):
                result = feed_control.stop_provider("Angel One")
            self.assertEqual(result.action, "stop_requested")
            request = json.loads(request_path.read_text(encoding="utf-8"))
            self.assertEqual(request["action"], "STOP")
            self.assertEqual(request["supervisor_pid"], 4321)


    def test_dashboard_provider_buttons_are_never_disabled_and_refresh_after_actions(self):
        source = Path(feed_control.__file__).read_text(encoding="utf-8")
        renderer = source.split("def render_provider_controls", 1)[1]
        self.assertIn('f"CONNECT {provider.upper()}"', renderer)
        self.assertIn('f"STOP {provider.upper()}"', renderer)
        self.assertNotIn("disabled=", renderer)
        self.assertGreaterEqual(renderer.count("st.rerun()"), 2)
        self.assertIn('if provider == "m.Stock":\\n                # CREATE_NEW_PROCESS_GROUP is ignored alongside CREATE_NEW_CONSOLE.', source)
        self.assertIn('flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)', source)


if __name__ == "__main__":
    unittest.main()
