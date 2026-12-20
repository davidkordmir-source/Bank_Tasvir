"""Selected frames must be independent of raster overlap and grid resolution."""

import base64
import io
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np
import shapely as shp
from PIL import Image

from bank import analysis, observations as obs
from bank.compare import common_view
from test_change_stream import write


class SelectedFrames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.rows = [
            write(root / "a.btf", size=512, layout=16),
            write(root / "b.tif", True, 0, 512, "EPSG:3857"),
        ]

    def compare(self, region, **params):
        return obs.changes(self.rows, params, obs.Budget(threading.Event()), region=region)

    def test_uncovered_margins_no_data_and_hole(self):
        region = shp.box(50.25, 35.5, 51.25, 36.5) - shp.box(50.5, 35.75, 50.75, 36)
        result = self.compare(region, side=224)
        self.assertEqual(tuple(result["bounds"]), region.bounds)
        scores = np.frombuffer(base64.b64decode(result["scores"]), dtype="<u2").reshape(224, 224)
        expected = np.full_like(scores, obs.MISSING)
        expected[112:, :56] = 0
        expected[112:168, 56:112] = obs.OUTSIDE
        expected[168:, 56:112] = 150
        np.testing.assert_array_equal(scores, expected)
        for png in result["images"]:
            with Image.open(io.BytesIO(base64.b64decode(png))) as im:
                np.testing.assert_array_equal(np.asarray(im)[:, :, 3] > 0, expected <= 255)
        self.assertEqual(result["common"], int((expected <= 255).sum()))

    def test_empty_selection_never_falls_back_to_full_overlap(self):
        region = shp.box(50, 35, 50.1, 35.1)
        result = self.compare(region)
        self.assertEqual(result["common"], 0)
        self.assertEqual(tuple(result["bounds"]), region.bounds)
        self.assertTrue(
            (np.frombuffer(base64.b64decode(result["scores"]), dtype="<u2") == obs.MISSING).all()
        )
        frame = shp.box(50, 35, 51, 36) - shp.box(50.2, 35.2, 50.8, 35.8)
        result = self.compare(frame, zoom=4)
        self.assertTrue(
            (np.frombuffer(base64.b64decode(result["scores"]), dtype="<u2") == obs.OUTSIDE).all()
        )

    def test_cancellation_inside_stream_then_retry(self):
        region = shp.box(50.1, 35.1, 50.9, 35.9)
        cancel = threading.Event()
        reports = []

        def report(entry):
            reports.append(entry["percent"])
            if entry.get("completed", 0) > 0:
                cancel.set()

        with self.assertRaisesRegex(ValueError, "لغو"):
            obs.changes(self.rows, {}, obs.Budget(cancel), report, region=region)
        self.assertEqual(reports, sorted(reports))
        self.assertGreater(reports[-1], 0)
        self.assertGreater(self.compare(region)["common"], 0)

    def test_dateline_hole_and_pan(self):
        region = analysis.rectangle(179, 0, -179, 1) - shp.box(-179.8, 0.1, -179.2, 0.9)
        bounds = common_view(self.rows, 1, 0.5, 0.5, region=region)
        self.assertEqual(bounds, (179, 0, 181, 1))
        self.assertEqual(common_view(self.rows, 2, 1, 0, region=region), (180, 0.5, 181, 1))
        x = np.array([179.5, 180.1, 180.5, 180.9])
        np.testing.assert_array_equal(
            obs.selected_samples(region, x, np.full(4, 0.5), threading.Event()),
            [True, True, False, True],
        )
