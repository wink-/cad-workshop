"""Stock probes must fail closed even if the process successfully saved a PNG."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import machine
from workshop.lab import devices, hardware, station, stock


def trace(device):
    selected = [] if device == "CPU" else ["Model"]
    identity = "CPU" if not selected else f"{device}_Model_0"
    result = {"selected": selected, "device": device, "samples": station.SAMPLES}
    log = "".join(
        f"STEP {view}_render\r\n"
        f"   | Path tracing on: Model ({device}) [{identity}]\r\n"
        f"   | Rendered {station.SAMPLES} samples in 0.19 seconds\r\n"
        for view in stock.VIEWS
    )
    return {view: result.copy() for view in stock.VIEWS}, log


class ProofTests(TestCase):
    def test_path_tracing_on_both_views(self):
        for device in stock.BACKENDS:
            with self.subTest(device=device):
                receipt, log = trace(device)
                self.assertTrue(stock.device_proof(receipt, device, log))
                for wrong in (
                    "Added device",
                    log.split("STEP warm")[0],
                    log + "falling back to CPU",
                    log + "STEP first_render\n",
                    log.replace("24 samples", "1 samples"),
                ):
                    self.assertFalse(stock.device_proof(receipt, device, wrong))

    def test_fallback_mixed_or_different_adapter(self):
        receipt, log = trace("HIP")
        for wrong in (
            log.replace("[HIP_Model_0]", "[CPU]", 1),
            log.replace("Model (", "Other (", 1),
            log.replace("_0]", "_1]", 1),
            log.replace("HIP_", "CUDA_"),
            log + "FALLBACK",
            log + "  | Path tracing on: CPU (CPU) [CPU]\n",
        ):
            self.assertFalse(stock.device_proof(receipt, "HIP", wrong))
        receipt["warm"]["device"] = "CPU"
        self.assertFalse(stock.device_proof(receipt, "HIP", log))

    def test_blender_5_optix_cuda_identifier_distinction(self):
        optix_receipt = {
            view: {"selected": ["Tesla T4"], "device": "OPTIX", "samples": station.SAMPLES}
            for view in stock.VIEWS
        }
        optix_log = "".join(
            f"STEP {view}_render\n"
            "   | Path tracing on: Tesla T4 (OptiX) [CUDA_Tesla T4_0000:00:04_OptiX]\n"
            f"   | Rendered {station.SAMPLES} samples in 0.14 seconds\n"
            for view in stock.VIEWS
        )
        self.assertTrue(stock.device_proof(optix_receipt, "OPTIX", optix_log))
        self.assertFalse(
            stock.device_proof(
                {k: {**v, "device": "CUDA"} for k, v in optix_receipt.items()},
                "CUDA",
                optix_log,
            )
        )
        self.assertFalse(
            stock.device_proof(
                {k: {"selected": [], "device": "CPU", "samples": station.SAMPLES} for k in stock.VIEWS},
                "CPU",
                optix_log,
            )
        )
        cuda_only_log = optix_log.replace(
            "(OptiX) [CUDA_Tesla T4_0000:00:04_OptiX]",
            "(CUDA) [CUDA_Tesla T4_0000:00:04]",
        )
        self.assertFalse(stock.device_proof(optix_receipt, "OPTIX", cuda_only_log))
        self.assertTrue(
            stock.device_proof(
                {k: {**v, "device": "CUDA"} for k, v in optix_receipt.items()},
                "CUDA",
                cuda_only_log,
            )
        )

    def test_telemetry_is_independent(self):
        sample = dict(samples=1, busy_pct=25, used_mib=1200, source="windows-pdh-pid")
        rows = {view + "_render": sample.copy() for view in stock.VIEWS}
        self.assertTrue(stock.telemetry_ok(rows))
        for change in (
            {"samples": 0},
            {"busy_pct": None},
            {"busy_pct": 0},
            {"busy_pct": 101},
            {"used_mib": 0},
            {"source": "system"},
        ):
            self.assertFalse(
                stock.telemetry_ok(rows | {"warm_render": sample | change})
            )

    def test_alternating_and_synthetic_only(self):
        order = list(devices.plan("HIP", 3))
        self.assertEqual(len(order), 24)
        self.assertEqual(order[0], ("enclosure", 1, "CPU"))
        self.assertEqual(order[2], ("workbench", 1, "HIP"))
        self.assertEqual(order[8], ("enclosure", 2, "HIP"))
        self.assertEqual(order[16], ("enclosure", 3, "CPU"))
        for backend in ("baku", "CPU", "VULKAN", "../trial"):
            with self.assertRaises(ValueError):
                list(devices.plan(backend, 3))
        with self.assertRaises(ValueError):
            devices.output(Path(__file__).parent / "evidence")

    def test_isolation(self):
        src, dest = Path("/synthetic"), Path("/output")
        for backend in ("HIP", "ONEAPI", "METAL"):
            with self.assertRaises(ValueError):
                station.box(src, dest, backend, "baku")
        cmd = station.box(src, dest, "HIP", "studio")
        for flag in (
            "--unshare-all",
            "--clearenv",
            "--factory-startup",
            "--disable-autoexec",
        ):
            self.assertIn(flag, cmd)
        self.assertNotIn("/baku", cmd)
        self.assertEqual(cmd[cmd.index(str(src)) - 1], "--ro-bind")


class SelectionTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory(prefix="render tests "))
        self.base = Path(tmp)
        self.enterContext(patch.object(machine, "SETTINGS", self.base / "machine.json"))
        self.exe = self.base / "blender"
        self.exe.write_bytes(b"test")
        self.enterContext(
            patch.object(hardware.apps, "locate", return_value=str(self.exe))
        )
        self.facts = dict(
            os="Windows",
            cpu={"model": "test"},
            ram={"available_mib": 1},
            gpus=[{"driver": "1"}],
        )
        self.enterContext(
            patch.object(hardware.inventory, "discover", return_value=self.facts)
        )
        self.tests = {
            "CPU": dict(ok=True, preview_ms=110, iteration_ms=60),
            "HIP": dict(ok=True, preview_ms=120, iteration_ms=30),
        }

    def save(self):
        machine.write_local(
            machine.render_settings(),
            dict(
                mode="auto",
                fingerprint=hardware.fingerprint(self.facts, self.exe),
                tests=self.tests,
                engines=["CYCLES"],
                devices={"HIP": ["Model"]},
            ),
        )

    def test_selection_is_measured_and_has_a_cpu_control(self):
        self.assertEqual(hardware.winner(self.tests), "HIP")
        for changes in (
            {"ok": False},
            {"ok": 1},
            {"iteration_ms": -1},
            {"iteration_ms": 50},
            {"preview_ms": None},
        ):
            self.assertEqual(
                hardware.winner(self.tests | {"HIP": self.tests["HIP"] | changes}),
                "CPU",
            )
        self.assertEqual(hardware.winner({"HIP": self.tests["HIP"]}), "CPU")
        self.assertEqual(hardware.winner({"BAKU": self.tests["HIP"]}), "CPU")

    def test_no_stale_or_manual_acceleration(self):
        hardware.preference("auto")
        self.assertEqual(hardware.status()["selected"], "CPU")
        self.save()
        self.facts["ram"]["available_mib"] += 12
        self.assertEqual(hardware.status()["selected"], "HIP")
        hardware.preference("CPU")
        self.assertEqual(hardware.status()["selected"], "CPU")
        hardware.preference("auto")
        self.assertEqual(hardware.status()["selected"], "HIP")
        self.facts["gpus"][0]["driver"] = "2"
        self.assertFalse(hardware.status()["current"])
        self.save()
        self.exe.write_bytes(b"replacement")
        self.assertEqual(hardware.status()["selected"], "CPU")
        machine.render_settings().write_text("invalid")
        self.assertFalse(hardware.status()["current"])
        self.assertFalse(machine.SETTINGS.exists())

    def test_failed_recheck_disables_saved_acceleration(self):
        self.save()
        with (
            patch.object(stock, "invoke", side_effect=ValueError("offline")),
            self.assertRaises(ValueError),
        ):
            hardware.probe(self.base / "evidence", True)
        self.assertEqual(hardware.status()["selected"], "CPU")

    def test_unsupported_vulkan_and_failed_render(self):
        with patch.object(hardware.platform, "system", return_value="Windows"):
            self.assertIsNone(hardware.vulkan_test(self.exe, self.base, ["CYCLES"]))
            with patch.object(stock, "invoke", side_effect=ValueError()):
                self.assertFalse(
                    hardware.vulkan_test(self.exe, self.base, ["BLENDER_EEVEE"])["ok"]
                )
