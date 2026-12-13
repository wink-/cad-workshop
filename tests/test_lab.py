import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from workshop.lab import campaign, fixtures, release, report, score, station, watch
from workshop.review.records import sha


class Research(TestCase):
    def test_discover_and_change(self):
        def get(path):
            if path.startswith("search"):
                return {
                    "items": [
                        {
                            "full_name": "demo/Tool",
                            "pushed_at": "today",
                            "license": None,
                        }
                    ]
                }
            return {
                "tag_name": "v" + release.VERSION,
                "published_at": "today",
                "assets": [
                    {"name": release.PACKAGE, "digest": "sha256:" + release.DIGEST}
                ],
            }

        feed = watch.scan([], "blender", get)
        self.assertEqual(feed["discoveries"][0]["repository"], "demo/tool")
        self.assertFalse(watch.diff(feed)[0]["review"])
        other = deepcopy(feed)
        other["releases"][release.REPO]["digests"].clear()
        self.assertEqual(len(watch.diff(other, feed)[0]["review"]), 2)
        other["releases"][release.REPO]["tag"] = "v999"
        self.assertIn("New release", watch.diff(other, feed)[0]["review"])
        self.assertFalse(watch.diff(feed, feed)[0]["review"])

    def test_bad_watch(self):
        with self.assertRaises(ValueError):
            watch.scan(["../../secrets"], "cad")
        with self.assertRaises(ValueError):
            watch.scan([], "x+y")

        def offline(path):
            raise OSError()

        self.assertEqual(len(watch.scan([], "cad", offline)["errors"]), 2)

    def test_invalid_release_never_extracts(self):
        with (
            TemporaryDirectory() as tmp,
            patch("workshop.lab.release.subprocess.run") as invoke,
        ):
            root = Path(tmp)
            for name in release.LENGTHS:
                (root / name).write_bytes(b"wrong")
            with self.assertRaises(ValueError), release.distribution(root):
                self.fail("ran unexpected tool")
            invoke.assert_not_called()

    def test_frozen_substitution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "enclosure"
            folder.mkdir()
            for filename in ("source.blend", "live.json"):
                (folder / filename).write_bytes(b"unexpected")
            (root / "trial").mkdir()
            with (
                patch.object(fixtures, "CASES", ("enclosure",)),
                self.assertRaisesRegex(ValueError, "Unrecognized frozen"),
            ):
                fixtures.frozen(root, root / "trial")

    def test_linux_isolation(self):
        src, out, dist = map(Path, ["/fixture", "/trial", "/baku-build"])
        cmd = station.box(src, out, "CPU", "baku", dist)
        self.assertIn("--unshare-all", cmd)
        self.assertIn("--clearenv", cmd)
        self.assertNotIn("--dev-bind", cmd)
        self.assertNotIn("--share-net", cmd)
        self.assertEqual(cmd[cmd.index(str(src)) - 1], "--ro-bind")
        self.assertEqual(cmd[cmd.index(str(out)) - 1], "--bind")
        self.assertNotIn(str(dist), station.box(src, out, "CPU", "blender"))

    def test_gpu_fallback(self):
        a = {"device": "CUDA", "samples": station.SAMPLES}
        r = {"first": a.copy(), "warm": a.copy()}
        self.assertFalse(score.device_ok(r, "CUDA"))
        r["telemetry"] = {
            k: {"busy_pct": 28, "used_mib": 1200, "samples": 8}
            for k in ["first_render", "warm_render"]
        }
        self.assertTrue(score.device_ok(r, "CUDA"))
        r["warm"]["device"] = "CPU"
        self.assertFalse(score.device_ok(r, "CUDA"))
        with patch("workshop.lab.station.subprocess.run") as run:
            run.return_value.stdout = "A, 10, 5\nB, 10, 5\n"
            with self.assertRaises(ValueError):
                station.gpu_info("CUDA")

    def test_images(self):
        a = np.zeros((400, 640, 3), np.uint8)
        a[:, 10:150, :] = 220
        self.assertTrue(score.compare_frames(a, a)["ok"])
        self.assertFalse(score.compare_frames(a, 255 - a)["ok"])
        with self.assertRaises(ValueError):
            score.image(b"wrong")
        with self.assertRaises(ValueError):
            score.image(cv2.imencode(".png", a[:100])[1].tobytes())

    def test_geometry(self):
        expected = {
            "X": {
                "material": "pine",
                "bounds": [0, 0, 0, 100, 30, 15],
                "faces": 12,
                "vertices": 8,
            }
        }
        scene = {"objects": deepcopy(expected), "units": "METRIC"}
        self.assertTrue(score.geometry(expected, scene)["ok"])
        for key, value in [
            ("material", "steel"),
            ("faces", 13),
            ("vertices", 7),
            ("transform", []),
            ("bounds", [0, 0, 0, 100.02, 30, 15]),
        ]:
            with self.subTest(key=key):
                other = deepcopy(scene)
                other["objects"]["X"][key] = value
                self.assertFalse(score.geometry(expected, other)["ok"])
        scene["objects"] = {}
        self.assertFalse(score.geometry(expected, scene)["ok"])

    def test_alternation(self):
        self.assertEqual(campaign.order(0, 0), campaign.order(1, 1))
        self.assertNotEqual(campaign.order(0, 0), campaign.order(0, 1))
        self.assertNotEqual(campaign.order(0, 0), campaign.order(1, 0))
        with self.assertRaises(ValueError):
            fixtures.generate("unapproved", Path("no"))


class Replay(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        scene = patch.object(fixtures, "CASES", ("enclosure",))
        scene.start()
        self.addCleanup(scene.stop)
        self.folder = self.root / "enclosure"
        self.folder.mkdir()
        obj = {
            "id": "X",
            "points": [[0, 0, 0], [1, 1, 1]],
            "faces": [[0, 1, 0]],
            "role": "part",
        }
        live = {"revision": "enclosure", "objects": [obj], "units": "mm"}
        raw = json.dumps(live).encode()
        (self.folder / "live.json").write_bytes(raw)
        (self.folder / "source.blend").write_bytes(b"mock")
        self.data = {
            "scenes": {
                "enclosure": {"mesh": sha(raw), "source": sha(b"mock"), "objects": 1}
            },
            "protocol": campaign.protocol(),
            "candidate": release.VERSION,
            "artifact_sha256": release.DIGEST,
            "trials": [],
            "repeats": 2,
            "device": "CPU",
            "gpu": None,
            "created": date.today().isoformat(),
        }
        pic = np.zeros((400, 640, 3), np.uint8)
        pic[:200, :, :] = 195
        for j in range(2):
            for arm in campaign.order(0, j):
                folder = self.folder / f"{j + 1}-{arm}"
                folder.mkdir()
                info = {
                    "engine": arm,
                    "status": "complete",
                    "version": "5.3.0" if arm == "baku" else "4.3.2",
                    "cli": "ba " + release.VERSION + " (example)",
                    "ms": dict.fromkeys(
                        (
                            "startup",
                            "open",
                            "edit",
                            "save",
                            "first_render",
                            "warm_render",
                            "restore",
                            "inspect",
                        ),
                        50,
                    ),
                    "peak_rss_kib": 30000,
                    "edit": "Detail",
                    "changed": "Hero",
                    "recovered": "Detail",
                    "scene": {
                        "camera": "Detail",
                        "units": "METRIC",
                        "objects": fixtures.target(live),
                    },
                }
                for key, array in [("first", pic), ("warm", 255 - pic)]:
                    info[key] = {"device": "CPU", "samples": station.SAMPLES}
                    (folder / (key + ".png")).write_bytes(
                        cv2.imencode(".png", array)[1].tobytes()
                    )
                campaign.write(folder / "receipt.json", info)
                campaign.write(
                    folder / "process.json",
                    {"source_sha256": sha(b"mock"), "exit": 0, "wall_s": 1},
                )
                self.data["trials"].append(
                    {
                        "key": f"enclosure/{j + 1}-{arm}",
                        "files": {
                            p.name: sha(p.read_bytes()) for p in folder.iterdir()
                        },
                    }
                )
        self.save()

    def save(self):
        campaign.write(self.root / "campaign.json", self.data)

    def test_pass_pending_and_report(self):
        a = score.assess(self.root)
        self.assertEqual(a["status"], "pending")
        self.assertEqual(a["passed_pairs"], 2)
        self.assertIn("data:image/png", report.html(self.root, a))
        self.assertEqual(len(report.csv_file(a).splitlines()), 5)
        self.assertFalse(report.changes(a, a)["regressions"])
        review = a["candidate"]
        review["review"] = dict.fromkeys(review["review"], True)
        self.assertEqual(score.assess(self.root, review)["status"], "ready_for_review")
        review["version"] = "9"
        with self.assertRaises(ValueError):
            score.assess(self.root, review)

    def test_reject_mixed_replay(self):
        self.data["trials"][0]["key"] = "../../arbitrary"
        self.save()
        with self.assertRaises(ValueError):
            score.assess(self.root)

    def test_changed_file(self):
        (self.folder / "1-blender/first.png").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            score.assess(self.root)

    def test_stock_device_replay_rejects_fallback_and_tampering(self):
        from workshop.lab import devices, stock

        self.data.update(
            suite="stock-cycles-1", device="HIP", inventory={"os": "Windows"}
        )
        for row in self.data["trials"]:
            key = row["key"]
            arm = "CPU" if key.endswith("-blender") else "HIP"
            row["key"] = key.split("-")[0] + "-" + arm
            path = self.root / row["key"]
            (self.root / key).rename(path)
            receipt = json.loads((path / "receipt.json").read_bytes())
            sample = dict(
                samples=4, source="windows-pdh-pid", busy_pct=81, used_mib=700
            )
            receipt.update(
                engine="blender",
                version="5.3.1",
                rejected=True,
                telemetry={},
                system_used_mib=4000,
            )
            lines = ""
            for view in stock.VIEWS:
                identity = "[CPU]" if arm == "CPU" else "[HIP_Model_0]"
                selected = [] if arm == "CPU" else ["Model"]
                receipt[view].update(device=arm, selected=selected)
                receipt["telemetry"][view + "_render"] = sample
                lines += (
                    f"STEP {view}_render\n | Path tracing on: Model ({arm}) {identity}\n"
                    f" | Rendered {station.SAMPLES} samples in 0.1 seconds\n"
                )
            campaign.write(path / "receipt.json", receipt)
            (path / "cycles.log").write_text(lines)
            row["files"] = stock.digests(path)
        self.save()
        result = devices.assess(self.root)
        self.assertEqual(result["passed_pairs"], 2)
        self.assertIn("data:image/png", report.device_html(self.root, result))
        path = self.folder / "1-HIP"
        log = path / "cycles.log"
        log.write_text(log.read_text().replace("[HIP_Model_0]", "[CPU]", 1))
        with self.assertRaisesRegex(ValueError, "Changed evidence"):
            devices.assess(self.root)
        self.data["trials"][1]["files"] = stock.digests(path)
        self.save()
        result = devices.assess(self.root)
        self.assertEqual(result["passed_pairs"], 1)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["pairs"][0]["HIP"]["checks"]["backend"])
        self.data["trials"][0]["key"] = "../elsewhere"
        self.save()
        with self.assertRaisesRegex(ValueError, "order"):
            devices.assess(self.root)

    def test_regressed_and_missing(self):
        before = score.assess(self.root)
        self.data["trials"].pop()
        self.save()
        after = score.assess(self.root)
        self.assertEqual(after["status"], "blocked")
        self.assertIn("Lower pass rate", report.changes(before, after)["regressions"])

    def test_failure_preserved(self):
        path = self.folder / "1-baku/process.json"
        campaign.write(path, {"source_sha256": sha(b"mock"), "exit": 124})
        self.data["trials"][1]["files"][path.name] = sha(path.read_bytes())
        self.save()
        result = score.assess(self.root)
        self.assertEqual(result["passed_pairs"], 1)
        self.assertIn("failure", result["pairs"][0]["baku"])
        self.assertEqual(result["status"], "blocked")
