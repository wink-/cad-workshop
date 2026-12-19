"""Tests for opt-in Supabase cloud sync (loopback mock HTTP server, zero external deps)."""

import argparse
import base64
import hashlib
import http.server
import io
import json
import os
import socket
import subprocess
import threading
import unittest
import urllib.parse
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import fixtures
from workshop import cloud_sync, core
from workshop.arsenal import store as arsenal_store
from workshop.catalog import ledger as catalog_ledger
from workshop.catalog import records as catalog_records

TEST_USER_ID = "11111111-2222-3333-4444-555555555555"
TEST_ANON_KEY = "sb_publishable_test_anon_key_123456"


def _make_fake_jwt(sub: str = TEST_USER_ID) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode("ascii").rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "role": "authenticated"}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return f"{header}.{payload}.sig_placeholder"


TEST_JWT = _make_fake_jwt()


class _MockSupabaseState:
    def __init__(self):
        self.lock = threading.Lock()
        self.tables = {
            "cad_projects": {},
            "cad_catalog_events": {},
            "cad_arsenal_items": {},
            "cad_packets": {},
        }
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.requests: list[tuple[str, str]] = []
        self.forced_status: int | None = None
        self.forced_message: str = ""


def _make_handler(state: _MockSupabaseState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _send_json(self, code: int, payload) -> None:
            raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def _check_auth(self) -> bool:
            if self.headers.get("apikey") != TEST_ANON_KEY:
                self._send_json(401, {"message": "Invalid API key"})
                return False
            if self.headers.get("Authorization") != f"Bearer {TEST_JWT}":
                self._send_json(401, {"message": "Unauthorized"})
                return False
            return True

        def _maybe_forced_error(self) -> bool:
            if state.forced_status is not None:
                self._send_json(state.forced_status, {"message": state.forced_message})
                return True
            return False

        def do_GET(self):  # noqa: N802
            with state.lock:
                state.requests.append(("GET", self.path))
                if self._maybe_forced_error():
                    return
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlsplit(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if parsed.path.startswith("/rest/v1/"):
                    table = parsed.path.removeprefix("/rest/v1/")
                    if table not in state.tables:
                        self._send_json(404, {"message": "Unknown table"})
                        return
                    rows = list(state.tables[table].values())
                    if "user_id" in qs:
                        uid = qs["user_id"][0].removeprefix("eq.")
                        rows = [r for r in rows if r.get("user_id") == uid]
                    if "project_name" in qs:
                        pname = qs["project_name"][0].removeprefix("eq.")
                        rows = [r for r in rows if r.get("project_name") == pname]
                    if table == "cad_catalog_events":
                        rows.sort(key=lambda r: (r.get("created_at", ""), r["event_id"]))
                    self._send_json(200, rows)
                    return
                if parsed.path.startswith("/storage/v1/object/cad-packets/"):
                    obj_key = parsed.path.removeprefix("/storage/v1/object/cad-packets/")
                    entry = state.blobs.get(obj_key)
                    if entry is None:
                        self._send_json(404, {"message": "Object not found"})
                        return
                    data, ctype = entry
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._send_json(404, {"message": "Not found"})

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            with state.lock:
                state.requests.append(("POST", self.path))
                if self._maybe_forced_error():
                    return
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path.startswith("/rest/v1/"):
                    table = parsed.path.removeprefix("/rest/v1/")
                    if table not in state.tables:
                        self._send_json(404, {"message": "Unknown table"})
                        return
                    rows = json.loads(body.decode("utf-8"))
                    for row in rows:
                        if table == "cad_projects":
                            pk = (row["user_id"], row["project_name"])
                        elif table == "cad_catalog_events":
                            pk = (row["user_id"], row["event_id"])
                            row.setdefault("created_at", datetime.now(UTC).isoformat())
                        elif table == "cad_arsenal_items":
                            pk = (row["user_id"], row["item_id"])
                        elif table == "cad_packets":
                            pk = (row["user_id"], row["project_name"], row["packet_key"])
                        else:
                            self._send_json(400, {"message": "Unsupported table"})
                            return
                        if (
                            table == "cad_catalog_events"
                            and "ignore-duplicates" in self.headers.get("Prefer", "")
                            and pk in state.tables[table]
                        ):
                            continue
                        state.tables[table][pk] = row
                    self._send_json(201, None)
                    return
                if parsed.path.startswith("/storage/v1/object/cad-packets/"):
                    obj_key = parsed.path.removeprefix("/storage/v1/object/cad-packets/")
                    ctype = self.headers.get("Content-Type", "application/octet-stream")
                    state.blobs[obj_key] = (body, ctype)
                    self._send_json(200, {"Key": f"cad-packets/{obj_key}"})
                    return
                self._send_json(404, {"message": "Not found"})

        def do_DELETE(self):  # noqa: N802
            with state.lock:
                state.requests.append(("DELETE", self.path))
                if self._maybe_forced_error():
                    return
                if not self._check_auth():
                    return
                parsed = urllib.parse.urlsplit(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if parsed.path == "/rest/v1/cad_catalog_events":
                    uid = qs.get("user_id", [""])[0].removeprefix("eq.")
                    eids_raw = qs.get("event_id", [""])[0]
                    if eids_raw.startswith("in.(") and eids_raw.endswith(")"):
                        eids = set(eids_raw[4:-1].split(","))
                        for eid in eids:
                            state.tables["cad_catalog_events"].pop((uid, eid), None)
                    self._send_json(200, None)
                    return
                self._send_json(404, {"message": "Not found"})

    return Handler


def _run_cli(root: Path, argv: list[str]) -> tuple[int, str]:
    parser = argparse.ArgumentParser(prog="cad")
    sub = parser.add_subparsers(dest="command", required=True)
    cloud_sync.register(sub)
    args = parser.parse_args(["cloud-sync", *argv])
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cloud_sync.run(args, root=root)
    return rc, buf.getvalue()


def _create_sample_project(
    root: Path,
    name: str = "bracket",
    *,
    thickness: float = 4.0,
    src_toml: str = "offset_mm = 12.5\n",
    svg_bytes: bytes = b"<svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg>\n",
    glb_bytes: bytes = b"glTF\x02\x00\x00\x00\x10\x00\x00\x00",
    revision: str = "build-20261217-120000-000000Z",
) -> Path:
    proj = root / "projects" / name
    (proj / "src").mkdir(parents=True, exist_ok=True)
    (proj / "design.toml").write_text(
        f'name = "{name}"\nkind = "part"\npart = "spacer"\nhardware = "M4"\n\n[dimensions]\nthickness_mm = {thickness}\n',
        encoding="utf-8",
    )
    if src_toml is not None:
        (proj / "src" / "params.toml").write_text(src_toml, encoding="utf-8")
    out_rev = proj / "out" / revision
    out_rev.mkdir(parents=True, exist_ok=True)
    if svg_bytes is not None:
        (out_rev / "review.svg").write_bytes(svg_bytes)
    if glb_bytes is not None:
        (out_rev / "model.glb").write_bytes(glb_bytes)
    return proj


def _add_catalog_event(root: Path, lot: str = "lot-a1") -> None:
    db = root / ".cad" / "catalog.sqlite3"
    ev = catalog_ledger.event(
        "receive",
        id="M4",
        lot=lot,
        location="bin-A1",
        quantity=25,
        offcut=False,
    )
    catalog_ledger.load(db, catalog_records.builtin(), [ev])


def _add_arsenal_items(root: Path) -> None:
    arsenal_store.upsert_hardware(
        root,
        {
            "id": "swivel-caster-50",
            "name": "50mm Swivel Caster",
            "category": "caster",
            "verification": "datasheet",
            "solves": "Rollable shop bench base with lock",
            "dimensions": {"wheel_diameter_mm": 50.0, "height_rolling_mm": 72.0},
            "evidence": ["Manufacturer datasheet table"],
        },
    )
    arsenal_store.upsert_pattern(
        root,
        {
            "id": "rolling-base-pattern",
            "name": "Rolling Bench Base",
            "solves": "Keep mobile benches rigid under load",
            "mechanism": "corner-plate-casters",
            "summary": "Mount four swivel casters on reinforced corner blocks.",
            "uses": ["swivel-caster-50"],
        },
    )


class GitMetadataTests(unittest.TestCase):
    def test_metadata_requires_a_successful_untracked_check_inside_git(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = ".cad/state.json"
            (root / ".git").mkdir()
            with patch.object(subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, b"")
                cloud_sync._check_not_git_tracked(root, name)
                run.return_value = subprocess.CompletedProcess([], 0, name.encode() + b"\0")
                with self.assertRaisesRegex(cloud_sync.CloudSyncError, "tracked Git file"):
                    cloud_sync._check_not_git_tracked(root, name)
                run.return_value = subprocess.CompletedProcess([], 128, b"")
                with self.assertRaisesRegex(cloud_sync.CloudSyncError, "verify Git"):
                    cloud_sync._check_not_git_tracked(root, name)
                run.side_effect = OSError("test launch failure")
                with self.assertRaisesRegex(cloud_sync.CloudSyncError, "verify Git"):
                    cloud_sync._check_not_git_tracked(root, name)


class CloudSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="cad-cloud-sync-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.ws_a = self.base / "ws-a"
        self.ws_b = self.base / "ws-b"
        for ws in (self.ws_a, self.ws_b):
            ws.mkdir()
            (ws / ".cad").mkdir()
            (ws / "projects").mkdir()

        self.server_state = _MockSupabaseState()
        self.httpd = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), _make_handler(self.server_state)
        )
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

        # Isolate OS keychain per test in memory so real user credentials are never touched.
        self.keychain: dict[str, str] = {}

        def fake_keychain(action: str, account: str, token: str | None = None):
            if action == "put":
                assert token is not None
                self.keychain[account] = token
                return None
            if action == "get":
                return self.keychain.get(account)
            if action == "remove":
                self.keychain.pop(account, None)
                return None
            return None

        self.enterContext(patch.object(cloud_sync, "_keychain_access", side_effect=fake_keychain))
        self.enterContext(patch.dict(os.environ, {}, clear=False))
        os.environ.pop("CAD_SUPABASE_TOKEN", None)
        os.environ.pop("CAD_VAULT_PASSPHRASE", None)
        os.environ.pop("CAD_SYNC_PASSPHRASE", None)

    def _init_ws(self, ws: Path) -> dict:
        return cloud_sync.init_sync(
            ws,
            url=self.url,
            anon_key=TEST_ANON_KEY,
            token=TEST_JWT,
        )

    def test_unconfigured_status_makes_zero_network_calls(self):
        with patch.object(
            cloud_sync.urllib.request, "urlopen", side_effect=AssertionError("network forbidden")
        ):
            rc, out = _run_cli(self.ws_a, ["status", "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertFalse(data["configured"])
            self.assertEqual(data["status"], "unconfigured")

            rc_push, out_push = _run_cli(self.ws_a, ["push", "--json"])
            self.assertEqual(rc_push, 1)
            self.assertEqual(json.loads(out_push)["status"], "unconfigured")
        self.assertEqual(self.server_state.requests, [])

    def test_config_and_token_storage_and_symlinks(self):
        res = self._init_ws(self.ws_a)
        self.assertTrue(res["ok"])
        self.assertEqual(res["user_id"], TEST_USER_ID)
        self.assertEqual(res["token_storage"], "keychain")

        cfg_raw = json.loads((self.ws_a / ".cad" / "cloud_sync.json").read_text(encoding="utf-8"))
        self.assertEqual(set(cfg_raw), {"schema", "url", "anon_key", "user_id", "token_storage"})
        self.assertNotIn(TEST_JWT, json.dumps(cfg_raw))

        if os.name == "posix":
            mode = (self.ws_a / ".cad" / "cloud_sync.json").stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

        # Logout clears keychain token
        rc, out = _run_cli(self.ws_a, ["logout", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("keychain", json.loads(out)["cleared"])
        self.assertFalse(cloud_sync.status(self.ws_a)["authenticated"])

        # Fallback encrypted + plaintext 0600 token file when keychain unavailable
        with patch.object(
            cloud_sync, "_keychain_access", side_effect=cloud_sync._KeychainUnavailable("no store")
        ):
            with self.assertRaises(cloud_sync.CloudSyncError):
                cloud_sync.init_sync(self.ws_a, url=self.url, anon_key=TEST_ANON_KEY, token=TEST_JWT)

            with patch.dict(os.environ, {"CAD_VAULT_PASSPHRASE": "test-passphrase-123"}):
                enc_res = cloud_sync.init_sync(
                    self.ws_a, url=self.url, anon_key=TEST_ANON_KEY, token=TEST_JWT
                )
                self.assertEqual(enc_res["token_storage"], "encrypted_file")
                tfile = self.ws_a / ".cad" / "cloud_sync.token"
                self.assertTrue(json.loads(tfile.read_text(encoding="utf-8"))["encrypted"])
                self.assertNotIn(TEST_JWT, tfile.read_text(encoding="utf-8"))
                tok, src = cloud_sync.load_token(self.ws_a, cloud_sync.load_config(self.ws_a))
                self.assertEqual((tok, src), (TEST_JWT, "encrypted_file"))

            # Plaintext opt-in 0600 fallback
            plain_res = cloud_sync.init_sync(
                self.ws_a,
                url=self.url,
                anon_key=TEST_ANON_KEY,
                token=TEST_JWT,
                allow_file_fallback=True,
            )
            self.assertEqual(plain_res["token_storage"], "file")
            tok, src = cloud_sync.load_token(self.ws_a, cloud_sync.load_config(self.ws_a))
            self.assertEqual((tok, src), (TEST_JWT, "file"))

        # Reject non-loopback plain http://
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.validate_supabase_url("http://example.supabase.co")

    def test_strict_portable_allowlist_and_secret_rejection(self):
        # Allowlist unit checks
        self.assertTrue(cloud_sync.is_portable_path("projects/bracket/design.toml"))
        self.assertTrue(cloud_sync.is_portable_path("projects/bracket/src/params.toml"))
        self.assertTrue(
            cloud_sync.is_portable_path("projects/bracket/out/build-20261217-120000-000000Z/review.svg")
        )
        self.assertTrue(
            cloud_sync.is_portable_path("projects/bracket/out/build-20261217-120000-000000Z/model.glb")
        )
        self.assertTrue(cloud_sync.is_portable_path("arsenal/hardware.toml"))
        self.assertTrue(cloud_sync.is_portable_path("arsenal/patterns.toml"))

        for blocked in (
            ".cad/machine.json",
            ".cad/render.json",
            ".cad/reports/fleet.json",
            ".cad/cloud_sync.json",
            ".cad/cloud_sync.token",
            "profiles/local/printer.toml",
            "projects/bracket/references/scan.jpg",
            "projects/bracket/out/build-20261217-120000-000000Z/checks.json",
            "projects/bracket/out/build-20261217-120000-000000Z/model.step",
            "projects/bracket/.git/config",
            "projects/bracket/src/../secret.toml",
        ):
            self.assertFalse(cloud_sync.is_portable_path(blocked), blocked)

        # Populate non-portable station files alongside a valid project and verify push ignores them
        self._init_ws(self.ws_a)
        _create_sample_project(self.ws_a, "bracket")
        (self.ws_a / ".cad" / "machine.json").write_text('{"printer":"secret-printer"}\n', encoding="utf-8")
        (self.ws_a / ".cad" / "reports").mkdir()
        (self.ws_a / ".cad" / "reports" / "fleet.json").write_text('{"host":"local"}\n', encoding="utf-8")
        (self.ws_a / "profiles" / "local").mkdir(parents=True)
        (self.ws_a / "profiles" / "local" / "my-printer.toml").write_text("nozzle = 0.4\n", encoding="utf-8")
        (self.ws_a / "projects" / "bracket" / "references").mkdir()
        (self.ws_a / "projects" / "bracket" / "references" / "photo.png").write_bytes(b"PNGDATA")
        rev_dir = self.ws_a / "projects" / "bracket" / "out" / "build-20261217-120000-000000Z"
        (rev_dir / "checks.json").write_text('{"local_path":"private"}\n', encoding="utf-8")
        (rev_dir / "model.step").write_text("ISO-10303-21;", encoding="utf-8")

        res = cloud_sync.push(self.ws_a)
        self.assertEqual(res["pushed_projects"], ["bracket"])
        self.assertEqual(res["uploaded_packets"], 2)
        pkt_keys = {k[2] for k in self.server_state.tables["cad_packets"]}
        self.assertEqual(pkt_keys, {"review.svg", "model.glb"})

        # Reject accidental credential or machine path inside a portable file
        fake_key = "sk-" + "proj-" + ("a" * 20)
        (self.ws_a / "projects" / "bracket" / "src" / "params.toml").write_text(
            f'token = "{fake_key}"\n', encoding="utf-8"
        )
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.push(self.ws_a)

        fake_home = "C:\\Users" + "\\alice\\secret"
        (self.ws_a / "projects" / "bracket" / "src" / "params.toml").write_text(
            f'note = "{fake_home}"\n', encoding="utf-8"
        )
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.push(self.ws_a)

    def test_push_pull_roundtrip_and_project_scoping(self):
        self._init_ws(self.ws_a)
        self._init_ws(self.ws_b)

        _create_sample_project(self.ws_a, "bracket", thickness=5.5)
        _create_sample_project(self.ws_a, "plate", thickness=2.0)
        _add_catalog_event(self.ws_a, "lot-a1")
        _add_arsenal_items(self.ws_a)

        # Dry run leaves remote untouched
        dry = cloud_sync.push(self.ws_a, dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["pushed_projects"], ["bracket", "plate"])
        self.assertEqual(len(self.server_state.tables["cad_projects"]), 0)

        # Scoped push only pushes `bracket`, not `plate` or catalog/arsenal
        scoped = cloud_sync.push(self.ws_a, project="bracket")
        self.assertEqual(scoped["pushed_projects"], ["bracket"])
        self.assertEqual(list(self.server_state.tables["cad_projects"]), [(TEST_USER_ID, "bracket")])
        self.assertEqual(len(self.server_state.tables["cad_catalog_events"]), 0)

        # Full push pushes `plate`, catalog, and arsenal
        full = cloud_sync.push(self.ws_a)
        self.assertEqual(full["pushed_projects"], ["plate"])
        self.assertEqual(full["pushed_catalog_events"], 1)
        self.assertEqual(sorted(full["pushed_arsenal_items"]), ["rolling-base-pattern", "swivel-caster-50"])

        # Pull into fresh workspace B
        pulled = cloud_sync.pull(self.ws_b)
        self.assertTrue(pulled["ok"])
        self.assertEqual(pulled["pulled_projects"], ["bracket", "plate"])
        self.assertEqual(pulled["pulled_catalog_events"], 1)
        self.assertEqual(sorted(pulled["pulled_arsenal_items"]), ["rolling-base-pattern", "swivel-caster-50"])

        # Verify files & databases match on workspace B
        self.assertEqual(
            (self.ws_b / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
            (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            (self.ws_b / "projects" / "bracket" / "src" / "params.toml").read_text(encoding="utf-8"),
            (self.ws_a / "projects" / "bracket" / "src" / "params.toml").read_text(encoding="utf-8"),
        )
        rev = "build-20261217-120000-000000Z"
        self.assertEqual(
            (self.ws_b / "projects" / "bracket" / "out" / rev / "model.glb").read_bytes(),
            (self.ws_a / "projects" / "bracket" / "out" / rev / "model.glb").read_bytes(),
        )
        cat_b = catalog_ledger.load(self.ws_b / ".cad" / "catalog.sqlite3", catalog_records.builtin())
        self.assertEqual(len(cat_b.events), 1)
        self.assertEqual(cat_b.lots["lot-a1"]["quantity"], 25)
        hw_b, pat_b = arsenal_store.load_workspace(self.ws_b)
        self.assertIn("swivel-caster-50", hw_b)
        self.assertIn("rolling-base-pattern", pat_b)

    def test_three_way_conflict_detection_and_resolution(self):
        self._init_ws(self.ws_a)
        self._init_ws(self.ws_b)
        _create_sample_project(self.ws_a, "bracket", thickness=4.0)
        cloud_sync.push(self.ws_a)
        cloud_sync.pull(self.ws_b)

        # Both workspaces modify `bracket` independently from baseline
        _create_sample_project(self.ws_b, "bracket", thickness=6.0)
        cloud_sync.push(self.ws_b)

        _create_sample_project(self.ws_a, "bracket", thickness=8.0)
        local_before = (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8")
        state_before = (self.ws_a / ".cad" / "cloud_sync_state.json").read_text(encoding="utf-8")

        # Push fails safely with conflict details and leaves state untouched
        with self.assertRaises(cloud_sync.CloudSyncConflictError) as ctx:
            cloud_sync.push(self.ws_a)
        self.assertEqual(ctx.exception.conflicts[0]["kind"], "project")
        self.assertEqual(ctx.exception.conflicts[0]["id"], "bracket")
        self.assertEqual(
            (self.ws_a / ".cad" / "cloud_sync_state.json").read_text(encoding="utf-8"),
            state_before,
        )

        # CLI pull without --resolve exits 1 with JSON conflict payload and preserves local edits
        rc, out = _run_cli(self.ws_a, ["pull", "--json"])
        self.assertEqual(rc, 1)
        err_payload = json.loads(out)
        self.assertEqual(err_payload["status"], "conflict")
        self.assertEqual(
            (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
            local_before,
        )

        # Resolve in favor of local via push --resolve local
        rc_res, out_res = _run_cli(self.ws_a, ["push", "--resolve", "local", "--json"])
        self.assertEqual(rc_res, 0)
        self.assertEqual(json.loads(out_res)["pushed_projects"], ["bracket"])

        # Now B edits again and pushes, and A resolves in favor of remote via pull --resolve remote
        _create_sample_project(self.ws_b, "bracket", thickness=9.5)
        cloud_sync.push(self.ws_b, resolve="local")

        _create_sample_project(self.ws_a, "bracket", thickness=11.0)
        res_pull = cloud_sync.pull(self.ws_a, resolve="remote")
        self.assertEqual(res_pull["pulled_projects"], ["bracket"])
        self.assertIn(
            "thickness_mm = 9.5",
            (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
        )

    def test_packet_sha256_deduplication(self):
        self._init_ws(self.ws_a)
        shared_glb = b"glTF\x02\x00\x00\x00" + b"identical-mesh-bytes" * 10
        shared_svg = b"<svg xmlns='http://www.w3.org/2000/svg'><circle r='5'/></svg>\n"
        _create_sample_project(self.ws_a, "part-one", svg_bytes=shared_svg, glb_bytes=shared_glb)

        first = cloud_sync.push(self.ws_a)
        self.assertEqual(first["uploaded_packets"], 2)
        self.assertEqual(first["deduplicated_packets"], 0)
        storage_posts_after_first = sum(
            1 for m, p in self.server_state.requests if m == "POST" and "/storage/v1/object/" in p
        )
        self.assertEqual(storage_posts_after_first, 2)

        # Re-pushing unchanged project skips both uploads and metadata writes
        second = cloud_sync.push(self.ws_a)
        self.assertEqual(second["uploaded_packets"], 0)
        self.assertEqual(second["packet_records_updated"], 0)
        self.assertEqual(second["deduplicated_packets"], 2)

        # Second project with identical packet bytes skips storage blob upload via sha256 dedup
        _create_sample_project(self.ws_a, "part-two", svg_bytes=shared_svg, glb_bytes=shared_glb)
        third = cloud_sync.push(self.ws_a)
        self.assertEqual(third["uploaded_packets"], 0)
        self.assertEqual(third["packet_records_updated"], 2)
        self.assertEqual(third["deduplicated_packets"], 4)
        storage_posts_after_third = sum(
            1 for m, p in self.server_state.requests if m == "POST" and "/storage/v1/object/" in p
        )
        self.assertEqual(storage_posts_after_third, 2)

    def test_auto_pause_540_503_and_offline_preserve_local_state(self):
        self._init_ws(self.ws_a)
        _create_sample_project(self.ws_a, "bracket", thickness=4.0)
        cloud_sync.push(self.ws_a)

        _create_sample_project(self.ws_a, "bracket", thickness=7.0)
        state_before = (self.ws_a / ".cad" / "cloud_sync_state.json").read_text(encoding="utf-8")
        design_before = (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8")

        for code in (540, 503):
            self.server_state.forced_status = code
            self.server_state.forced_message = "Project is paused"
            rc, out = _run_cli(self.ws_a, ["push", "--json"])
            self.assertEqual(rc, 1)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "paused")
            self.assertEqual(payload["http_status"], code)
            self.assertIn("Resume", payload["error"])
            self.assertEqual(
                (self.ws_a / ".cad" / "cloud_sync_state.json").read_text(encoding="utf-8"),
                state_before,
            )
            self.assertEqual(
                (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
                design_before,
            )

        # Offline connection refused (unused loopback port)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        cfg_path = self.ws_a / ".cad" / "cloud_sync.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["url"] = f"http://127.0.0.1:{closed_port}"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        with patch.dict(os.environ, {"CAD_SUPABASE_TOKEN": TEST_JWT}):
            rc, out = _run_cli(self.ws_a, ["pull", "--json"])
            self.assertEqual(rc, 1)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "offline")
            self.assertEqual(
                (self.ws_a / ".cad" / "cloud_sync_state.json").read_text(encoding="utf-8"),
                state_before,
            )
            self.assertEqual(
                (self.ws_a / "projects" / "bracket" / "design.toml").read_text(encoding="utf-8"),
                design_before,
            )

    def test_supabase_schema_sql_structure(self):
        schema_path = Path(__file__).resolve().parent.parent / "deploy" / "supabase-schema.sql"
        self.assertTrue(schema_path.is_file())
        sql = schema_path.read_text(encoding="utf-8")
        for table in (
            "cad_projects",
            "cad_catalog_events",
            "cad_arsenal_items",
            "cad_packets",
        ):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS public.{table}", sql)
            self.assertIn(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY", sql)
        self.assertIn("auth.uid() = user_id", sql)
        self.assertIn("cad-packets", sql)
        self.assertIn("storage.foldername(name)", sql)
        self.assertIn("ON CONFLICT (id) DO UPDATE", sql)

    def test_catalog_and_arsenal_conflicts_and_dry_run_and_env_token(self):
        with patch.dict(os.environ, {"CAD_SUPABASE_TOKEN": TEST_JWT}):
            with patch.object(
                cloud_sync, "_keychain_access", side_effect=cloud_sync._KeychainUnavailable("no store")
            ):
                init_a = cloud_sync.init_sync(self.ws_a, url=self.url, anon_key=TEST_ANON_KEY)
                self.assertEqual(init_a["token_storage"], "env")
                self.assertFalse((self.ws_a / ".cad" / "cloud_sync.token").exists())

                init_b = cloud_sync.init_sync(self.ws_b, url=self.url, anon_key=TEST_ANON_KEY)
                self.assertEqual(init_b["token_storage"], "env")

                _add_catalog_event(self.ws_a, "lot-a1")
                _add_arsenal_items(self.ws_a)
                cloud_sync.push(self.ws_a)

                # Dry-run pull on B should report planned changes without creating files
                dry_pull = cloud_sync.pull(self.ws_b, dry_run=True)
                self.assertTrue(dry_pull["dry_run"])
                self.assertEqual(dry_pull["pulled_catalog_events"], 1)
                self.assertFalse((self.ws_b / ".cad" / "catalog.sqlite3").exists())

                cloud_sync.pull(self.ws_b)

                # Diverge both catalog and arsenal on A and B
                _add_catalog_event(self.ws_b, "lot-b2")
                arsenal_store.upsert_hardware(
                    self.ws_b,
                    {
                        "id": "swivel-caster-50",
                        "name": "50mm Swivel Caster (B)",
                        "category": "caster",
                        "verification": "datasheet",
                        "solves": "Rollable shop bench base from B",
                        "dimensions": {"wheel_diameter_mm": 50.0, "height_rolling_mm": 74.0},
                        "evidence": ["Measured on B"],
                    },
                    allow_update=True,
                )
                cloud_sync.push(self.ws_b)

                _add_catalog_event(self.ws_a, "lot-a2")
                arsenal_store.upsert_hardware(
                    self.ws_a,
                    {
                        "id": "swivel-caster-50",
                        "name": "50mm Swivel Caster (A)",
                        "category": "caster",
                        "verification": "datasheet",
                        "solves": "Rollable shop bench base from A",
                        "dimensions": {"wheel_diameter_mm": 50.0, "height_rolling_mm": 76.0},
                        "evidence": ["Measured on A"],
                    },
                    allow_update=True,
                )

                with self.assertRaises(cloud_sync.CloudSyncConflictError) as ctx:
                    cloud_sync.push(self.ws_a)
                kinds = {(c["kind"], c["id"]) for c in ctx.exception.conflicts}
                self.assertEqual(
                    kinds,
                    {("catalog", "catalog_events"), ("arsenal", "swivel-caster-50")},
                )

                # Resolve via pull --resolve remote
                resolved = cloud_sync.pull(self.ws_a, resolve="remote")
                self.assertEqual(resolved["catalog_action"], "apply_remote")
                self.assertEqual(resolved["pulled_arsenal_items"], ["swivel-caster-50"])
                cat_a = catalog_ledger.load(
                    self.ws_a / ".cad" / "catalog.sqlite3", catalog_records.builtin()
                )
                self.assertIn("lot-b2", cat_a.lots)
                self.assertNotIn("lot-a2", cat_a.lots)
                hw_a, _ = arsenal_store.load_workspace(self.ws_a)
                self.assertEqual(hw_a["swivel-caster-50"]["name"], "50mm Swivel Caster (B)")

    def test_linked_config_rejected(self):
        self._init_ws(self.ws_a)
        target = self.base / "outside.json"
        target.write_text('{"schema":1}', encoding="utf-8")
        cfg = self.ws_a / ".cad" / "cloud_sync.json"
        cfg.unlink()
        fixtures.link_path(cfg, target)
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.load_config(self.ws_a)

    def test_privacy_checks_pass_on_owned_files(self):
        from setup import privacy

        repo = Path(__file__).resolve().parent.parent
        for rel in (
            "workshop/cloud_sync.py",
            "deploy/supabase-schema.sql",
            "tests/test_cloud_sync.py",
        ):
            privacy.verify_text((repo / rel).read_bytes())


if __name__ == "__main__":
    unittest.main()
