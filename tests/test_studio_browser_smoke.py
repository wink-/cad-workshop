"""Zero-dependency headless Chrome/Edge CDP smoke test for the Web Studio UI."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import fixtures
from workshop import machine
from workshop.app import Server, Session

_BROWSER_CANDIDATES = (
    "chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "msedge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


def _find_browser() -> str | None:
    for candidate in _BROWSER_CANDIDATES:
        if os.path.sep in candidate or "/" in candidate:
            if Path(candidate).is_file():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    return None


class _CdpClient:
    """Minimal RFC 6455 loopback WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        if parsed.scheme != "ws" or parsed.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError(f"Refusing non-loopback CDP URL: {ws_url}")
        host = parsed.hostname
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._next_id = 0
        self.exceptions: list[str] = []
        self.console_errors: list[str] = []
        self.http_errors: list[str] = []

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
            ).digest()
        ).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(req.encode("ascii"))
        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed early")
            self._buf.extend(chunk)
        head_end = self._buf.index(b"\r\n\r\n")
        head = self._buf[:head_end].decode("ascii", errors="replace")
        del self._buf[: head_end + 4]
        if " 101 " not in head.splitlines()[0]:
            raise ConnectionError(f"CDP handshake rejected: {head.splitlines()[0]}")
        accept_line = next(
            (ln for ln in head.splitlines() if ln.lower().startswith("sec-websocket-accept:")),
            "",
        )
        if accept_line.split(":", 1)[1].strip() != expected_accept:
            raise ConnectionError("CDP WebSocket accept mismatch")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("CDP connection closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> dict:
        chunks = bytearray()
        while True:
            b0, b1 = self._read_exact(2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else None
            data = self._read_exact(length)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 9:  # ping -> pong
                self._send_frame(10, data)
                continue
            if opcode == 10:  # pong
                continue
            if opcode == 8:  # close
                raise ConnectionError("CDP peer closed connection")
            chunks.extend(data)
            if fin:
                return json.loads(chunks.decode("utf-8"))

    def _record_event(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            exc = (details.get("exception") or {}).get("description") or details.get("text") or "JS exception"
            self.exceptions.append(str(exc))
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            parts = []
            for arg in params.get("args") or []:
                parts.append(str(arg.get("value") or arg.get("description") or arg.get("type") or ""))
            self.console_errors.append(" ".join(parts).strip() or "console.error")
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            status = resp.get("status", 0)
            url = str(resp.get("url") or "")
            if isinstance(status, int) and status >= 400:
                self.http_errors.append(f"{status} {url}")

    def send(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        call_id = self._next_id
        payload = {"id": call_id, "method": method}
        if params:
            payload["params"] = params
        self._send_frame(1, json.dumps(payload).encode("utf-8"))
        while True:
            msg = self._recv_message()
            if msg.get("id") == call_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result") or {}
            self._record_event(msg)

    def drain(self, seconds: float = 0.25) -> None:
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._sock.settimeout(remaining)
            try:
                msg = self._recv_message()
                self._record_event(msg)
            except (socket.timeout, TimeoutError):
                break
        self._sock.settimeout(15.0)

    def evaluate(self, expression: str):
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        if res.get("exceptionDetails"):
            details = res["exceptionDetails"]
            raise AssertionError(
                f"JS evaluation error: {details.get('text')} {(details.get('exception') or {}).get('description', '')}"
            )
        return (res.get("result") or {}).get("value")

    def wait_for(self, js_predicate: str, timeout: float = 12.0, desc: str = "condition"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            val = self.evaluate(js_predicate)
            if val:
                return val
            self.drain(0.15)
        raise AssertionError(f"Timed out waiting for {desc}")


class StudioBrowserSmokeTests(TestCase):
    def test_headless_studio_walkthrough(self):
        browser = _find_browser()
        if not browser:
            self.skipTest("No local Chrome or Edge browser installed")

        with TemporaryDirectory(prefix="cad-cdp-smoke-", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp).resolve()
            home = root / "workspace"
            profile_dir = root / "browser-profile"
            home.mkdir()
            profile_dir.mkdir()

            session = Session(home, machine.defaults(), demo=True)
            session.projects.mkdir(parents=True, exist_ok=True)
            fixtures.copy_built(session.projects, "part", "fixture", part="plate")

            proc = None
            cdp = None
            with Server(session) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    proc = subprocess.Popen(
                        [
                            browser,
                            "--headless=new",
                            "--disable-gpu",
                            "--disable-extensions",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--disable-background-networking",
                            "--disable-sync",
                            "--window-size=1280,960",
                            "--remote-debugging-port=0",
                            f"--user-data-dir={profile_dir}",
                            "about:blank",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )

                    ws_base = None
                    deadline = time.monotonic() + 15.0
                    port_file = profile_dir / "DevToolsActivePort"
                    stderr_lines: list[str] = []

                    def _pump_stderr():
                        assert proc is not None and proc.stderr is not None
                        for line in proc.stderr:
                            stderr_lines.append(line)

                    err_thread = threading.Thread(target=_pump_stderr, daemon=True)
                    err_thread.start()

                    while time.monotonic() < deadline:
                        if port_file.is_file():
                            parts = port_file.read_text(encoding="utf-8").splitlines()
                            if parts and parts[0].strip().isdigit():
                                ws_base = int(parts[0].strip())
                                break
                        for line in stderr_lines:
                            m = re.search(r"ws://127\.0\.0\.1:(\d+)/", line)
                            if m:
                                ws_base = int(m.group(1))
                                break
                        if ws_base is not None:
                            break
                        if proc.poll() is not None:
                            self.skipTest(
                                f"Headless browser exited early ({proc.returncode}): {''.join(stderr_lines)[:300]}"
                            )
                        time.sleep(0.1)

                    if ws_base is None:
                        self.fail(
                            f"Headless browser did not expose CDP port: {''.join(stderr_lines)[:400]}"
                        )

                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{ws_base}/json/list", timeout=10
                    ) as resp:
                        targets = json.loads(resp.read().decode("utf-8"))
                    page = next(
                        (t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")),
                        None,
                    )
                    if page is None:
                        self.fail(f"No CDP page target found in {targets}")

                    cdp = _CdpClient(page["webSocketDebuggerUrl"])
                    cdp.send("Runtime.enable")
                    cdp.send("Network.enable")
                    cdp.send("Page.enable")

                    url = f"http://{server.host}/#{session.secret}"
                    cdp.send("Page.navigate", {"url": url})
                    cdp.wait_for(
                        "Boolean(document.querySelector('#nav button'))",
                        desc="Studio navigation rail",
                    )

                    def check_no_error_toast(step_name: str):
                        cdp.drain(0.35)
                        toast_txt = cdp.evaluate(
                            "(() => {"
                            " const el = document.querySelector('#toast');"
                            " if (!el || el.hidden) return '';"
                            " const cls = el.className || '';"
                            " const txt = (el.textContent || '').trim();"
                            " return (cls.includes('err') || /is not defined|TypeError|ReferenceError|SyntaxError/i.test(txt)) ? txt : '';"
                            "})()"
                        )
                        self.assertEqual(toast_txt, "", f"Error toast on {step_name}: {toast_txt}")

                    def click_nav(tab_id: str):
                        ok = cdp.evaluate(
                            f"(() => {{"
                            f" const b = document.querySelector('#nav [data-tab=\"{tab_id}\"]');"
                            f" if (!b) return false;"
                            f" b.click(); return true;"
                            f"}})()"
                        )
                        if not ok:
                            ok = cdp.evaluate(
                                f"(() => {{"
                                f" const btns = [...document.querySelectorAll('#nav button')];"
                                f" const hit = btns.find(x => (x.textContent || '').trim().toLowerCase().includes({json.dumps(tab_id)}));"
                                f" if (!hit) return false; hit.click(); return true;"
                                f"}})()"
                            )
                        self.assertTrue(ok, f"Could not find nav item for {tab_id}")

                    # 1. Home
                    click_nav("home")
                    cdp.wait_for(
                        "document.querySelectorAll('#screen .card, #screen [data-open], #screen button').length > 0 && /fixture/i.test(document.querySelector('#screen')?.textContent || '')",
                        desc="Home project card",
                    )
                    check_no_error_toast("Home")

                    # Open demo project into Design
                    opened = cdp.evaluate(
                        "(() => {"
                        " const el = document.querySelector('#screen [data-open=\"fixture\"], #screen .card');"
                        " if (!el) return false; el.click(); return true;"
                        "})()"
                    )
                    self.assertTrue(opened, "Could not open demo project card")
                    click_nav("design")
                    cdp.wait_for(
                        "(() => { const c = document.querySelector('#screen canvas'); if (!c) return false; const r = c.getBoundingClientRect(); return r.width > 0 && r.height > 0; })()",
                        desc="Design 3D canvas",
                    )
                    self.assertIn(
                        "tab=design",
                        cdp.evaluate("location.search") or "",
                        "Expected URL query to update to tab=design",
                    )
                    # Verify Source drawer loads design.toml via project-source read
                    cdp.evaluate(
                        "(() => { const d = document.querySelector('#sourceDrawer'); if (d) { d.open = true; d.dispatchEvent(new Event('toggle')); } })()"
                    )
                    cdp.wait_for(
                        "Boolean(document.querySelector('#sourceEditor') && document.querySelector('#sourceEditor').value.includes('fixture'))",
                        desc="design.toml source drawer loaded",
                    )
                    # Verify fractional parameter input with explicit unit conversion is accepted cleanly
                    frac_ok = cdp.evaluate(
                        "(() => {"
                        " const inp = document.querySelector('.fields input[data-key*=\"width\"]') || document.querySelector('.fields input');"
                        " if (!inp) return false;"
                        " inp.value = '3 1/2 in';"
                        " inp.dispatchEvent(new Event('input', {bubbles: true}));"
                        " return true;"
                        "})()"
                    )
                    self.assertTrue(frac_ok, "Could not enter fractional parameter input")
                    cdp.wait_for(
                        "/(Fast preview|Preview ready)/i.test(document.querySelector('#preview')?.textContent || '')",
                        desc="fractional preview succeeded",
                    )
                    # Revert back so subsequent nav checks aren't blocked by dirty prompt
                    cdp.evaluate("document.querySelector('#revert')?.click()")
                    cdp.wait_for(
                        "Boolean(document.querySelector('#revert')?.disabled) && /Saved dimensions/i.test(document.querySelector('#preview')?.textContent || '')",
                        desc="revert restores saved dimensions",
                    )
                    check_no_error_toast("Design")

                    # Verify Ctrl+K quick-switcher opens, filters projects, and closes on Escape
                    cdp.evaluate(
                        "window.dispatchEvent(new KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true, cancelable: true}))"
                    )
                    cdp.wait_for(
                        "Boolean(document.querySelector('#dialog[open] .cmdPaletteInput'))",
                        desc="Ctrl+K quick-switcher dialog",
                    )
                    cdp.evaluate(
                        "(() => { const i = document.querySelector('.cmdPaletteInput'); i.value = 'fixture'; i.dispatchEvent(new Event('input', {bubbles: true})); })()"
                    )
                    cdp.wait_for(
                        "document.querySelectorAll('.cmdPaletteItem').length > 0 && /fixture/i.test(document.querySelector('.cmdPaletteList')?.textContent || '')",
                        desc="Ctrl+K quick-switcher filtered results",
                    )
                    cdp.evaluate(
                        "(() => { const d = document.querySelector('#dialog'); if (d && d.open) d.close('dismiss'); })()"
                    )
                    cdp.drain(0.15)

                    # Verify browser Back restores previous Home view
                    cdp.evaluate("history.back()")
                    cdp.wait_for(
                        "(location.search || '').includes('tab=home')",
                        desc="history.back() restores tab=home",
                    )
                    check_no_error_toast("history.back() Home")

                    # 2. Zen Design Studio (1. Design, 2. FFF, 3. Instructions, 4. Build)
                    click_nav("zen")
                    cdp.wait_for(
                        "Boolean(document.querySelector('#zenStagePanel'))",
                        desc="Zen Stage 1",
                    )
                    zen_geom = cdp.evaluate(
                        "(() => {"
                        " const c = document.querySelector('#zenCanvas');"
                        " const m = document.querySelector('#zenCartMotion');"
                        " if (!c) return {hasCanvas: false};"
                        " const cr = c.getBoundingClientRect();"
                        " const mr = m && m.offsetHeight > 0 ? m.getBoundingClientRect() : null;"
                        " return {hasCanvas: true, w: cr.width, h: cr.height, cBottom: cr.bottom, mTop: mr ? mr.top : null};"
                        "})()"
                    )
                    if zen_geom["hasCanvas"]:
                        self.assertGreater(zen_geom["w"], 0)
                        self.assertGreater(zen_geom["h"], 0)
                        if zen_geom["mTop"] is not None:
                            self.assertLessEqual(zen_geom["cBottom"], zen_geom["mTop"] + 1.0)
                    check_no_error_toast("Zen Design")

                    for stage_id in ("fff", "instructions", "build"):
                        clicked = cdp.evaluate(
                            f"(() => {{ const b = document.querySelector('#zenTab-{stage_id}'); if (!b) return false; b.click(); return true; }})()"
                        )
                        if clicked:
                            cdp.wait_for(
                                f"document.querySelector('#zenStagePanel')?.getAttribute('aria-labelledby') === 'zenTab-{stage_id}'",
                                desc=f"Zen stage {stage_id}",
                            )
                            check_no_error_toast(f"Zen {stage_id}")

                    # 3. Settings (Workspace, Model roles incl. enclosure_edit, Subscriptions, API keys)
                    click_nav("keys")
                    cdp.wait_for(
                        "Boolean(document.querySelector('#screen')) && /Settings/i.test(document.querySelector('#screen')?.textContent || '')",
                        desc="Settings screen",
                    )
                    for subtab_label in ("Workspace", "Model roles", "Subscriptions", "API keys"):
                        cdp.evaluate(
                            f"(() => {{"
                            f" const hit = [...document.querySelectorAll('#screen button, #screen [role=tab]')].find(x => (x.textContent || '').trim() === {json.dumps(subtab_label)});"
                            f" if (hit) hit.click();"
                            f"}})()"
                        )
                        cdp.drain(0.25)
                        if subtab_label == "Model roles":
                            cdp.wait_for(
                                "Boolean(document.querySelector('#enclosureRole') && document.querySelector('#roleEngine-design_chat'))",
                                desc="#enclosureRole and #roleEngine-design_chat in Settings Model roles",
                            )
                    check_no_error_toast("Settings")

                    # 4. Engineering / Fleet / Benchmarks / Shop Packet
                    for nav_id in ("engineering", "fleet", "benchmarks", "packet"):
                        click_nav(nav_id)
                        cdp.wait_for(
                            "Boolean(document.querySelector('#screen') && document.querySelector('#screen').textContent.trim().length > 0)",
                            desc=f"{nav_id} view",
                        )
                        if nav_id == "packet":
                            cdp.wait_for(
                                "Boolean(document.querySelector('#packetRoot'))",
                                desc="Shop Packet #packetRoot loaded",
                            )
                            packet_ux = cdp.evaluate(
                                "(() => ({"
                                " hasRecal: Boolean(document.querySelector('#packetRecalDrawer')),"
                                " hasCopyOrCsv: document.querySelectorAll('[data-table-copy], [data-table-csv]').length > 0,"
                                " hasChkProgress: Boolean(document.querySelector('#packetChkProgress')),"
                                " hasTables: document.querySelectorAll('.smartTable').length > 0,"
                                " hasChecklist: document.querySelectorAll('.shopChecklist').length > 0"
                                "}))()"
                            )
                            self.assertTrue(packet_ux["hasRecal"], "Missing #packetRecalDrawer in Shop Packet")
                            if packet_ux["hasTables"]:
                                self.assertTrue(packet_ux["hasCopyOrCsv"], "Missing Copy/CSV buttons in Shop Packet tables")
                            if packet_ux["hasChecklist"]:
                                self.assertTrue(packet_ux["hasChkProgress"], "Missing #packetChkProgress in Shop Packet checklist")
                        check_no_error_toast(nav_id)

                    # Verify zero native confirm() calls remain anywhere in Studio JS
                    js_root = Path(__file__).resolve().parent.parent / "workshop" / "app"
                    native_confirms = []
                    for js_file in sorted(js_root.rglob("*.js")):
                        txt = js_file.read_text(encoding="utf-8")
                        for ln_no, ln in enumerate(txt.splitlines(), 1):
                            if re.search(r"(?<![A-Za-z0-9_])(?:window\.)?confirm\(", ln):
                                native_confirms.append(f"{js_file.name}:{ln_no}")
                    self.assertEqual(native_confirms, [], f"Native confirm() calls found: {native_confirms}")

                    self.assertEqual(cdp.exceptions, [], f"Uncaught JS exceptions: {cdp.exceptions}")
                    self.assertEqual(cdp.console_errors, [], f"console.error entries: {cdp.console_errors}")
                    self.assertEqual(cdp.http_errors, [], f"HTTP 4xx/5xx responses: {cdp.http_errors}")
                finally:
                    if cdp is not None:
                        cdp.close()
                    if proc is not None and proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=5)
                    server.shutdown()
                    thread.join(timeout=5)
