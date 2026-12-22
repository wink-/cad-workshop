"""Tests for hardware- and goal-aware station onboarding (`cad setup`)."""

from __future__ import annotations

import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from workshop import __main__, apps, capabilities, core, machine, onboarding, resources, workspace


def _cap_profile(
    *,
    os_name: str = "Linux",
    arch: str = "x86_64",
    cpu_cores: int = 8,
    ram_total_mib: int = 32768,
    gpus: list[dict] | None = None,
    reference_ok: bool = True,
    runtime_ok: bool = True,
) -> dict:
    return {
        "station": {
            "os": os_name,
            "arch": arch,
            "cpu_cores": cpu_cores,
            "logical_cores": cpu_cores * 2,
            "ram_total_mib": ram_total_mib,
            "ram_available_mib": ram_total_mib // 2,
            "gpus": [] if gpus is None else gpus,
            "store_state": "current",
            "reference_ok": reference_ok,
            "runtime_ok": runtime_ok,
        },
        "summary_text": f"{os_name} {arch}",
        "workflows": [],
        "ai": {"store_name": "Test", "store_available": False, "saved_providers": []},
        "limits": [],
    }


def _pkg_mgrs(*, ready: bool = True, primary: str | None = "apt-get") -> dict:
    return {
        "winget": primary == "winget",
        "brew": primary == "brew",
        "apt_get": primary == "apt-get",
        "dnf": False,
        "pacman": False,
        "sudo": primary == "apt-get",
        "npm": False,
        "ready": ready,
        "primary": primary,
    }


class OnboardingTests(TestCase):
    def test_apps_command_for_non_interactive_flags(self):
        win_cmd = apps.command_for(apps.APPS["prusaslicer"], "Windows")
        self.assertEqual(win_cmd[0], "winget")
        self.assertIn("--accept-source-agreements", win_cmd)
        self.assertIn("--accept-package-agreements", win_cmd)

        linux_cmd = apps.command_for(
            apps.APPS["prusaslicer"], "Linux", manager="apt-get"
        )
        self.assertEqual(linux_cmd[0], "sudo")
        self.assertEqual(linux_cmd[:4], ["sudo", "apt-get", "install", "-y"])

        pacman_cmd = apps.command_for(
            apps.APPS["prusaslicer"], "Linux", manager="pacman"
        )
        self.assertEqual(
            pacman_cmd,
            ["sudo", "pacman", "-S", "--needed", "--noconfirm", "prusa-slicer"],
        )

        with self.assertRaises(ValueError):
            apps.command_for({"commands": ["x"]}, "Linux", manager="apt-get")
        with self.assertRaises(ValueError):
            apps.command_for({"commands": ["x"]}, "Linux", manager="pacman")

    def test_detect_package_managers_linux_pacman(self):
        def fake_which(name: str) -> str | None:
            return {"pacman": "/usr/bin/pacman", "sudo": "/usr/bin/sudo"}.get(name)

        with patch.object(onboarding.shutil, "which", side_effect=fake_which):
            res = onboarding.detect_package_managers("Linux")
        self.assertTrue(res["ready"])
        self.assertEqual(res["primary"], "pacman")
        self.assertTrue(res["pacman"])

        with patch.object(
            onboarding.shutil,
            "which",
            side_effect=lambda name: "/usr/bin/pacman" if name == "pacman" else None,
        ):
            no_sudo = onboarding.detect_package_managers("Linux")
        self.assertFalse(no_sudo["ready"])
        self.assertIsNone(no_sudo["primary"])

    def test_default_refresh_passes_doctor_report(self):
        fake_report = {"ok": True, "checks": []}
        with (
            patch.object(
                machine, "load", return_value={"required": ["core"], "printer": "default"}
            ),
            patch.object(core, "doctor", return_value=fake_report) as mock_doctor,
            patch.object(capabilities, "refresh") as mock_refresh,
        ):
            onboarding._default_refresh(["bim"])
        mock_doctor.assert_called_once_with(["core", "bim"], "default")
        mock_refresh.assert_called_once_with(fake_report)

        with (
            patch.object(
                machine, "load", return_value={"required": ["core"], "printer": "default"}
            ),
            patch.object(core, "doctor", side_effect=OSError("boom")),
            patch.object(capabilities, "refresh") as mock_refresh,
        ):
            onboarding._default_refresh(["bim"])
        mock_refresh.assert_not_called()

    def test_supported_platform_matches_uv_csv(self):
        for os_name, arch, expected in (
            ("Linux", "x86_64", "Linux-x86_64"),
            ("Darwin", "arm64", "Darwin-arm64"),
            ("Darwin", "x86_64", "Darwin-x86_64"),
            ("Windows", "AMD64", "Windows-AMD64"),
            ("Windows", "x86_64", "Windows-AMD64"),
        ):
            res = onboarding.supported_platform(os_name, arch)
            self.assertTrue(res["supported"], (os_name, arch, res))
            self.assertEqual(res["platform"], expected)

        for os_name, arch in (("Linux", "aarch64"), ("Windows", "ARM64")):
            res = onboarding.supported_platform(os_name, arch)
            self.assertFalse(res["supported"], (os_name, arch, res))

    def _build_plan_with(
        self,
        *,
        os_name: str = "Linux",
        arch: str = "x86_64",
        ram_total_mib: int = 32768,
        disk_free_mib: int = 50000,
        gpus: list[dict] | None = None,
        env: dict | None = None,
        pkg_ready: bool = True,
        pkg_primary: str | None = "apt-get",
        installed_apps: set[str] | None = None,
        ws_mode: str = "local",
        goals: tuple[str, ...] = (),
        profiles_override: tuple[str, ...] | None = None,
    ) -> dict:
        installed = installed_apps or set()
        with (
            patch.object(
                capabilities.adapt,
                "profile",
                return_value=_cap_profile(
                    os_name=os_name,
                    arch=arch,
                    ram_total_mib=ram_total_mib,
                    gpus=gpus,
                ),
            ),
            patch.object(
                resources,
                "sample",
                return_value={"disk_free_mib": disk_free_mib, "ram_total_mib": ram_total_mib},
            ),
            patch.object(
                workspace,
                "show",
                return_value={
                    "ok": True,
                    "mode": ws_mode,
                    "path": "/private/should-never-leak/ws",
                    "projects": "/private/should-never-leak/ws/projects",
                },
            ),
            patch.object(
                onboarding,
                "detect_package_managers",
                return_value=_pkg_mgrs(ready=pkg_ready, primary=pkg_primary),
            ),
            patch.object(
                onboarding,
                "_app_installed",
                side_effect=lambda name: name in installed,
            ),
            patch.object(
                onboarding.freecad,
                "package",
                return_value=("FreeCAD_26.3-Linux-x86_64.AppImage", "0" * 64),
            ),
            patch.object(
                onboarding,
                "detect_agent_clients",
                return_value=[
                    {"client": "antigravity", "detected": True, "command": "register checkout in ~/.gemini/config/plugins.json (see docs/plugins.md)"},
                    {"client": "mcp_studio", "detected": True, "command": "./cad mcp --studio --config"},
                ],
            ),
        ):
            return onboarding.build_plan(
                goals=goals,
                profiles_override=profiles_override,
                system=os_name,
                machine_arch=arch,
                env={"DISPLAY": ":0"} if env is None else env,
            )

    def _by_profile(self, plan: dict) -> dict[str, dict]:
        return {entry["profile"]: entry for entry in plan["profiles"]}

    def test_high_spec_gpu_desktop_recommends_bim_only_and_demotes_render(self):
        plan = self._build_plan_with(
            gpus=[{"model": "Discrete GPU", "vram_mib": 16384}],
        )
        by_p = self._by_profile(plan)
        self.assertEqual(plan["branch"], "main")
        self.assertEqual(plan["recommended_profiles"], ["bim"])
        self.assertNotIn("workstation", by_p)
        self.assertNotIn("render", by_p)
        self.assertEqual(by_p["print"]["status"], "optional")
        self.assertEqual(by_p["draft"]["status"], "optional")
        self.assertEqual(by_p["electronics"]["status"], "optional")
        self.assertIn("./cad bim-check", plan["post_checks"])
        self.assertNotIn("./cad hardware-probe --save", plan["post_checks"])

        encoded = json.dumps(plan, indent=2)
        privacy.verify_text(encoded.encode("utf-8"))
        self.assertNotIn("should-never-leak", encoded)

    def test_explicit_profile_render_opt_in_and_goal_all_excludes_render(self):
        plan_all = self._build_plan_with(goals=("all",))
        self.assertEqual(
            plan_all["recommended_profiles"], ["bim", "print", "draft", "electronics"]
        )
        self.assertNotIn("render", self._by_profile(plan_all))

        plan_opt = self._build_plan_with(profiles_override=("render",))
        by_p = self._by_profile(plan_opt)
        self.assertEqual(by_p["render"]["status"], "recommended")
        self.assertEqual(plan_opt["recommended_profiles"], ["render"])
        self.assertIn("./cad hardware-probe --save", plan_opt["post_checks"])

    def test_goals_promote_electronics_and_print(self):
        plan = self._build_plan_with(goals=("electronics", "print"))
        by_p = self._by_profile(plan)
        self.assertEqual(by_p["electronics"]["status"], "recommended")
        self.assertEqual(by_p["print"]["status"], "recommended")
        self.assertEqual(by_p["bim"]["status"], "recommended")
        self.assertEqual(by_p["draft"]["status"], "optional")

    def test_headless_linux_skips_gui_profiles_but_allows_bim(self):
        plan = self._build_plan_with(os_name="Linux", env={})
        by_p = self._by_profile(plan)
        self.assertTrue(plan["station"]["headless"])
        self.assertEqual(by_p["bim"]["status"], "recommended")
        for gui_profile in ("print", "draft", "electronics"):
            self.assertEqual(by_p[gui_profile]["status"], "skip")
            self.assertIn("Headless", by_p[gui_profile]["reason"])

    def test_low_disk_skips_large_profiles(self):
        plan = self._build_plan_with(disk_free_mib=1500)
        by_p = self._by_profile(plan)
        self.assertEqual(by_p["bim"]["status"], "skip")
        self.assertNotIn("render", by_p)
        self.assertEqual(by_p["electronics"]["status"], "skip")
        self.assertEqual(by_p["print"]["status"], "skip")
        self.assertEqual(by_p["draft"]["status"], "optional")
        self.assertIn("disk", by_p["bim"]["reason"].lower())

    def test_missing_pkg_manager_skips_pm_apps_but_allows_bim(self):
        plan = self._build_plan_with(pkg_ready=False, pkg_primary=None)
        by_p = self._by_profile(plan)
        self.assertEqual(by_p["bim"]["status"], "recommended")
        for pm_profile in ("print", "draft", "electronics"):
            self.assertEqual(by_p[pm_profile]["status"], "skip")
            self.assertIn("package manager", by_p[pm_profile]["reason"].lower())

    def test_installed_tools_marked_installed(self):
        plan = self._build_plan_with(
            installed_apps={"freecad", "prusaslicer", "kicad", "ngspice"}
        )
        by_p = self._by_profile(plan)
        self.assertEqual(by_p["bim"]["status"], "installed")
        self.assertEqual(by_p["print"]["status"], "installed")
        self.assertEqual(by_p["electronics"]["status"], "installed")
        self.assertNotIn("bim", plan["recommended_profiles"])

    def test_countdown_confirm_auto_continues_cancels_and_skips(self):
        now = [0.0]

        def fake_clock():
            return now[0]

        def fake_sleep(dt):
            now[0] += dt

        buf = StringIO()
        self.assertTrue(
            onboarding.countdown_confirm(
                30,
                stream=buf,
                sleep=fake_sleep,
                clock=fake_clock,
                poll_input=lambda _rem: None,
            )
        )
        self.assertIn("Auto-continuing in 30s", buf.getvalue())
        self.assertIn("Proceeding with optional tool installs.", buf.getvalue())

        now[0] = 0.0
        buf_cancel = StringIO()
        self.assertFalse(
            onboarding.countdown_confirm(
                30,
                stream=buf_cancel,
                sleep=fake_sleep,
                clock=fake_clock,
                poll_input=lambda _rem: "cancel",
            )
        )
        self.assertIn("Cancelled", buf_cancel.getvalue())

        now[0] = 0.0
        buf_cont = StringIO()
        self.assertTrue(
            onboarding.countdown_confirm(
                30,
                stream=buf_cont,
                sleep=fake_sleep,
                clock=fake_clock,
                poll_input=lambda _rem: "continue",
            )
        )
        self.assertIn("Continuing now.", buf_cont.getvalue())

        def raise_ctrl_c(_dt):
            raise KeyboardInterrupt

        now[0] = 0.0
        buf_int = StringIO()
        self.assertFalse(
            onboarding.countdown_confirm(
                30,
                stream=buf_int,
                sleep=raise_ctrl_c,
                clock=fake_clock,
                poll_input=lambda _rem: None,
            )
        )
        self.assertIn("Cancelled", buf_int.getvalue())

        self.assertTrue(onboarding.countdown_confirm(0, stream=StringIO()))

    def test_apply_setup_workspace_install_and_cancel(self):
        plan_local = self._build_plan_with(ws_mode="local", goals=("print",))
        calls = []
        res_ok = onboarding.apply_setup(
            plan_local,
            countdown=30,
            units="mm",
            confirm_fn=lambda secs: (calls.append(("confirm", secs)), True)[1],
            provision_fn=lambda profs, install: calls.append(("provision", list(profs), install)),
            init_workspace_fn=lambda: calls.append(("init_ws",)),
            configure_units_fn=lambda u: calls.append(("units", u)),
            refresh_fn=lambda: calls.append(("refresh",)),
            stream=StringIO(),
        )
        self.assertTrue(res_ok["workspace_initialized"])
        self.assertEqual(res_ok["units_configured"], "mm")
        self.assertEqual(res_ok["apps_installed"], ["bim", "print"])
        self.assertFalse(res_ok["apps_cancelled"])
        self.assertEqual(
            calls,
            [
                ("init_ws",),
                ("units", "mm"),
                ("provision", ["bim", "print"], False),
                ("confirm", 30),
                ("provision", ["bim", "print"], True),
                ("refresh",),
            ],
        )

        # Cancellation skips install & refresh while preserving workspace/units.
        calls_cancel = []
        plan_selected = self._build_plan_with(ws_mode="selected", goals=("print",))
        res_cancel = onboarding.apply_setup(
            plan_selected,
            countdown=30,
            confirm_fn=lambda _secs: False,
            provision_fn=lambda profs, install: calls_cancel.append(("provision", list(profs), install)),
            init_workspace_fn=lambda: calls_cancel.append(("init_ws",)),
            refresh_fn=lambda: calls_cancel.append(("refresh",)),
            stream=StringIO(),
        )
        self.assertFalse(res_cancel["workspace_initialized"])
        self.assertEqual(res_cancel["apps_installed"], [])
        self.assertTrue(res_cancel["apps_cancelled"])
        self.assertEqual(calls_cancel, [("provision", ["bim", "print"], False)])

        # --skip-apps and --skip-workspace skip both actions.
        calls_skip = []
        res_skip = onboarding.apply_setup(
            plan_local,
            skip_apps=True,
            skip_workspace=True,
            provision_fn=lambda profs, install: calls_skip.append(("provision", list(profs), install)),
            init_workspace_fn=lambda: calls_skip.append(("init_ws",)),
            refresh_fn=lambda: calls_skip.append(("refresh",)),
            stream=StringIO(),
        )
        self.assertFalse(res_skip["workspace_initialized"])
        self.assertEqual(res_skip["apps_installed"], [])
        self.assertEqual(calls_skip, [])

    def test_cli_setup_help_json_and_apply_json(self):
        def run_cli(*argv):
            out, err = StringIO(), StringIO()
            rc = 0
            with patch.object(sys, "argv", ["cad", *argv]), redirect_stdout(out), redirect_stderr(err):
                try:
                    rc = __main__.main() or 0
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
            return rc, out.getvalue(), err.getvalue()

        rc_h, out_h, err_h = run_cli("setup", "--help")
        self.assertEqual(rc_h, 0, err_h)
        self.assertIn("--countdown", out_h)
        self.assertIn("--apply", out_h)
        self.assertIn("--skip-apps", out_h)

        fake_plan = self._build_plan_with(ws_mode="local", goals=("print",))
        with (
            TemporaryDirectory(prefix="setup cli ") as tmp,
            patch.object(core, "data_root", return_value=Path(tmp)),
            patch.object(machine, "SETTINGS", Path(tmp) / ".cad/machine.json"),
            patch.object(onboarding, "build_plan", return_value=fake_plan),
        ):
            rc_j, out_j, err_j = run_cli("setup", "--json")
            self.assertEqual(rc_j, 0, err_j)
            parsed = json.loads(out_j)
            self.assertEqual(parsed["branch"], "main")
            self.assertIn("recommended_profiles", parsed)

            rc_a, out_a, err_a = run_cli(
                "setup", "--apply", "--skip-apps", "--skip-workspace", "--json"
            )
            self.assertEqual(rc_a, 0, err_a)
            parsed_a = json.loads(out_a)
            self.assertEqual(parsed_a["result"]["apps_installed"], [])
            self.assertFalse(parsed_a["result"]["workspace_initialized"])

            # Verify --apply --json redirects preview output to stderr so stdout stays pure JSON.
            with (
                patch.object(
                    apps,
                    "provision",
                    side_effect=lambda _profs, _inst: print("preview line"),
                ),
                patch.object(onboarding, "_default_refresh") as mock_refresh,
            ):
                rc_y, out_y, err_y = run_cli(
                    "setup", "--apply", "--skip-workspace", "--yes", "--json"
                )
            self.assertEqual(rc_y, 0, err_y)
            mock_refresh.assert_called_once_with(["bim", "print"])
            parsed_y = json.loads(out_y)
            self.assertEqual(parsed_y["result"]["apps_installed"], ["bim", "print"])
            self.assertIn("preview line", err_y)
