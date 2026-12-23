"""Loopback-only headless Chrome/Edge CDP capture helper for Studio render evaluation.

Reuses the zero-dependency RFC 6455 WebSocket pattern from the browser smoke
test. Operates strictly offline against a temporary loopback Server session and
never accesses personal workspaces or external URLs.
"""

from __future__ import annotations

import argparse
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
from typing import Callable

from .. import core, machine
from . import Server, Session, projects

_BROWSER_CANDIDATES = (
    "chrome",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "msedge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


def find_browser() -> str | None:
    """Locate an installed local Chrome/Chromium/Edge binary without launching it."""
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

    def __init__(self, ws_url: str, timeout: float = 60.0) -> None:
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

    def _read_frame(self) -> tuple[bool, int, bytes]:
        b0, b1 = self._read_exact(2)
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exact(8))[0]
        mask = self._read_exact(4) if masked else b""
        payload = self._read_exact(length)
        if masked:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return fin, opcode, payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _send_json(self, obj: dict) -> None:
        self._send_frame(0x1, json.dumps(obj).encode("utf-8"))

    def _recv_message(self) -> dict:
        chunks: list[bytes] = []
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == 0x8:
                raise ConnectionError("CDP socket closed by browser")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                chunks = [payload]
            elif opcode == 0x0:
                chunks.append(payload)
            else:
                continue
            if fin:
                return json.loads(b"".join(chunks).decode("utf-8"))

    def _record_event(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Runtime.exceptionThrown":
            detail = params.get("exceptionDetails") or {}
            text = detail.get("text") or "exception"
            desc = (detail.get("exception") or {}).get("description") or ""
            self.exceptions.append(f"{text}: {desc}".strip(": "))
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args = [
                    str(a.get("value") if "value" in a else a.get("description") or a.get("type"))
                    for a in params.get("args") or []
                ]
                self.console_errors.append(" ".join(args))
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            status = int(resp.get("status") or 0)
            url = str(resp.get("url") or "")
            if status >= 400 and "/favicon.ico" not in url:
                self.http_errors.append(f"{status} {url}")

    def send(self, method: str, params: dict | None = None, *, timeout: float = 60.0) -> dict:
        self._next_id += 1
        req_id = self._next_id
        self._sock.settimeout(timeout)
        self._send_json({"id": req_id, "method": method, "params": params or {}})
        while True:
            msg = self._recv_message()
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result") or {}
            self._record_event(msg)

    def drain(self, wait_s: float = 0.25) -> None:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            remaining = max(0.02, deadline - time.monotonic())
            self._sock.settimeout(remaining)
            try:
                msg = self._recv_message()
                self._record_event(msg)
            except (socket.timeout, TimeoutError):
                break
        self._sock.settimeout(60.0)

    def evaluate(self, expression: str, *, timeout: float = 90.0):
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
            timeout=timeout,
        )
        if res.get("exceptionDetails"):
            details = res["exceptionDetails"]
            raise RuntimeError(
                f"JS evaluation error: {details.get('text')} "
                f"{(details.get('exception') or {}).get('description', '')}"
            )
        return (res.get("result") or {}).get("value")

    def wait_for(self, js_predicate: str, timeout: float = 20.0, desc: str = "condition"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            val = self.evaluate(js_predicate)
            if val:
                return val
            self.drain(0.15)
        raise TimeoutError(f"Timed out waiting for {desc}")


def _decode_data_url(data_url: str) -> bytes:
    if not data_url.startswith("data:") or "," not in data_url:
        raise ValueError("Expected data URL image payload")
    _head, b64 = data_url.split(",", 1)
    return base64.b64decode(b64)


def _open_cdp_session(
    home: Path,
    profile_dir: Path,
    browser: str,
    *,
    setup_projects: Callable[[Path], str] | None = None,
    window_size: str = "1440,960",
):
    session = Session(home, machine.defaults(), demo=True)
    session.projects.mkdir(parents=True, exist_ok=True)
    target_name = setup_projects(session.projects) if setup_projects is not None else None
    server = Server(session)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    flags = [
        browser,
        "--headless=new",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
        "--ignore-gpu-blocklist",
        "--disable-extensions",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-sync",
        f"--window-size={window_size}",
        "--remote-debugging-port=0",
        f"--user-data-dir={profile_dir}",
        "about:blank",
    ]
    proc = subprocess.Popen(
        flags,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    ws_base = None
    deadline = time.monotonic() + 20.0
    port_file = profile_dir / "DevToolsActivePort"
    stderr_lines: list[str] = []

    def _pump_stderr():
        assert proc.stderr is not None
        for line in proc.stderr:
            stderr_lines.append(line)

    threading.Thread(target=_pump_stderr, daemon=True).start()
    while time.monotonic() < deadline:
        try:
            parts = port_file.read_text(encoding="utf-8").splitlines()
        except (FileNotFoundError, PermissionError):
            # Chrome briefly holds an exclusive write lock on Windows.
            # Keep listening on stderr and retry within the existing deadline.
            parts = []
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
            raise RuntimeError(f"Browser exited early ({proc.returncode}): {''.join(stderr_lines[-8:])}")
        time.sleep(0.1)
    if ws_base is None:
        _close_cdp_session(server, proc, None)
        raise RuntimeError(f"Browser DevTools endpoint not ready: {''.join(stderr_lines[-8:])}")

    req = urllib.request.Request(f"http://127.0.0.1:{ws_base}/json/list")
    with urllib.request.urlopen(req, timeout=10) as resp:
        targets = json.loads(resp.read().decode("utf-8"))
    page_target = next(t for t in targets if t.get("type") == "page")
    cdp = _CdpClient(page_target["webSocketDebuggerUrl"], timeout=90.0)
    cdp.send("Runtime.enable")
    cdp.send("Network.enable")
    cdp.send("Page.enable")
    url = f"http://{server.host}/#{session.secret}"
    cdp.send("Page.navigate", {"url": url})
    cdp.wait_for(
        "Boolean(document.querySelector('#nav button') || document.querySelector('#zenMotion'))",
        timeout=45.0,
        desc="Studio navigation rail",
    )
    cdp.drain(0.35)
    return session, server, proc, cdp, target_name


def _close_cdp_session(server, proc, cdp) -> None:
    try:
        if cdp is not None:
            cdp.close()
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
            if proc.stderr is not None:
                proc.stderr.close()
        if server is not None:
            server.shutdown()
            server.server_close()


def _default_build_project(projects_dir: Path, kind: str, name: str) -> str:
    cfg = machine.defaults()
    if kind == "wood":
        folder = core.new_project("wood", name, base=projects_dir, family="workbench")
    elif kind == "part":
        folder = core.new_project("part", name, base=projects_dir, part="plate")
    else:
        folder = core.new_project(kind, name, base=projects_dir)
    projects.build(folder, cfg)
    return name


def _click_nav(cdp: _CdpClient, tab_id: str) -> None:
    ok = cdp.evaluate(
        f"""(() => {{
          const b = document.querySelector('#nav [data-tab="{tab_id}"]');
          if (!b) return false;
          b.click();
          return true;
        }})()"""
    )
    if not ok:
        raise RuntimeError(f"Could not find nav tab '{tab_id}'")


def capture_project_still(
    out_png: str | Path,
    *,
    project_name: str = "eval-project",
    project_kind: str = "wood",
    setup_projects: Callable[[Path], str] | None = None,
    width: int = 1920,
    height: int = 1080,
    camera: str = "hero",
    mode: str = "studio",
    also_technical_png: str | Path | None = None,
    verify_determinism: bool = False,
    verify_roundtrip: bool = False,
) -> dict:
    """Capture a deterministic PNG still from Advanced Studio's Design view."""
    browser = find_browser()
    if not browser:
        raise RuntimeError("No local Chrome or Edge browser installed.")
    out_path = Path(out_png)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    builder = setup_projects or (lambda pdir: _default_build_project(pdir, project_kind, project_name))
    with TemporaryDirectory(prefix="cad-studio-cap-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        home = root / "workspace"
        profile = root / "profile"
        home.mkdir()
        profile.mkdir()
        server = proc = cdp = None
        try:
            _session, server, proc, cdp, target_name = _open_cdp_session(
                home, profile, browser, setup_projects=builder
            )
            assert target_name is not None
            _click_nav(cdp, "home")
            cdp.wait_for(
                f"Boolean(document.querySelector('#screen [data-open=\"{target_name}\"], #screen .card'))",
                timeout=15.0,
                desc=f"Home project card for {target_name}",
            )
            opened = cdp.evaluate(
                f"""(() => {{
                  const exact = document.querySelector('#screen [data-open="{target_name}"]');
                  if (exact) {{ exact.click(); return true; }}
                  const card = [...document.querySelectorAll('#screen .card')].find(
                    (el) => (el.textContent || '').toLowerCase().includes({json.dumps(target_name.replace('-', ' ').lower())})
                  ) || document.querySelector('#screen .card');
                  if (!card) return false;
                  card.click();
                  return true;
                }})()"""
            )
            if not opened:
                raise RuntimeError(f"Could not open project card for {target_name}")
            _click_nav(cdp, "design")
            cdp.wait_for(
                "Boolean(window.__cadStudioCapture && window.__cadStudioCapture.scope === 'design' && window.__cadStudioCapture.getState().viewer)",
                timeout=25.0,
                desc="Design 3D viewer ready",
            )
            cdp.drain(0.25)
            tech_state = cdp.evaluate("window.__cadStudioCapture.getState()")

            technical_info = None
            if also_technical_png is not None:
                tech_path = Path(also_technical_png)
                tech_path.parent.mkdir(parents=True, exist_ok=True)
                cdp.evaluate("window.__cadStudioCapture.setCamera('iso')")
                cdp.drain(0.1)
                tcap = cdp.evaluate("window.__cadStudioCapture.renderStill({ mime: 'image/png' })")
                traw = _decode_data_url(tcap["dataUrl"])
                tech_path.write_bytes(traw)
                technical_info = {
                    "path": str(tech_path),
                    "bytes": len(traw),
                    "sha256": hashlib.sha256(traw).hexdigest(),
                    "width": tcap["width"],
                    "height": tcap["height"],
                }

            cdp.evaluate(f"window.__cadStudioCapture.setMode({json.dumps(mode)})")
            cdp.wait_for(
                f"window.__cadStudioCapture.getState().mode === {json.dumps(mode)} && Boolean(window.__cadStudioCapture.getState().viewer)",
                timeout=15.0,
                desc=f"mode {mode}",
            )
            cdp.evaluate(f"window.__cadStudioCapture.setCamera({json.dumps(camera)})")
            cdp.drain(0.15)
            cap1 = cdp.evaluate(
                f"window.__cadStudioCapture.renderStill({{ width: {int(width)}, height: {int(height)}, mime: 'image/png', cameraPreset: {json.dumps(camera)} }})"
            )
            raw1 = _decode_data_url(cap1["dataUrl"])
            sha1 = hashlib.sha256(raw1).hexdigest()
            out_path.write_bytes(raw1)

            deterministic = None
            if verify_determinism:
                cap2 = cdp.evaluate(
                    f"window.__cadStudioCapture.renderStill({{ width: {int(width)}, height: {int(height)}, mime: 'image/png', cameraPreset: {json.dumps(camera)} }})"
                )
                raw2 = _decode_data_url(cap2["dataUrl"])
                deterministic = sha1 == hashlib.sha256(raw2).hexdigest()

            state = cdp.evaluate("window.__cadStudioCapture.getState()")
            roundtrip = None
            if verify_roundtrip:
                cdp.evaluate("window.__cadStudioCapture.setMode('technical')")
                cdp.wait_for(
                    "window.__cadStudioCapture.getState().viewer?.renderer === 'webgl'",
                    timeout=10.0,
                    desc="Roundtrip back to technical WebGL 1 mode",
                )
                rt_info = cdp.evaluate(
                    "({ renderer: window.__cadStudioCapture.getState().viewer?.renderer, measureDisabled: Boolean(document.querySelector('#measure')?.disabled) })"
                )
                roundtrip = rt_info

            return {
                "path": str(out_path),
                "bytes": len(raw1),
                "sha256": sha1,
                "deterministic": deterministic,
                "width": cap1["width"],
                "height": cap1["height"],
                "render_ms": round(float(cap1.get("renderMs") or 0), 2),
                "mode": state["mode"],
                "renderer": (state.get("viewer") or {}).get("renderer"),
                "initial_renderer": (tech_state.get("viewer") or {}).get("renderer"),
                "technical": technical_info,
                "roundtrip": roundtrip,
                "exceptions": list(cdp.exceptions),
                "console_errors": list(cdp.console_errors),
                "http_errors": list(cdp.http_errors),
            }
        finally:
            _close_cdp_session(server, proc, cdp)


def capture_folding_table(
    out_dir: str | Path,
    *,
    width: int = 1920,
    height: int = 1080,
    poses: tuple[float, ...] = (0.0, 0.5, 1.0),
    record_webm: bool = True,
    webm_frames: int = 48,
    webm_fps: int = 24,
    include_technical: bool = True,
    verify_determinism: bool = True,
) -> dict:
    """Open Motion & live drafts, create the Folding planer table, run travel check, and export evidence."""
    browser = find_browser()
    if not browser:
        raise RuntimeError("No local Chrome or Edge browser installed.")
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="cad-folding-cap-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        home = root / "workspace"
        profile = root / "profile"
        home.mkdir()
        profile.mkdir()
        server = proc = cdp = None
        try:
            _session, server, proc, cdp, _target = _open_cdp_session(home, profile, browser)
            has_motion_btn = cdp.evaluate("Boolean(document.querySelector('#zenMotion'))")
            if not has_motion_btn:
                _click_nav(cdp, "zen")
                cdp.wait_for("Boolean(document.querySelector('#zenMotion'))", timeout=15.0, desc="#zenMotion button")
            cdp.evaluate("document.querySelector('#zenMotion').click()")
            cdp.wait_for(
                "Boolean(window.__cadStudioCapture && window.__cadStudioCapture.scope === 'motion' && document.querySelector('#zmNew') && !document.querySelector('dialog.zm')?.hasAttribute('aria-busy'))",
                timeout=15.0,
                desc="Motion dialog open and idle",
            )
            cdp.evaluate("document.querySelector('#zmNew').click()")
            cdp.wait_for(
                "Boolean(document.querySelector('#zmName') && document.querySelector('#zmKind') && document.querySelector('#zmCreate'))",
                timeout=10.0,
                desc="New draft form ready",
            )
            cdp.evaluate(
                """
                (() => {
                  const nameEl = document.querySelector('#zmName');
                  const kindEl = document.querySelector('#zmKind');
                  nameEl.value = 'folding-eval';
                  kindEl.value = 'folding';
                  document.querySelector('#zmCreate').click();
                })()
                """
            )
            cdp.wait_for(
                "window.__cadStudioCapture.getState().draft?.kind === 'folding' && Boolean(window.__cadStudioCapture.getState().viewer)",
                timeout=25.0,
                desc="Folding planer table draft loaded",
            )
            cdp.drain(0.3)
            study = cdp.evaluate("window.__cadStudioCapture.runStudy(901)", timeout=60.0)
            results: dict = {
                "study": {
                    "passed": bool(study.get("passed")),
                    "samples": study.get("samples"),
                    "interval_count": study.get("interval_count"),
                    "closure_error_mm": study.get("closure_error_mm"),
                    "tool_margin": study.get("tool_margin"),
                },
                "technical": [],
                "studio": [],
                "determinism": None,
                "webm": None,
            }

            if include_technical:
                cdp.evaluate("window.__cadStudioCapture.setMode('technical')")
                cdp.wait_for(
                    "window.__cadStudioCapture.getState().viewer?.renderer === 'webgl'",
                    timeout=10.0,
                    desc="Technical WebGL 1 mode",
                )
                for u in poses:
                    cdp.evaluate(f"window.__cadStudioCapture.setPose({float(u)})")
                    cdp.drain(0.1)
                    cap = cdp.evaluate("window.__cadStudioCapture.renderStill({ mime: 'image/png' })")
                    raw = _decode_data_url(cap["dataUrl"])
                    path = dest / f"folding-technical-u{int(round(u * 100)):03d}.png"
                    path.write_bytes(raw)
                    results["technical"].append({
                        "u": float(u),
                        "path": str(path),
                        "bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "width": cap["width"],
                        "height": cap["height"],
                    })

            cdp.evaluate("window.__cadStudioCapture.setMode('studio')")
            cdp.wait_for(
                "window.__cadStudioCapture.getState().viewer?.renderer === 'threejs-studio'",
                timeout=15.0,
                desc="Studio Three.js mode",
            )
            cdp.evaluate("window.__cadStudioCapture.setCamera('hero')")
            cdp.drain(0.2)
            for u in poses:
                cdp.evaluate(f"window.__cadStudioCapture.setPose({float(u)})")
                cdp.drain(0.1)
                cap = cdp.evaluate(
                    f"window.__cadStudioCapture.renderStill({{ width: {int(width)}, height: {int(height)}, mime: 'image/png', cameraPreset: 'hero' }})"
                )
                raw = _decode_data_url(cap["dataUrl"])
                path = dest / f"folding-studio-u{int(round(u * 100)):03d}.png"
                path.write_bytes(raw)
                results["studio"].append({
                    "u": float(u),
                    "path": str(path),
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "width": cap["width"],
                    "height": cap["height"],
                    "render_ms": round(float(cap.get("renderMs") or 0), 2),
                })

            if verify_determinism:
                cdp.evaluate("window.__cadStudioCapture.setPose(0.5)")
                c1 = cdp.evaluate(
                    f"window.__cadStudioCapture.renderStill({{ width: {int(width)}, height: {int(height)}, mime: 'image/png', cameraPreset: 'hero' }})"
                )
                c2 = cdp.evaluate(
                    f"window.__cadStudioCapture.renderStill({{ width: {int(width)}, height: {int(height)}, mime: 'image/png', cameraPreset: 'hero' }})"
                )
                h1 = hashlib.sha256(_decode_data_url(c1["dataUrl"])).hexdigest()
                h2 = hashlib.sha256(_decode_data_url(c2["dataUrl"])).hexdigest()
                results["determinism"] = {"u": 0.5, "sha1": h1, "sha2": h2, "match": h1 == h2}

            if record_webm:
                webm_res = cdp.evaluate(
                    f"window.__cadStudioCapture.recordWebm({{ frames: {int(webm_frames)}, fps: {int(webm_fps)}, width: 1280, height: 720, pingPong: true }})",
                    timeout=180.0,
                )
                raw_webm = base64.b64decode(webm_res["base64"])
                webm_path = dest / "folding-planer-table.webm"
                webm_path.write_bytes(raw_webm)
                results["webm"] = {
                    "path": str(webm_path),
                    "bytes": len(raw_webm),
                    "sha256": hashlib.sha256(raw_webm).hexdigest(),
                    "mime_type": webm_res["mimeType"],
                    "frames": webm_res["frames"],
                    "fps": webm_res["fps"],
                    "width": webm_res["width"],
                    "height": webm_res["height"],
                    "elapsed_ms": round(float(webm_res.get("elapsedMs") or 0), 1),
                    "header_hex": raw_webm[:4].hex(),
                }

            results["exceptions"] = list(cdp.exceptions)
            results["console_errors"] = list(cdp.console_errors)
            results["http_errors"] = list(cdp.http_errors)
            return results
        finally:
            _close_cdp_session(server, proc, cdp)


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture offline Studio render evaluation evidence.")
    parser.add_argument("--out", default="out/studio-eval", help="Output directory (keep outside Git)")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--frames", type=int, default=48)
    parser.add_argument("--no-webm", action="store_true")
    args = parser.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    workbench = capture_project_still(
        out_dir / "wood-workbench-studio-1080p.png",
        project_name="wood-workbench",
        project_kind="wood",
        width=args.width,
        height=args.height,
        camera="hero",
        mode="studio",
        also_technical_png=out_dir / "wood-workbench-technical.png",
        verify_determinism=True,
        verify_roundtrip=True,
    )
    folding = capture_folding_table(
        out_dir,
        width=args.width,
        height=args.height,
        record_webm=not args.no_webm,
        webm_frames=args.frames,
    )
    print(json.dumps({"workbench": workbench, "folding": folding}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
