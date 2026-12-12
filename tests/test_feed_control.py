from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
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


    def test_legacy_angel_one_supervisor_is_not_dashboard_stoppable(self):
        with tempfile.TemporaryDirectory() as directory:
            service_path = Path(directory) / "supervisor_status.json"
            service_path.write_text(json.dumps({"state": "RUNNING", "supervisor_pid": 1234}), encoding="utf-8")
            with patch.dict(feed_control.FEEDS["Angel One"], {"service_status": service_path, "launch_record": None}):
                self.assertFalse(feed_control.dashboard_stop_supported("Angel One"))
                with patch.object(feed_control, "read_provider_status", return_value={"supervisor_pid": 1234}), \
                     patch.object(feed_control, "provider_pid", return_value=1234), \
                     patch.object(feed_control, "pid_is_running", return_value=True):
                    with self.assertRaisesRegex(RuntimeError, "not owned by the dashboard"):
                        feed_control.stop_provider("Angel One")

    def test_new_angel_one_supervisor_advertises_dashboard_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            service_path = Path(directory) / "supervisor_status.json"
            service_path.write_text(json.dumps({
                "state": "RUNNING",
                "supervisor_pid": 1234,
                "control_channel": "dashboard_stop_file_v1",
            }), encoding="utf-8")
            with patch.dict(feed_control.FEEDS["Angel One"], {"service_status": service_path}):
                self.assertTrue(feed_control.dashboard_stop_supported("Angel One"))

    def test_mstock_dashboard_stop_requires_owned_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            launch_path = Path(directory) / "dashboard_launch.json"
            launch_path.write_text(json.dumps({
                "pid": 5678,
                "control_channel": "process_group_ctrl_break_v1",
            }), encoding="utf-8")
            with patch.dict(feed_control.FEEDS["m.Stock"], {"launch_record": launch_path}), \
                 patch.object(feed_control, "pid_is_running", return_value=True), \
                 patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678}):
                self.assertTrue(feed_control.dashboard_stop_supported("m.Stock"))

    def test_mstock_legacy_pid_is_not_dashboard_stoppable(self):
        with tempfile.TemporaryDirectory() as directory:
            launch_path = Path(directory) / "dashboard_launch.json"
            with patch.dict(feed_control.FEEDS["m.Stock"], {"launch_record": launch_path}), \
                 patch.object(feed_control, "pid_is_running", return_value=True), \
                 patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678}):
                self.assertFalse(feed_control.dashboard_stop_supported("m.Stock"))

    def test_stop_mstock_sends_graceful_break_to_its_process_group(self):
        with patch.object(feed_control, "read_provider_status", return_value={"runner_pid": 5678}), \
             patch.object(feed_control, "dashboard_stop_supported", return_value=True), \
             patch.object(feed_control, "pid_is_running", return_value=True), \
             patch.object(feed_control.os, "kill") as kill:
            self.assertEqual(feed_control.stop_provider("m.Stock"), 5678)
            kill.assert_called_once_with(5678, feed_control.signal.CTRL_BREAK_EVENT if os_name_is_windows() else feed_control.signal.SIGINT)

    def test_angel_stop_writes_pid_scoped_request(self):
        with tempfile.TemporaryDirectory() as directory:
            request_path = Path(directory) / "angelone_shared" / "dashboard_stop.request"
            with patch.object(feed_control, "read_provider_status", return_value={"supervisor_pid": 4321}), \
                 patch.object(feed_control, "provider_pid", return_value=4321), \
                 patch.object(feed_control, "pid_is_running", return_value=True), \
                 patch.object(feed_control, "dashboard_stop_supported", return_value=True), \
                 patch.object(feed_control, "SHARED", Path(directory)):
                self.assertEqual(feed_control.stop_provider("Angel One"), 4321)
            request = json.loads(request_path.read_text(encoding="utf-8"))
            self.assertEqual(request["action"], "STOP")
            self.assertEqual(request["supervisor_pid"], 4321)


def os_name_is_windows() -> bool:
    import os
    return os.name == "nt"


if __name__ == "__main__":
    unittest.main()
