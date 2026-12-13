"""Station discovery inspects metadata without invoking a CAD or model process."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import capabilities, machine
from workshop.capabilities import station
from workshop.lab import hardware, inventory


class DiscoveryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.object(os, "environ", {"OLLAMA_MODELS": str(self.root)})
        )
        self.enterContext(
            patch.object(machine, "SETTINGS", self.root / ".cad/machine.json")
        )

    def test_private_model_metadata(self):
        manifest = self.root / "manifests/registry/local/private-model/latest"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(
            json.dumps(
                {
                    "layers": [
                        {
                            "mediaType": "application/vnd.ollama.image.model",
                            "size": 2**20 + 1,
                        },
                        {
                            "mediaType": "application/vnd.ollama.image.template",
                            "size": 512,
                        },
                    ]
                }
            )
        )
        with patch("subprocess.run") as run:
            self.assertEqual(
                station.local_models(), {"manifests": 1, "largest_weights_mib": 2}
            )
            self.assertEqual(
                station.local_models(names=True)["models"],
                [{"tag": "private-model:latest", "weights_mib": 2}],
            )
            manifest.write_text("invalid")
            self.assertIsNone(station.local_models()["manifests"])
            run.assert_not_called()

    def test_resolve_bundled_solvers_and_respect_overrides(self):
        os.environ["CAD_CCX"] = sys.executable
        os.environ["CAD_ENERGYPLUS"] = "unexpected relative path"
        with (
            patch.object(
                station.apps,
                "locate",
                side_effect=lambda name: sys.executable if name == "freecad" else None,
            ),
            patch.object(
                station.tools, "bundled", return_value=[sys.executable]
            ) as bundled,
            patch("subprocess.run") as run,
        ):
            found = station.programs()
            bundled.assert_called_once_with(sys.executable, "gmsh")
            self.assertEqual(found["ccx"], sys.executable)
            self.assertEqual(found["gmsh"], sys.executable)
            self.assertIsNone(found["energyplus"])
            run.assert_not_called()

    def test_incomplete_probe_cannot_revive_old_success(self):
        exe = self.root / "app"
        exe.write_bytes(b"fake")
        info = {
            "os": "test",
            "cpu": {},
            "gpus": [],
            "ram": {"total_mib": 1},
            "vulkan": {},
        }
        programs = {"blender": str(exe), "freecad": None, "prusaslicer": None}
        machine.write_local(
            machine.render_settings(),
            {
                "mode": "auto",
                "fingerprint": hardware.fingerprint(info, exe),
                "tests": {
                    name: {"ok": True, "iteration_ms": n, "preview_ms": n}
                    for name, n in (("CPU", 20), ("HIP", 10))
                },
                "devices": {"HIP": ["fake"]},
                "engines": ["CYCLES"],
            },
        )
        with (
            patch.object(inventory, "discover", return_value=info),
            patch.object(station, "programs", return_value=programs),
            patch.object(hardware.devices, "executable", return_value=exe),
            patch.object(
                hardware.stock, "invoke", side_effect=ValueError("interrupted")
            ),
        ):
            self.assertEqual(capabilities.read("capabilities")["selected"], "HIP")
            with self.assertRaises(ValueError):
                hardware.probe(self.root / "trial", True)
            hardware.preference("auto")
            state = capabilities.read("capabilities")
            self.assertTrue(state["probe_incomplete"])
            self.assertEqual(state["selected"], "CPU")
            self.assertFalse(state["verified"])

    def test_no_diagnostic_from_client_directory(self):
        with (
            patch.object(inventory.shutil, "which", return_value="relative-name"),
            patch("subprocess.run") as run,
        ):
            self.assertEqual(inventory._run("vulkaninfo", "--summary"), "")
            run.assert_not_called()
