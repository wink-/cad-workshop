"""Public scene planning and suite replay without native renderers."""

import argparse
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from workshop import lab
from workshop.lab import authoring, campaign, fixtures, handoff
from workshop.review.records import sha


def scene(name):
    return {
        "revision": name, "units": "mm",
        "objects": [dict(id="sample", role="model", points=[
            [-150, 35, -600], [5500, 0, 3500], [1750, 700, 450], [200, 3000, 0]
        ], faces=[[0, 1, 2], [0, 2, 3]], detail="do not stage")],
    }


class ReferencePlan(TestCase):
    def test_pins_and_cli(self):
        parser = argparse.ArgumentParser()
        lab.register(parser.add_subparsers())
        args = ["lab", "handoff", "--kit", "kit", "--output", "trial"]
        self.assertEqual(parser.parse_args(args).scene, "workbench")
        self.assertEqual(set(fixtures.CASES), set(authoring.PINS))
        for name in (*fixtures.CASES, "all"):
            self.assertEqual(parser.parse_args([*args, "--scene", name]).scene, name)
            if name != "all":
                self.assertEqual(sha(fixtures.source(name)), authoring.PINS[name])
        with patch("subprocess.run") as invoke:
            for name in ("project", "../shed", "all", "garage"):
                with self.assertRaises(ValueError):
                    handoff.run(None, None, name=name, animation=True)
            with self.assertRaises(ValueError):
                handoff.run(None, None, name="../garage")
            invoke.assert_not_called()
        with patch.object(fixtures, "source", return_value=b"edited"):
            with self.assertRaisesRegex(ValueError, "changed"):
                fixtures.generate("garage", None, source_sha256=authoring.PINS["garage"])

    def test_geometry_fits_hero_and_ground(self):
        for name in fixtures.CASES:
            data = scene(name)
            plan = authoring.plan(data)
            self.assertNotIn("do not stage", json.dumps(plan))
            self.assertEqual(plan["count"], 1)
            self.assertEqual(set(plan["lights"]), {"Key", "Rim", "Fill"})
            self.assertEqual(set(plan["cameras"]), {"Hero", "Detail"})
            self.assertEqual(plan["controls"], [])
            self.assertLess(plan["floor"][2], -0.6)
            shot = plan["cameras"]["Hero"]
            target = np.asarray(shot["target"])
            back = np.asarray(shot["position"]) - target
            back /= np.linalg.norm(back)
            right = np.cross([0, 0, 1], back)
            right /= np.linalg.norm(right)
            for vertex in data["objects"][0]["points"]:
                delta = np.asarray(vertex) / 1000 - target
                self.assertLess(abs(delta @ right), shot["width"] / 2)
                self.assertLess(abs(delta @ np.cross(back, right)), shot["width"] * 9 / 32)

    def test_scale_aware_lights_and_assignment(self):
        data = scene("garage")
        obj = data["objects"][0]
        obj["material"] = "glazing"
        data["objects"].append(dict(obj, id="bar", material="timber"))
        plan = authoring.plan(data)
        self.assertEqual(plan["assignments"], {"sample": "glazing", "bar": "timber"})
        self.assertTrue(plan["materials"]["timber"]["grain"])
        self.assertFalse(plan["materials"]["glazing"]["grain"])
        for part in data["objects"]:
            part["points"] = (np.array(part["points"]) / 10).tolist()
        small = authoring.plan(data)
        self.assertAlmostEqual(small["lights"]["Key"]["watts"] * 100, plan["lights"]["Key"]["watts"])
        self.assertAlmostEqual(small["cameras"]["Hero"]["width"] * 10, plan["cameras"]["Hero"]["width"])

    def test_invalid_mesh_never_staged(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, value in (("id", "Hero"), ("id", "../bad"), ("material", "../bad"),
                               ("faces", [[0, 1, 4]]), ("faces", [[0, 1, 1]]),
                               ("points", [[float("nan"), 0, 0]] * 4)):
                data = scene("shed")
                data["objects"][0][key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    handoff.stage_mesh(data, root)
            data = scene("garage")
            data["objects"].append(deepcopy(data["objects"][0]))
            with self.assertRaises(ValueError):
                handoff.stage_mesh(data, root)
            self.assertFalse(list(root.iterdir()))


class Suite(TestCase):
    def test_all_four_or_no_pass(self):
        with TemporaryDirectory() as tmp, patch.object(handoff, "assess_one") as replay:
            root = Path(tmp)
            shared = dict(probe="probe", drivers={"driver": "abc"}, blender="stock")
            suite = dict(protocol=handoff.SUITE, cases={}, **shared)
            for name in fixtures.CASES:
                folder = root / name
                folder.mkdir()
                manifest = folder / "handoff.json"
                campaign.write(manifest, dict(protocol=handoff.STILLS, fixture=name, **shared))
                suite["cases"][name] = sha(manifest.read_bytes())
            campaign.write(root / "suite.json", suite)
            replay.return_value = {"status": "passed"}
            self.assertEqual(handoff.assess(root)["status"], "passed")
            self.assertEqual(replay.call_count, 4)
            replay.return_value = {"status": "blocked"}
            self.assertEqual(handoff.assess(root)["status"], "blocked")
            changed = root / "garage" / "handoff.json"
            campaign.write(changed, dict(protocol=handoff.STILLS, fixture="garage",
                                          **(shared | {"probe": "other"})))
            with self.assertRaisesRegex(ValueError, "Changed evidence"):
                handoff.assess(root)
            suite["cases"]["garage"] = sha(changed.read_bytes())
            campaign.write(root / "suite.json", suite)
            with self.assertRaisesRegex(ValueError, "Mixed"):
                handoff.assess(root)
            del suite["cases"]["garage"]
            campaign.write(root / "suite.json", suite)
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                handoff.assess(root)
