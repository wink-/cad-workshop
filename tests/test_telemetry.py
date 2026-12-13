from unittest import TestCase
from unittest.mock import MagicMock, patch

from workshop.lab import telemetry


class TelemetryTests(TestCase):
    def test_only_pid_compute_and_3d_engines(self):
        item = telemetry._Item
        records = [
            item("pid_42_gpu_engtype_3D", 1, 10),
            item("pid_42_gpu_engtype_High Priority Compute", 0, 50),
            item("pid_42_gpu_engtype_Video Decode 1", 0, 95),
            item("pid_42_gpu_engtype_Copy", 0, 85),
            item("pid_420_gpu_engtype_Compute 0", 1, 100),
            item("pid_42_gpu_engtype_Compute 1", 2, 80),
            item("pid_42_gpu_engtype_Compute 2", 1, float("inf")),
        ]
        self.assertEqual(telemetry._peak(records, 42, True), 50)
        self.assertIsNone(telemetry._peak(records, 4, True))
        self.assertIsNone(telemetry._peak(records[2:], 42, True))
        self.assertEqual(
            telemetry._peak([item("pid_42_gpu", 0, 2**31)], 42, False), 2048
        )

    def test_close_pdh_query_on_failure(self):
        pdh = MagicMock()
        pdh.PdhOpenQueryW.return_value = 0
        pdh.PdhAddEnglishCounterW.side_effect = OSError()
        with (
            patch.object(telemetry, "_pdh", return_value=pdh),
            self.assertRaises(OSError),
        ):
            telemetry._windows(42, self.fail)
        pdh.PdhCloseQuery.assert_called_once()

    def test_only_intervals_fully_within_view(self):
        monitor = telemetry.Monitor(42)
        monitor._rows = [
            (5, 11, 99, 110),
            (12, 20, 40, 60),
            (20, 30, 0, 80),
            (30, 40, None, 0),
        ]
        row = monitor.summary(10, 30)
        self.assertEqual(
            (row["samples"], row["busy_pct"], row["used_mib"]), (2, 40, 80)
        )
        self.assertEqual(monitor.summary(20, 30)["busy_pct"], 0)
        self.assertEqual(monitor.summary(21, 30)["samples"], 0)
        self.assertIsNone(monitor.summary(30, 40)["busy_pct"])
        self.assertIsNone(monitor.summary(41, 50)["used_mib"])

    def test_unavailable_counters_leave_no_worker_and_no_data(self):
        with (
            patch.object(telemetry.sys, "platform", "win32"),
            patch.object(telemetry, "_windows", side_effect=OSError()),
            telemetry.Monitor(42) as monitor,
        ):
            pass
        self.assertFalse(monitor._worker.is_alive())
        self.assertEqual(monitor.summary(0, 100)["samples"], 0)

    def test_rate_counters_need_fresh_baseline_after_failure(self):
        monitor = telemetry.Monitor(42)
        monitor._stop = MagicMock()
        monitor._stop.is_set.side_effect = [False] * 4 + [True]
        sample = MagicMock(side_effect=[(90, 20), None, (80, 20), (15, 20)])
        with patch.object(telemetry.time, "perf_counter_ns", side_effect=range(8)):
            monitor._poll(sample)
        self.assertEqual(monitor._rows, [(4, 7, 15, 20)])

    def test_drm_resident_memory_and_engine_deltas(self):
        def clients(ns):
            return {
                ("device", "client"): {
                    "engine-capacity-compute": "2",
                    "engine-compute": f"{ns} ns",
                    "engine-video": f"{ns * 2} ns",
                    "memory-vram": "32768 KiB",
                    "resident-vram": "32 MiB",
                }
            }

        def poll(sample):
            self.assertEqual(sample(), (None, 32))
            self.assertEqual(sample(), (50, 32))
            self.assertEqual(sample(), (None, 32))
            self.assertEqual(sample(), (10, 32))
            self.assertEqual(sample(), (None, None))

        with (
            patch.object(
                telemetry.time, "perf_counter_ns", side_effect=range(0, 600, 100)
            ),
            patch.object(
                telemetry,
                "_clients",
                side_effect=[clients(10), clients(110), clients(5), clients(130), {}],
            ),
        ):
            telemetry._linux(42, poll)
