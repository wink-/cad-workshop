"""Tests for the passive capability adapter and status formatter."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from workshop import capabilities, core, machine, resources
from workshop.app import scad_runtime
from workshop.capabilities import adapt, station, store
from workshop.intelligence import keys, vault
from workshop.lab import inventory


def _snapshot_fixture(
    *,
    os_name="Linux",
    arch="x86_64",
    physical_cores=8,
    logical_cores=16,
    ram_total_mib=32768,
    gpus=None,
    software=None,
    local_models=None,
    store_state="current",
    reference=True,
    runtime=True,
    current=True,
    mode="auto",
    selected="CUDA",
    verified=None,
    vulkan_verified=False,
    probe_incomplete=False,
    tested_studies=None,
    render_failures=None,
    limitations=None,
):
    base_software = {
        "freecad": {"installed": False, "version": None},
        "blender": {"installed": False, "version": None},
        "prusaslicer": {"installed": False, "version": None},
        "librecad": {"installed": False, "version": None},
        "codex": {"installed": False, "version": None},
        "ollama": {"installed": False, "version": None},
        "git": {"installed": True, "version": None},
        "ccx": {"installed": False, "version": None},
        "gmsh": {"installed": False, "version": None},
        "kicad": {"installed": False, "version": None},
        "ngspice": {"installed": False, "version": None},
    }
    if software:
        base_software.update(software)
    return {
        "inventory": {
            "os": os_name,
            "architecture": arch,
            "cpu": {
                "model": "Synthetic CPU",
                "physical_cores": physical_cores,
                "logical_cores": logical_cores,
            },
            "ram_total_mib": ram_total_mib,
            "gpus": [] if gpus is None else gpus,
            "software": base_software,
            "local_models": {"manifests": None, "largest_weights_mib": None}
            if local_models is None
            else local_models,
        },
        "capabilities": {
            "store": store_state,
            "reference": reference,
            "runtime": runtime,
            "current": current,
            "mode": mode,
            "selected": selected,
            "verified": [] if verified is None else verified,
            "vulkan_verified": vulkan_verified,
            "probe_incomplete": probe_incomplete,
            "tested_studies": [] if tested_studies is None else tested_studies,
            "failed_studies": [],
            "render_failures": [] if render_failures is None else render_failures,
        },
        "benchmarks": {"items": []},
        "limitations": {
            "items": [
                "Baku remains restricted to the isolated synthetic lab. Use stock Blender for designs."
            ]
            if limitations is None
            else limitations
        },
    }


class CapabilitiesAdaptTests(TestCase):
    def test_public_exports_and_existing_surface_untouched(self):
        self.assertIs(capabilities.adapt, adapt)
        self.assertIs(capabilities.profile, adapt.profile)
        self.assertEqual(
            capabilities.ACTIONS,
            (
                "inventory",
                "capabilities",
                "resources",
                "recommend",
                "benchmarks",
                "limitations",
            ),
        )
        self.assertEqual(
            capabilities.TASKS,
            (
                "render",
                "preview",
                "build",
                "simulation",
                "manufacturing",
                "inference",
            ),
        )
        self.assertTrue(callable(capabilities.overview))
        self.assertTrue(callable(capabilities.read))
        self.assertTrue(callable(capabilities.portable))

    def test_full_linux_workstation_all_workflows_ready(self):
        snap = _snapshot_fixture(
            os_name="Linux",
            arch="x86_64",
            physical_cores=8,
            logical_cores=16,
            ram_total_mib=32768,
            gpus=[{"model": "Synthetic RTX 4080", "vram_mib": 16384, "driver": "550"}],
            software={
                "freecad": {"installed": True, "version": "26.3.0"},
                "blender": {"installed": True, "version": "5.1.0"},
                "prusaslicer": {"installed": True, "version": None},
                "librecad": {"installed": True, "version": None},
                "codex": {"installed": True, "version": None},
                "ollama": {"installed": True, "version": None},
                "git": {"installed": True, "version": None},
                "ccx": {"installed": True, "version": None},
                "gmsh": {"installed": True, "version": None},
                "kicad": {"installed": True, "version": "8.0.0"},
                "ngspice": {"installed": True, "version": "42"},
            },
            local_models={"manifests": 3, "largest_weights_mib": 4200},
            verified=["CPU", "CUDA"],
            vulkan_verified=True,
            tested_studies=["structural/native"],
        )
        live = {"ram_total_mib": 32768, "ram_available_mib": 24576}
        key_listing = {
            "store": "Linux Secret Service",
            "gemini_override": False,
            "providers": [
                {"provider": "openai", "name": "OpenAI", "saved": True},
                {"provider": "gemini", "name": "Google Gemini", "saved": False},
                {"provider": "openrouter", "name": "OpenRouter", "saved": False},
                {"provider": "anthropic", "name": "Anthropic", "saved": True},
            ],
        }
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value=live),
            patch.object(
                scad_runtime,
                "status",
                return_value={
                    "ready": True,
                    "detail": "OpenSCAD 2021.01 (isolated local compiler)",
                },
            ),
            patch.object(keys, "manage", return_value=key_listing) as manage_mock,
            patch("workshop.adapters.solidcraft.find_assembly_cli", return_value="detected"),
            patch("subprocess.run") as run_mock,
        ):
            data = adapt.profile(demo=False)

        manage_mock.assert_called_once_with("list")
        run_mock.assert_not_called()
        self.assertEqual(
            set(data), {"station", "summary_text", "workflows", "ai", "limits"}
        )
        self.assertEqual(
            data["station"],
            {
                "os": "Linux",
                "arch": "x86_64",
                "cpu_cores": 8,
                "logical_cores": 16,
                "ram_total_mib": 32768,
                "ram_available_mib": 24576,
                "gpus": [{"model": "Synthetic RTX 4080", "vram_mib": 16384}],
                "store_state": "current",
                "reference_ok": True,
                "runtime_ok": True,
            },
        )
        self.assertEqual(
            data["summary_text"],
            "Linux x86_64 · 8 cores · 32.0 GiB RAM · Core CAD ready",
        )
        self.assertEqual(
            data["ai"],
            {
                "demo": False,
                "store_name": "Linux Secret Service",
                "store_available": True,
                "saved_providers": ["openai", "anthropic"],
                "ollama_installed": True,
                "ollama_models": 3,
                "codex_installed": True,
            },
        )
        workflows = data["workflows"]
        self.assertEqual(
            [wf["id"] for wf in workflows], list(adapt.WORKFLOW_ORDER)
        )
        required_keys = {
            "id",
            "title",
            "status",
            "mode",
            "summary",
            "command",
            "optional_install",
        }
        for wf in workflows:
            self.assertEqual(set(wf), required_keys)
            self.assertEqual(wf["status"], "check" if wf["id"] == "assembly" else "ready", wf["id"])
        by_id = {wf["id"]: wf for wf in workflows}
        self.assertEqual(by_id["assembly"]["command"], "./cad example assembly")
        self.assertEqual(by_id["core_cad"]["mode"], "Built-in Python CAD")
        self.assertEqual(by_id["core_cad"]["command"], "./cad doctor")
        self.assertEqual(
            by_id["bim_architecture"]["mode"], "Core + FreeCAD 26.3 NativeIFC"
        )
        self.assertIn("16384 MiB VRAM", by_id["ai_agent"]["summary"])
        self.assertIn("Codex CLI detected", by_id["ai_agent"]["summary"])

    def test_macos_unified_memory_adapted_defaults(self):
        snap = _snapshot_fixture(
            os_name="Darwin",
            arch="arm64",
            physical_cores=12,
            logical_cores=12,
            ram_total_mib=65536,
            gpus=[{"model": "Apple M3 Max", "vram_mib": None}],
            store_state="missing",
            reference=False,
            runtime=False,
            current=False,
            selected="CPU",
        )
        key_listing = {
            "store": "macOS Keychain",
            "gemini_override": False,
            "providers": [
                {"provider": p, "name": p, "saved": False} for p in vault.PROVIDERS
            ],
        }
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(
                resources,
                "sample",
                return_value={"ram_total_mib": 65536, "ram_available_mib": 40000},
            ),
            patch.object(
                scad_runtime,
                "status",
                return_value={
                    "ready": False,
                    "detail": "Isolated OpenSCAD unavailable. See docs/scad-runtime.md.",
                },
            ),
            patch.object(keys, "manage", return_value=key_listing),
        ):
            data = adapt.profile()

        self.assertEqual(
            data["summary_text"],
            "macOS arm64 · 12 cores · 64.0 GiB RAM · Core CAD check needed",
        )
        by_id = {wf["id"]: wf for wf in data["workflows"]}
        self.assertEqual(by_id["core_cad"]["status"], "check")
        self.assertEqual(by_id["core_cad"]["command"], "./cad doctor")
        self.assertEqual(by_id["bim_architecture"]["status"], "adapted")
        self.assertEqual(by_id["bim_architecture"]["mode"], "Core DXF / PDF / IFC4")
        self.assertEqual(
            by_id["bim_architecture"]["optional_install"],
            "./cad apps bim --install",
        )
        self.assertEqual(by_id["simulation"]["status"], "adapted")
        self.assertEqual(
            by_id["simulation"]["mode"], "Core analytical screening"
        )
        self.assertEqual(by_id["rendering"]["status"], "optional")
        self.assertEqual(by_id["rendering"]["mode"], "Interactive 3D web preview")
        self.assertEqual(
            by_id["rendering"]["optional_install"], "./cad apps render --install"
        )
        self.assertEqual(by_id["manufacturing"]["status"], "adapted")
        self.assertEqual(
            by_id["manufacturing"]["mode"], "Verified STEP / 3MF / DXF / ZIP packages"
        )
        self.assertEqual(
            by_id["manufacturing"]["optional_install"], "./cad apps print --install"
        )
        self.assertEqual(by_id["enclosure_editing"]["status"], "adapted")
        self.assertEqual(
            by_id["enclosure_editing"]["mode"], "Mesh inspection & STL assemblies"
        )
        self.assertEqual(by_id["electronics"]["status"], "adapted")
        self.assertEqual(
            by_id["electronics"]["optional_install"], "./cad apps electronics --install"
        )
        self.assertEqual(by_id["ai_agent"]["status"], "adapted")
        self.assertIn("Unified memory", by_id["ai_agent"]["summary"])

    def test_windows_cpu_only_wrong_freecad_pin_and_unverified_blender(self):
        snap = _snapshot_fixture(
            os_name="Windows",
            arch="x86_64",
            physical_cores=4,
            logical_cores=8,
            ram_total_mib=16384,
            gpus=[],
            software={
                "freecad": {"installed": True, "version": "1.0.0"},
                "blender": {"installed": True, "version": "5.1.0"},
                "ollama": {"installed": True, "version": None},
                "codex": {"installed": True, "version": None},
            },
            local_models={"manifests": 0, "largest_weights_mib": None},
            current=False,
            verified=[],
            vulkan_verified=False,
            probe_incomplete=True,
        )
        key_listing = {
            "store": "Windows Credential Manager",
            "gemini_override": False,
            "providers": [],
        }
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value={"ram_available_mib": 8192}),
            patch.object(
                scad_runtime, "status", side_effect=RuntimeError("no wsl")
            ),
            patch.object(keys, "manage", return_value=key_listing),
        ):
            data = adapt.profile()

        by_id = {wf["id"]: wf for wf in data["workflows"]}
        self.assertEqual(by_id["bim_architecture"]["status"], "adapted")
        self.assertIn("1.0.0", by_id["bim_architecture"]["summary"])
        self.assertEqual(by_id["rendering"]["status"], "check")
        self.assertEqual(
            by_id["rendering"]["command"], "./cad hardware-probe --save"
        )
        self.assertIn("did not finish", by_id["rendering"]["summary"])
        self.assertEqual(by_id["enclosure_editing"]["status"], "adapted")
        # Ollama with 0 manifests and Codex alone stays adapted (requires keys or local models).
        self.assertEqual(by_id["ai_agent"]["status"], "adapted")
        self.assertIn("CPU-only", by_id["ai_agent"]["summary"])
        self.assertIn("Codex CLI detected", by_id["ai_agent"]["summary"])

    def test_vulkan_only_blender_and_vram_spill_advice(self):
        snap = _snapshot_fixture(
            gpus=[{"model": "Synthetic Card", "vram_mib": 4096}],
            software={
                "blender": {"installed": True, "version": "5.1.0"},
                "ollama": {"installed": True, "version": None},
            },
            local_models={"manifests": 2, "largest_weights_mib": 8500},
            current=True,
            verified=[],
            vulkan_verified=True,
        )
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value={}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(keys, "manage", side_effect=vault.Unavailable("locked")),
        ):
            data = adapt.profile()

        by_id = {wf["id"]: wf for wf in data["workflows"]}
        self.assertEqual(by_id["rendering"]["status"], "ready")
        self.assertIn("Vulkan", by_id["rendering"]["mode"])
        self.assertEqual(by_id["ai_agent"]["status"], "ready")
        self.assertIn("exceeds VRAM", by_id["ai_agent"]["summary"])
        self.assertFalse(data["ai"]["store_available"])
        self.assertEqual(data["ai"]["saved_providers"], [])

    def test_vault_unavailable_and_demo_skips_vault(self):
        snap = _snapshot_fixture()
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value={}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(
                keys, "manage", side_effect=vault.Unavailable("Secret service locked")
            ) as manage_mock,
            patch.object(vault, "get", side_effect=AssertionError("must not read")),
        ):
            non_demo = adapt.profile(demo=False)
            manage_mock.assert_called_once_with("list")
            self.assertFalse(non_demo["ai"]["demo"])
            self.assertFalse(non_demo["ai"]["store_available"])
            self.assertEqual(non_demo["ai"]["saved_providers"], [])
            self.assertTrue(
                any("unavailable" in item.lower() for item in non_demo["limits"])
            )

        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value={}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(keys, "manage") as demo_manage_mock,
            patch.object(vault, "get") as demo_vault_get,
        ):
            demo_data = adapt.profile(demo=True)

        demo_manage_mock.assert_not_called()
        demo_vault_get.assert_not_called()
        self.assertTrue(demo_data["ai"]["demo"])
        self.assertFalse(demo_data["ai"]["store_available"])
        self.assertEqual(demo_data["ai"]["saved_providers"], [])
        self.assertTrue(
            any("demo mode" in item.lower() for item in demo_data["limits"])
        )

    def test_missing_metrics_and_unavailable_snapshot_fallback(self):
        with (
            patch.object(capabilities, "_snapshot", side_effect=OSError("bad store")),
            patch.object(resources, "sample", side_effect=ValueError("no psutil")),
            patch.object(scad_runtime, "status", side_effect=OSError("no scad")),
            patch.object(keys, "manage", side_effect=OSError("no vault")),
        ):
            data = adapt.profile()

        self.assertEqual(data["station"]["store_state"], "unavailable")
        self.assertIsNone(data["station"]["os"])
        self.assertIsNone(data["station"]["ram_total_mib"])
        self.assertEqual(
            data["summary_text"], "Unknown station · Core CAD check needed"
        )
        self.assertNotIn("None", data["summary_text"])
        self.assertEqual(len(data["workflows"]), len(adapt.WORKFLOW_ORDER))

    def test_zero_local_paths_or_secrets_in_profile_and_real_temp_store(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "synthetic-tool"
            exe.write_bytes(b"synthetic")
            store_file = root / ".cad/capabilities.sqlite3"
            store_file.parent.mkdir(parents=True)
            store_file.write_bytes(b"corrupt local sqlite file")

            secret_token = "sk-" + "proj-" + "SyntheticSecretToken999999"
            gh_token = "gh" + "p_" + "SyntheticGitHubToken1234567890"
            private_email = "synthetic.engineer" + "@" + "example.org"
            posix_home = "/" + "home" + "/synthetic-user/private/box"
            mac_home = "/" + "Users" + "/synthetic-user/Documents/secret"
            win_home = "C:" + "\\Users\\synthetic-user\\AppData\\Local"

            fake_info = {
                "os": "Linux",
                "cpu": {"model": "Synthetic CPU", "physical_cores": 4, "logical_cores": 8},
                "ram": {"total_mib": 16384, "available_mib": 8000},
                "gpus": [
                    {
                        "model": f"Synthetic GPU at {posix_home}",
                        "vram_mib": 8192,
                        "driver": "1.0",
                    }
                ],
                "vulkan": {"devices": []},
            }
            fake_programs = {
                "freecad": str(exe),
                "blender": str(exe),
                "prusaslicer": None,
                "librecad": None,
                "codex": None,
                "ollama": None,
                "git": str(exe),
                "ccx": None,
                "gmsh": None,
            }
            with (
                patch.object(machine, "SETTINGS", root / ".cad/machine.json"),
                patch.object(inventory, "discover", return_value=fake_info),
                patch.object(station, "programs", return_value=fake_programs),
                patch.object(
                    station,
                    "local_models",
                    return_value={"manifests": None, "largest_weights_mib": None},
                ),
                patch.object(resources, "sample", return_value={"ram_available_mib": 8000}),
                patch.object(
                    scad_runtime,
                    "status",
                    return_value={
                        "ready": False,
                        "detail": f"Missing bundle in {mac_home} ({secret_token})",
                    },
                ),
                patch.object(
                    keys,
                    "manage",
                    return_value={
                        "store": f"Secret store {win_home}",
                        "providers": [{"provider": "openai", "saved": True}],
                    },
                ),
                patch.object(
                    capabilities.advice,
                    "limitations",
                    return_value={
                        "items": [
                            f"Check {posix_home} or email {private_email} with {gh_token}",
                            f"Windows ref {win_home}",
                        ]
                    },
                ),
            ):
                data = adapt.profile()

        serialized = json.dumps(data)
        for forbidden in (
            str(root),
            str(core.ROOT),
            str(Path.home()),
            posix_home,
            mac_home,
            win_home,
            secret_token,
            gh_token,
            private_email,
        ):
            self.assertNotIn(forbidden, serialized)
        privacy.verify_text(serialized.encode("utf-8"))
        self.assertEqual(data["station"]["store_state"], "unavailable")

    def test_format_status_clean_scannable_and_path_free(self):
        snap = _snapshot_fixture(
            gpus=[{"model": "Synthetic Card", "vram_mib": 8192}],
            software={
                "freecad": {"installed": True, "version": "26.3.0"},
                "blender": {"installed": True, "version": "5.1.0"},
                "ollama": {"installed": True, "version": None},
            },
            local_models={"manifests": 1, "largest_weights_mib": 2048},
            verified=["CPU"],
        )
        with (
            patch.object(capabilities, "_snapshot", return_value=snap),
            patch.object(resources, "sample", return_value={"ram_available_mib": 16384}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(
                keys,
                "manage",
                return_value={
                    "store": "Linux Secret Service",
                    "providers": [{"provider": "gemini", "saved": True}],
                },
            ),
        ):
            data = adapt.profile()

        private_ws = "/" + "home" + "/synthetic-user/cad-workshop-personal"
        rendered = adapt.format_status(
            data,
            {"ok": True, "mode": "selected", "path": private_ws},
            4,
            14,
        )
        self.assertIn("CAD Workshop Status", rendered)
        self.assertIn("selected · 4 projects · 14 skills", rendered)
        self.assertIn("Workflows:", rendered)
        self.assertIn("[READY   ]", rendered)
        self.assertIn("[ADAPTED ]", rendered)
        self.assertIn("AI & Credentials:", rendered)
        self.assertIn("gemini", rendered)
        self.assertIn("Limits:", rendered)
        self.assertNotIn(private_ws, rendered)
        privacy.verify_text(rendered.encode("utf-8"))

        minimal = adapt.format_status({}, None, None, None)
        self.assertIn("CAD Workshop Status", minimal)
        self.assertIn("0 projects · 0 skills", minimal)

    def test_electronics_partial_and_ready_detection(self):
        partial_snap = _snapshot_fixture(
            software={"kicad": {"installed": True, "version": "8.0.1"}},
        )
        ready_snap = _snapshot_fixture(
            software={
                "kicad": {"installed": True, "version": "8.0.1"},
                "ngspice": {"installed": True, "version": "42"},
            },
        )
        key_listing = {"store": "Linux Secret Service", "providers": []}
        with (
            patch.object(capabilities, "_snapshot", return_value=partial_snap),
            patch.object(resources, "sample", return_value={"ram_available_mib": 8192}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(keys, "manage", return_value=key_listing),
        ):
            partial = adapt.profile()
        by_id = {wf["id"]: wf for wf in partial["workflows"]}
        self.assertEqual(by_id["electronics"]["status"], "adapted")
        self.assertIn("KiCad CLI detected", by_id["electronics"]["summary"])
        self.assertEqual(
            by_id["electronics"]["optional_install"], "./cad apps electronics --install"
        )

        with (
            patch.object(capabilities, "_snapshot", return_value=ready_snap),
            patch.object(resources, "sample", return_value={"ram_available_mib": 8192}),
            patch.object(scad_runtime, "status", return_value={"ready": False}),
            patch.object(keys, "manage", return_value=key_listing),
        ):
            ready = adapt.profile()
        by_id_ready = {wf["id"]: wf for wf in ready["workflows"]}
        self.assertEqual(by_id_ready["electronics"]["status"], "ready")
        self.assertIsNone(by_id_ready["electronics"]["optional_install"])
        self.assertEqual(by_id_ready["electronics"]["command"], "./cad example electronics")
