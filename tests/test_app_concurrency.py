"""Concurrency tests ensuring station-profile does not stall session.lock."""

import json
import threading
import time
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import capabilities, machine
from workshop.app import Server, Session


class AppConcurrencyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="workshop app concurrency ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.projects.mkdir()

    def _post(self, server, payload):
        with closing(HTTPConnection(server.host, timeout=10)) as conn:
            conn.request(
                "POST",
                "/api",
                json.dumps(payload),
                headers={
                    "Authorization": "Bearer " + self.session.secret,
                    "Origin": "http://" + server.host,
                    "Content-Type": "application/json",
                },
            )
            res = conn.getresponse()
            return res.status, json.loads(res.read())

    def test_station_profile_does_not_block_concurrent_dashboard(self):
        started = threading.Event()
        release = threading.Event()
        expected_payload = {
            "summary_text": "Synthetic station profile",
            "demo": True,
            "tools": {},
        }
        profile_result = {}

        def blocking_profile(*, demo=False):
            self.assertTrue(demo)
            started.set()
            if not release.wait(timeout=10):
                raise TimeoutError("Timed out waiting for release event")
            return expected_payload

        with (
            patch.object(capabilities.adapt, "profile", side_effect=blocking_profile),
            Server(self.session, port=0) as server,
        ):
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()

            def run_station_profile():
                status, body = self._post(server, {"op": "station-profile"})
                profile_result["status"] = status
                profile_result["body"] = body

            worker = threading.Thread(target=run_station_profile, daemon=True)
            try:
                worker.start()
                self.assertTrue(
                    started.wait(timeout=5),
                    "station-profile did not enter capabilities.adapt.profile",
                )

                t0 = time.monotonic()
                dash_status, dash_body = self._post(server, {"op": "dashboard"})
                elapsed = time.monotonic() - t0

                self.assertEqual(dash_status, 200)
                self.assertIn("projects", dash_body)
                self.assertLess(elapsed, 2.0)
                self.assertTrue(
                    worker.is_alive(),
                    "station-profile finished before release event was set",
                )

                release.set()
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(profile_result["status"], 200)
                self.assertEqual(profile_result["body"], expected_payload)
            finally:
                release.set()
                worker.join(timeout=5)
                server.shutdown()
                server_thread.join(timeout=5)

    def test_station_profile_rejects_extra_keys_with_400(self):
        with (
            patch.object(capabilities.adapt, "profile") as profile_mock,
            Server(self.session, port=0) as server,
        ):
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            try:
                for payload in (
                    {"op": "station-profile", "extra": 1},
                    {"op": "station-profile", "demo": True},
                ):
                    with self.subTest(payload=payload):
                        status, body = self._post(server, payload)
                        self.assertEqual(status, 400)
                        self.assertIn("Station profile accepts no options", body["error"])
                profile_mock.assert_not_called()
            finally:
                server.shutdown()
                server_thread.join(timeout=5)
