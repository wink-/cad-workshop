import json
import subprocess
from unittest import TestCase
from unittest.mock import patch

from workshop.lab import inventory


VULKAN = """Vulkan Instance Version: 1.3.250
Devices:
GPU0:
    apiVersion = 1.3.240
    driverVersion = 1.2.3
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = Test GPU
    driverUUID = sensitive
GPU1:
    apiVersion = 1.2.240
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    deviceName = Software
    deviceUUID = sensitive
"""


class HardwareInventory(TestCase):
    def test_windows_multiple_adapters_and_64_bit_vram(self):
        facts = {
            "model": " Example CPU ",
            "cores": 12,
            "logical": 24,
            "total": 16 * 1024**2,
            "available": 2048 * 1024,
            "gpus": [
                {"model": "Virtual Display", "bytes": None},
                {
                    "model": "Test GPU",
                    "driver": "2.3.4",
                    "bytes": 12 * 1024**3,
                    "serial": "sensitive",
                },
            ],
        }
        with (
            patch.object(inventory.platform, "system", return_value="Windows"),
            patch.object(inventory, "_run", side_effect=[json.dumps(facts), VULKAN]),
        ):
            report = inventory.discover()
        self.assertEqual(report["cpu"]["model"], "Example CPU")
        self.assertEqual(report["cpu"]["physical_cores"], 12)
        self.assertEqual(report["cpu"]["logical_cores"], 24)
        self.assertEqual(report["ram"], {"total_mib": 16384, "available_mib": 2048})
        self.assertIsNone(report["gpus"][0]["vram_mib"])
        self.assertEqual(report["gpus"][1]["vram_mib"], 12288)
        self.assertEqual(report["gpus"][1]["driver"], "2.3.4")
        self.assertNotIn("sensitive", json.dumps(report))

    def test_linux_sockets_and_gpu_bus_matching(self):
        paths = {
            "/proc/cpuinfo": (
                "model name: CPU\nphysical id: 0\ncore id: 0\n\n"
                "physical id: 0\ncore id: 0\n\nphysical id: 1\ncore id: 0"
            ),
            "/proc/meminfo": "MemTotal: 2048000 kB\nMemAvailable: 102400 kB",
            "/sys/bus/pci/devices/0000:01:00.0/mem_info_vram_total": str(8 * 1024**3),
        }
        pci = (
            "Slot:\t0000:01:00.0\nClass:\tVGA compatible controller\n"
            "Device:\tAMD\nDriver:\tamdgpu\n\n"
            "Slot:\t0000:02:00.0\nClass:\t3D controller\nDevice:\tNVIDIA\n\n"
            "Slot:\t0000:03:00.0\nClass:\tAudio device\nDevice:\tAudio"
        )
        nvidia = "00000000:02:00.0, NVIDIA Example, 16384, 555.1"
        with (
            patch.object(inventory.platform, "system", return_value="Linux"),
            patch.object(inventory, "_read", side_effect=lambda p: paths.get(p, "")),
            patch.object(inventory, "_run", side_effect=[pci, nvidia, ""]),
        ):
            report = inventory.discover()
        self.assertEqual(report["cpu"]["physical_cores"], 2)
        self.assertEqual(report["ram"], {"total_mib": 2000, "available_mib": 100})
        self.assertEqual(len(report["gpus"]), 2)
        self.assertEqual(report["gpus"][0]["vram_mib"], 8192)
        self.assertEqual(report["gpus"][1]["driver"], "555.1")
        self.assertNotIn("02:00", json.dumps(report))
        self.assertIsNone(report["vulkan"]["available"])

    def test_mac_unified_and_dedicated_memory(self):
        cpu = (
            "machdep.cpu.brand_string: Example\n"
            "hw.physicalcpu: 10\nhw.memsize: 17179869184"
        )
        vm = (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free: 65536.\nPages inactive: 65536."
        )
        displays = {
            "SPDisplaysDataType": [
                {"sppci_model": "Integrated", "spdisplays_vram_shared": "16 GB"},
                {"_name": "Discrete", "spdisplays_vram": "8 GB"},
            ]
        }
        with (
            patch.object(inventory.platform, "system", return_value="Darwin"),
            patch.object(
                inventory, "_run", side_effect=[cpu, vm, json.dumps(displays), ""]
            ),
        ):
            report = inventory.discover()
        self.assertEqual(report["cpu"]["physical_cores"], 10)
        self.assertEqual(report["ram"]["available_mib"], 2048)
        self.assertTrue(report["ram"]["available_estimate"])
        self.assertIsNone(report["gpus"][0]["vram_mib"])
        self.assertEqual(report["gpus"][1]["vram_mib"], 8192)

    def test_vulkan_fallback_excludes_software_from_gpu_list(self):
        with (
            patch.object(inventory.platform, "system", return_value="Windows"),
            patch.object(inventory, "_run", side_effect=["bad json", VULKAN]),
        ):
            report = inventory.discover()
        self.assertEqual(len(report["gpus"]), 1)
        self.assertEqual(report["gpus"][0]["model"], "Test GPU")
        self.assertTrue(report["vulkan"]["available"])
        self.assertEqual(report["vulkan"]["version"], "1.3.250")
        self.assertEqual(len(report["vulkan"]["devices"]), 2)
        self.assertNotIn("sensitive", json.dumps(report))

    def test_missing_and_stalled_commands_are_unknown(self):
        with (
            patch.object(inventory.platform, "system", return_value="Windows"),
            patch.object(
                inventory.subprocess,
                "run",
                side_effect=[OSError(), subprocess.TimeoutExpired("vulkaninfo", 12)],
            ),
        ):
            report = inventory.discover()
        self.assertEqual(report["gpus"], [])
        self.assertIsNone(report["ram"]["available_mib"])
        self.assertIsNone(report["cpu"]["model"])
        self.assertIsNone(report["vulkan"]["available"])
