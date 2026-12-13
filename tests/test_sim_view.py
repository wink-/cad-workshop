"""Native result viewer contract. The core tests need no browser or external solver."""

import json
from base64 import b64decode
from html.parser import HTMLParser
from unittest import TestCase

import numpy as np

from workshop.simulation import fea_view


class Reader(HTMLParser):
    def __init__(self, document):
        super().__init__()
        self.external = []
        self.scripts = []
        self.payload = None
        self.study = False
        self.feed(document.decode("utf8"))

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "src" in values or "href" in values:
            self.external.append(tag)
        if tag == "script":
            self.scripts.append(values.get("type"))
            self.study = values.get("id") == "study"

    def handle_endtag(self, tag):
        if tag == "script":
            self.study = False

    def handle_data(self, text):
        if self.study:
            self.payload = json.loads(text)

    def unpack(self, key, dtype="<i4"):
        return np.frombuffer(b64decode(self.payload[key], validate=True), dtype=dtype)


def example(quadratic=False):
    points = [[0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2], [0, 0, -2]]
    cells = [[0, 1, 2, 3], [0, 2, 1, 4]]
    if quadratic:
        mid = {}
        for c in cells:
            for i, j in ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)):
                edge = tuple(sorted([c[i], c[j]]))
                if edge not in mid:
                    mid[edge] = len(points)
                    points.append(
                        [(a + b) / 2 for a, b in zip(points[c[i]], points[c[j]])]
                    )
                c.append(mid[edge])
    job = {
        "name": "beam",
        "points": points,
        "cells": cells,
        "fixed": [0, 1, 2],
        "loaded": [3],
        "load": [0, 0, -7.25],
    }
    result = {
        "engine": "CalculiX",
        "displacement": np.array([[0.03 * x, 0, -0.1 * z] for x, _, z in points]),
        "stress": np.array([4.2, 7.05]),
        "ip": np.array([3, 1] if quadratic else [0, 0]),
    }
    return job, result


class ResultView(TestCase):
    def test_two_tetrahedra_hide_only_their_shared_face(self):
        job, result = example()
        del result["ip"]
        viewer = Reader(fea_view.html(job, result))
        self.assertEqual(viewer.payload["order"], 4)
        self.assertNotIn("ip", viewer.payload)
        self.assertEqual(
            viewer.unpack("neighbors").tolist(), [-1, -1, -1, 1, -1, -1, -1, 0]
        )
        self.assertEqual(viewer.unpack("cells").reshape(2, 4).tolist(), job["cells"])
        self.assertEqual(viewer.unpack("fixed").tolist(), job["fixed"])
        self.assertEqual(viewer.unpack("loaded").tolist(), job["loaded"])
        self.assertEqual(viewer.payload["load"], job["load"])

    def test_second_order_midside_connectivity_and_scalar_ownership(self):
        job, result = example(True)
        viewer = Reader(fea_view.html(job, result))
        self.assertEqual(viewer.payload["order"], 10)
        self.assertEqual(
            viewer.unpack("neighbors").tolist(), [-1, -1, -1, 1, -1, -1, -1, 0]
        )
        xyz = viewer.unpack("points", "<f8").reshape(-1, 3)
        grid = viewer.unpack("cells").reshape(-1, 10)
        np.testing.assert_array_equal(xyz, job["points"])
        for face in viewer.payload["layout"]:
            a, b, c, i, j, k = face
            for left, right, mid in ((a, b, i), (b, c, j), (c, a, k)):
                np.testing.assert_array_equal(
                    xyz[grid[:, mid]], (xyz[grid[:, left]] + xyz[grid[:, right]]) / 2
                )
        np.testing.assert_array_equal(viewer.unpack("ip"), result["ip"])
        np.testing.assert_array_equal(viewer.unpack("stress", "<f8"), result["stress"])
        np.testing.assert_array_equal(
            viewer.unpack("displacement", "<f8").reshape(-1, 3), result["displacement"]
        )

    def test_inert_metadata_and_deterministic_offline_payload(self):
        job, result = example(True)
        job["name"] = '</script><img src=x onerror="alert(3)"> & <b>Test</b>'
        result["engine"] = "</script><script>alert(4)</script>\u2028@DATA@"
        page = fea_view.html(job, result)
        self.assertEqual(page, fea_view.html(job, result))
        viewer = Reader(page)
        self.assertEqual(viewer.scripts, ["application/json", None])
        self.assertEqual(viewer.external, [])
        self.assertEqual(viewer.payload["name"], job["name"])
        self.assertEqual(viewer.payload["engine"], result["engine"])
        self.assertNotIn(b"innerHTML", page)
        self.assertIn(b"default-src 'none'", page)

    def test_invalid_field_dimensions_and_invalid_numbers(self):
        job, result = example(True)
        for key, values in (
            ("displacement", [[0, 0, 0]]),
            ("stress", [1.0] * len(job["points"])),
            ("stress", [np.nan, 1.0]),
            ("stress", [-1, 0]),
            ("ip", [2]),
            ("ip", [0, 4]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                fea_view.html(job, {**result, key: values})
        with self.assertRaises(ValueError):
            fea_view.html({**job, "fixed": [-1]}, result)
        with self.assertRaises(ValueError):
            fea_view.html({**job, "load": [np.inf, 0, 0]}, result)

    def test_bad_adjacency_and_inconsistent_midpoints(self):
        job, result = example(True)
        c = job["cells"][1]
        c[4], c[5] = c[5], c[4]
        with self.assertRaisesRegex(ValueError, "midside"):
            fea_view.html(job, result)
        job, result = example()
        job["cells"][1][0] = 1
        with self.assertRaisesRegex(ValueError, "repeats"):
            fea_view.html(job, result)
        with self.assertRaisesRegex(ValueError, "more than two"):
            fea_view._neighbors(np.array([[0, 1, 2, 3], [0, 1, 2, 4], [0, 1, 2, 5]]))
