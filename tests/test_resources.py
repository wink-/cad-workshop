import json
import plistlib
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from workshop import resources
from workshop.resources import MIB


class Resources(TestCase):
    def test_features_are_stable_and_allowlisted(self):
        from numpy._core import _multiarray_umath

        flags = {"AVX2": True, "AVX512F": False, "sensitive": True}
        with (
            patch.object(_multiarray_umath, "__cpu_features__", flags),
            patch.object(resources.platform, "machine", return_value="AMD64"),
            patch.object(resources, "_drive_type", side_effect=PermissionError),
        ):
            self.assertEqual(
                resources.features(),
                {
                    "architecture": "x86_64",
                    "instructions": ["AVX2"],
                    "drive_type": None,
                },
            )

    def test_mac_disk_class_for_checkout_volume(self):
        volume = SimpleNamespace(
            device="/dev/disk2s2", mountpoint=resources.ROOT.anchor
        )
        with (
            patch.object(resources.platform, "system", return_value="Darwin"),
            patch.object(resources.psutil, "disk_partitions", return_value=[volume]),
            patch.object(
                subprocess,
                "check_output",
                return_value=plistlib.dumps({"SolidState": True}),
            ) as query,
        ):
            self.assertEqual(resources.features()["drive_type"], "SSD")
        self.assertEqual(query.call_args.args[0][-1], volume.device)
        self.assertEqual(query.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_live_snapshot_does_not_replay_inventory_or_probe_writability(self):
        mem = SimpleNamespace(total=8192 * MIB, available=3000 * MIB, percent=63.4)
        with (
            patch.object(resources.platform, "system", return_value="Darwin"),
            patch.object(resources.psutil, "virtual_memory", return_value=mem),
            patch.object(resources.psutil, "cpu_percent", return_value=23.5) as cpu,
            patch.object(resources, "_free", side_effect=[9500, 4000]),
            patch("tempfile.gettempdir", side_effect=AssertionError("disk write")),
        ):
            current = resources.sample({"ram": {"available_mib": 100}})
        self.assertGreater(cpu.call_args.args[0], 0)
        self.assertEqual(
            current,
            {
                "cpu_percent": 23.5,
                "ram_total_mib": 8192,
                "ram_available_mib": 3000,
                "ram_used_percent": 63.4,
                "disk_free_mib": 9500,
                "temp_free_mib": 4000,
                "gpu_free_mib": None,
                "gpu_used_percent": None,
            },
        )

    def test_missing_providers_and_nonfinite_values_stay_unknown(self):
        with (
            patch.object(resources.platform, "system", return_value="Windows"),
            patch.object(resources.psutil, "virtual_memory", side_effect=OSError),
            patch.object(resources.psutil, "cpu_percent", return_value=float("nan")),
            patch.object(resources, "_free", side_effect=PermissionError),
            patch.object(resources.telemetry, "_pdh", side_effect=OSError),
        ):
            result = resources.sample()
        self.assertTrue(all(value is None for value in result.values()))
        json.dumps(result, allow_nan=False)

    def test_pdh_counts_busiest_engine_and_excludes_virtual_display(self):
        info = {
            "gpus": [
                {"model": "Test Virtual Display", "vram_mib": None},
                {"model": "GPU", "vram_mib": 8192},
            ]
        }
        engines = [
            ("pid_1_luid_example_eng_1_engtype_3D", 40),
            ("pid_2_luid_example_eng_1_engtype_3D", 15),
            ("pid_3_luid_example_eng_2_engtype_Video", 50),
            ("pid_4_luid_different_eng_1_engtype_3D", 5),
        ]
        memory = [("virtual", 0), ("graphics", 1024 * MIB + 1)]
        self.assertEqual(resources._windows_usage(info, memory, engines), (7167, 55))
        self.assertEqual(resources._windows_usage(None, memory, engines), (None, 55))

    def test_ambiguous_or_inconsistent_memory_cannot_supply_vram(self):
        gpu = {"vram_mib": 2048}
        for cards, amounts in [
            ([gpu, gpu], [1024, 0]),
            ([gpu, {}], [1024, 0]),
            ([gpu, {"model": "Virtual Display"}], [5, 6]),
            ([gpu], [3000]),
            ([gpu], []),
        ]:
            with self.subTest(cards=cards, amounts=amounts):
                result = resources._windows_usage(
                    {"gpus": cards}, [("adapter", v * MIB) for v in amounts], []
                )
                self.assertEqual(result, (None, None))

    def test_pdh_closes_query_when_second_read_fails(self):
        pdh = Mock()
        pdh.PdhOpenQueryW.return_value = 0
        pdh.PdhCollectQueryData.side_effect = [0, 1]
        with (
            patch.object(resources.telemetry, "_pdh", return_value=pdh),
            patch.object(resources.time, "sleep"),
        ):
            self.assertIsNone(resources._windows_gpu(None))
        pdh.PdhCloseQuery.assert_called_once()

    def test_linux_single_amd_device(self):
        fields = {
            "gpu_busy_percent": "25\n",
            "mem_info_vram_total": str(8 * 1024 * MIB),
            "mem_info_vram_used": str(2 * 1024 * MIB),
        }
        with (
            patch.object(
                Path, "glob", return_value=[Path("card1"), Path("card1-HDMI")]
            ),
            patch.object(Path, "read_text", lambda p: fields[p.name]),
            patch.object(resources.shutil, "which", return_value=None),
        ):
            self.assertEqual(resources._linux_gpu(), (6144, 25))

    def test_linux_multiple_nvidia_cards(self):
        executable = str(resources.ROOT / "test-command")
        with (
            patch.object(Path, "glob", return_value=[]),
            patch.object(resources.shutil, "which", return_value=executable),
            patch.object(
                subprocess, "check_output", return_value="5500, 12\n4000, 87\n"
            ) as query,
        ):
            self.assertEqual(resources._linux_gpu(), (None, 87))
        self.assertEqual(query.call_args.args[0][0], executable)
        self.assertEqual(query.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_linux_one_counter_on_hybrid_station(self):
        with (
            patch.object(resources.platform, "system", return_value="Linux"),
            patch.object(resources, "_linux_gpu", return_value=(1024, 67)),
        ):
            live = resources.sample({"gpus": [{}, {}]})
        self.assertIsNone(live["gpu_free_mib"])
        self.assertEqual(live["gpu_used_percent"], 67)

    def test_reject_relative_command(self):
        with (
            patch.object(resources.shutil, "which", return_value="nvidia-smi"),
            patch.object(subprocess, "check_output") as query,
        ):
            self.assertIsNone(resources._nvidia())
        query.assert_not_called()
