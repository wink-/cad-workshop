"""Tests for hardware- and goal-aware station onboarding (`cad setup`)."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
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
                    {"client": "antigravity", "detected": True, "connected": False, "command": "register checkout in ~/.gemini/config/plugins.json (see docs/plugins.md)"},
                    {"client": "claude_code", "detected": True, "connected": True, "command": "claude plugin marketplace add https://github.com/wink-/cad-workshop.git"},
                    {"client": "mcp_studio", "detected": True, "connected": True, "command": "./cad mcp --studio --config"},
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

    def test_provision_continues_past_failures_and_reports(self):
        profiles = {"fake": ["toola", "toolb"]}
        fake_apps = {
            "toolb": {"commands": ["toolb"], "apt": "tool-b"},
            "toolb_pacman": {"commands": ["toolb"], "pacman": "tool-b"},
            "toolb_npm": {"commands": ["toolb"], "npm": "tool-b"},
            "toolb_brew": {"commands": ["toolb"], "brew": ["tool-b"]},
            "toolb_winget": {"commands": ["toolb"], "winget": "ToolB.ToolB"},
            "toolb_windows": {"commands": ["toolb"], "windows": ["toolb*"]},
            "toolb_mac": {"commands": ["toolb"], "mac": ["toolb*"]},
            "toola": {"commands": ["toola"], "apt": "tool-a"},
            "toola_pacman": {"commands": ["toola"], "pacman": "tool-a"},
            "toola_npm": {"commands": ["toola"], "npm": "tool-a"},
            "toola_brew": {"commands": ["toola"], "brew": ["tool-a"]},
            "toola_winget": {"commands": ["toola"], "winget": "ToolA.ToolA"},
            "toola_windows": {"commands": ["toola"], "windows": ["toola*"]},
            "toola_mac": {"commands": ["toola"], "mac": ["toola*"]},
        }
        ran = []

        def fake_run(command, check=True):
            ran.append(command)
            if command[-1] == "tool-a":
                raise subprocess.CalledProcessError(1, command)
        with (
            patch.dict(apps.PROFILES, profiles),
            patch.dict(apps.APPS, fake_apps),
            patch.object(apps, "locate", return_value=None),
            patch.object(apps.platform, "system", return_value="Linux"),
            patch.object(
                apps.shutil, "which", side_effect=lambda name: "/usr/bin/" + name
            ),
            patch.object(apps.subprocess, "run", side_effect=fake_run),
        ):
            result = apps.provision(["fake"], True)
        self.assertEqual(len(ran), 2)
        self.assertEqual(result["installed"], ["toolb"])
        self.assertEqual(result["failed"], ["toola"])

        with (
            patch.dict(apps.PROFILES, profiles),
            patch.dict(apps.APPS, fake_apps),
            patch.object(apps, "locate", return_value=None),
            patch.object(apps.platform, "system", return_value="Linux"),
            patch.object(apps.shutil, "which", return_value=None),
        ):
            result = apps.provision(["fake"], True)
        self.assertEqual(result["installed"], [])
        self.assertEqual(result["failed"], ["toola", "toolb"])

        with (
            patch.dict(apps.PROFILES, profiles),
            patch.dict(apps.APPS, fake_apps),
            patch.object(apps, "locate", return_value=None),
            patch.object(apps.platform, "system", return_value="Linux"),
            patch.object(apps.shutil, "which", return_value="/usr/bin/x"),
        ):
            result = apps.provision(["fake"], False)
        self.assertEqual(result, {"installed": [], "failed": []})

    def test_apply_setup_reports_partial_installs(self):
        plan_local = self._build_plan_with(ws_mode="selected", goals=("print",))
        calls = []
        res = onboarding.apply_setup(
            plan_local,
            countdown=30,
            confirm_fn=lambda _secs: True,
            provision_fn=lambda profs, install: (
                {"installed": ["bim"], "failed": ["print"]}
                if install
                else calls.append(("preview", list(profs)))
            ),
            init_workspace_fn=lambda: calls.append(("init_ws",)),
            refresh_fn=lambda: calls.append(("refresh",)),
            stream=StringIO(),
        )
        self.assertEqual(res["apps_installed"], ["bim"])
        self.assertEqual(res["apps_failed"], ["print"])
        self.assertIn(("refresh",), calls)

    def test_apply_setup_disk_preflight_aborts(self):
        plan_low_disk = self._build_plan_with(
            ws_mode="selected", goals=("print",), disk_free_mib=5000
        )
        with self.assertRaisesRegex(ValueError, "Low free disk space"):
            onboarding.apply_setup(
                plan_low_disk,
                countdown=30,
                confirm_fn=lambda _secs: True,
                provision_fn=lambda profs, install: None,
                init_workspace_fn=lambda: None,
                refresh_fn=lambda: None,
                stream=StringIO(),
            )

    def test_cli_apply_refuses_non_interactive_without_yes(self):
        fake_plan = self._build_plan_with(ws_mode="selected", goals=("print",))
        args = SimpleNamespace(
            goals=[],
            profiles=None,
            json=False,
            apply=True,
            countdown=30,
            yes=False,
            skip_apps=False,
            skip_workspace=True,
            units=None,
        )
        class FakeStdin:
            def isatty(self):
                return False
        with (
            patch.object(onboarding, "build_plan", return_value=fake_plan),
            patch.object(sys, "stdin", FakeStdin()),
        ):
            with self.assertRaisesRegex(ValueError, "without an interactive"):
                onboarding.run(args)

        installs = []
        with (
            patch.object(onboarding, "build_plan", return_value=fake_plan),
            patch.object(sys, "stdin", FakeStdin()),
            patch.object(apps, "provision", side_effect=lambda p, i: installs.append((list(p), i)) and None),
            patch.object(onboarding, "_default_refresh"),
        ):
            args.yes = True
            buf = StringIO()
            with redirect_stdout(buf):
                rc = onboarding.run(args)
        self.assertEqual(rc, 0)
        self.assertEqual(installs, [(["bim", "print"], False), (["bim", "print"], True)])
        out = buf.getvalue()
        self.assertIn("Installed profiles: bim, print", out)

    def test_agent_wiring_detects_clients(self):
        with TemporaryDirectory(prefix="agent wiring ") as tmp:
            home = Path(tmp)
            wiring = onboarding.agent_wiring(home)
            self.assertEqual(wiring, {"antigravity": False, "claude_code": False, "codex": False})

            claude_dir = home / ".claude"
            claude_dir.mkdir()
            (claude_dir / "settings.json").write_text(
                json.dumps({"enabledPlugins": {"cad-workshop@cad-workshop": True}}),
                encoding="utf8",
            )
            wiring = onboarding.agent_wiring(home)
            self.assertTrue(wiring["claude_code"])
            self.assertFalse(wiring["codex"])

            codex_plugin = home / ".codex" / "plugins" / "cache" / "x" / "cad-workshop"
            codex_plugin.mkdir(parents=True)
            wiring = onboarding.agent_wiring(home)
            self.assertTrue(wiring["codex"])

            agy_dir = home / ".gemini" / "config"
            agy_dir.mkdir(parents=True)
            (agy_dir / "plugins.json").write_text(
                json.dumps({"entries": [{"path": "/opt/checkout", "include_only": ["cad-workshop"]}]}),
                encoding="utf8",
            )
            wiring = onboarding.agent_wiring(home)
            self.assertTrue(wiring["antigravity"])

            (agy_dir / "plugins.json").write_text("not json", encoding="utf8")
            wiring = onboarding.agent_wiring(home)
            self.assertFalse(wiring["antigravity"])

    def test_detect_agent_clients_report_connected(self):
        clients = onboarding.detect_agent_clients(
            "Windows", wiring={"antigravity": False, "claude_code": True, "codex": False}
        )
        by_client = {c["client"]: c for c in clients}
        self.assertTrue(by_client["claude_code"]["connected"])
        self.assertFalse(by_client["antigravity"]["connected"])
        self.assertTrue(by_client["mcp_studio"]["connected"])
        self.assertIn("github.com/wink-/cad-workshop", by_client["claude_code"]["command"])
        self.assertIn("-y", by_client["claude_code"]["command"])

        with patch.object(
            onboarding,
            "agent_wiring",
            return_value={"antigravity": False, "claude_code": True, "codex": False},
        ):
            plan = self._build_plan_with(ws_mode="selected", os_name="Windows")
        formatted = onboarding.format_plan(plan)
        self.assertIn("(connected)", formatted)
