"""Wood shop packets must stay current across live, Studio and static use."""

import json
import os
import threading
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, cutting, intent, packet, packet_params, wood
from workshop.review import records


class PacketValidationTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="shop packet ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def project(self, family="dowel"):
        return core.new_project("wood", "packet-" + family, base=self.root, family=family)

    def test_warm_checks_reject_same_timestamp_changes_and_recover(self):
        p = self.project()
        cfg = p / "src" / "cutting.toml"
        cfg.write_bytes(b"kerf_mm = 3\n")
        rev, _ = wood.build(p)
        cut, _ = cutting.build(p)
        intent.create(records.read(p), {}, ["step.x_mm"])
        lock = p / "intent.json"
        bad = json.loads(lock.read_bytes())
        bad["rules"]["step.x_mm"] += 1
        with (
            patch.object(intent, "enforce", wraps=intent.enforce) as enforce,
            patch.object(cutting, "layouts", wraps=cutting.layouts) as layouts,
            packet.Server(p) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()

            def get(route):
                conn = HTTPConnection(server.host, timeout=10)
                try:
                    conn.request("GET", route)
                    resp = conn.getresponse()
                    return resp.status, resp.read()
                finally:
                    conn.close()

            try:
                bundle = server.current_bundle()
                dest, _ = packet.write_packet(p)
                offline = (dest / "shop-packet.html").read_bytes()
                self.assertNotIn(b"/api/revision", offline)
                self.assertEqual(get("/shop-packet.html")[0], 200)
                self.assertEqual((enforce.call_count, layouts.call_count), (1, 1))
                for path, changed in (
                    (cfg, b"kerf_mm = 4\n"),
                    (lock, (json.dumps(bad, indent=2) + "\n").encode()),
                    (cut / "shop.csv", None),
                    (rev / "panels.csv", None),
                ):
                    with self.subTest(file=path.name):
                        data, st = path.read_bytes(), path.stat()
                        replacement = changed or b"!" + data[1:]
                        self.assertEqual(len(replacement), len(data))
                        path.write_bytes(replacement)
                        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
                        try:
                            for route in ("/api/revision", "/shop-packet.html", "/shop.csv"):
                                status, body = get(route)
                                self.assertEqual(status, 409)
                                self.assertIn(b"Packet blocked", body)
                            with self.assertRaises(ValueError):
                                packet.write_packet(p)
                            with self.assertRaises(ValueError):
                                packet.packet_payload(p, bundle=bundle)
                            self.assertEqual(list((p / "out").glob("view-*")), [dest])
                            self.assertEqual((dest / "shop-packet.html").read_bytes(), offline)
                        finally:
                            path.write_bytes(data)
                        self.assertEqual(get("/shop-packet.html")[0], 200)
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_only_latest_plan_can_pass_and_overrides_are_replayed(self):
        p = self.project("dado")
        wood.build(p)
        self.assertIsNone(packet.collect(p)["cutting"])
        cutting.build(p)
        latest, report = cutting.build(p, kerf_mm=4)
        self.assertIn("Cut Plan", packet.render_index(packet.collect(p)))
        checks = latest / "checks.json"
        report["overrides"]["kerf_mm"] = 5
        checks.write_text(json.dumps(report), encoding="utf8")
        with self.assertRaises(ValueError):
            packet.collect(p)
        cutting.build(p)
        wood.build(p)
        with self.assertRaisesRegex(ValueError, "Different build"):
            packet.collect(p)

    def test_static_publication_rechecks_inputs_after_rendering(self):
        p = self.project()
        wood.build(p)
        cutting.build(p)
        render = packet.render_shop_packet

        def change_during_render(bundle):
            html = render(bundle)
            (p / "src" / "cutting.toml").write_bytes(b"kerf_mm = 7\n")
            return html

        with patch.object(packet, "render_shop_packet", change_during_render):
            with self.assertRaises(ValueError):
                packet.write_packet(p)
        self.assertFalse(list((p / "out").glob("view-*")))

    def test_failed_rebuild_preserves_design_and_all_published_files(self):
        p = core.new_project(
            "wood", "packet-bench", base=self.root, family="bench", units="mm"
        )
        master = p / "design.toml"
        text = master.read_text(encoding="utf8").replace("width_mm = 1371.6", 'width_mm = "=w"')
        master.write_text(text + "\n[params]\nw = 1371.6\n", encoding="utf8")
        (p / "src" / "cutting.toml").write_bytes(b"board_lengths_mm = [1684.1]\n")
        wood.build(p)
        cutting.build(p)
        intent.create(records.read(p), {}, ["step.x_mm"])

        def snapshot():
            return {f: records.sha(f.read_bytes()) for f in p.rglob("*") if f.is_file()}

        before = snapshot()
        for width, reason in ((1372.6, "Correction required"), (1771.6, "board_lengths_mm")):
            with self.assertRaisesRegex(ValueError, reason):
                packet_params.stage_edit(p, {"w": width})
            self.assertEqual(snapshot(), before)
