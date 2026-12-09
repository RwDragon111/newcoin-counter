"""Synthetic rows and mixed batches. Radii are fixture values, not school coin sizes."""
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

import cv2
import numpy as np

from newcoin.row import RowModel
from newcoin.vision import DENOMINATIONS, VisionError


RADII = [22, 29, 37, 47, 59]
CENTERS = [(85+i*150, 230) for i in range(5)]


def image(centers=CENTERS, radii=RADII, backs=(), background=124):
    frame = np.full((460, 770, 3), background, np.uint8)
    for i, ((x, y), radius) in enumerate(zip(centers, radii)):
        angles = np.arange(8)*np.pi/4 + .17*i
        polygon = np.int32(np.rint(np.array([x,y]) + radius*np.c_[np.cos(angles), np.sin(angles)]))
        color = (26,28,30) if i in backs else (184,207,222)
        cv2.fillConvexPoly(frame, polygon, color, lineType=cv2.LINE_AA)
        if i not in backs:
            cv2.putText(frame, str(DENOMINATIONS[i]), (x-8,y+6), cv2.FONT_HERSHEY_SIMPLEX, .5,
                        (89,100,105), 1, cv2.LINE_AA)
    return frame


def bad_rows():
    return {
        "four": image(centers=CENTERS[:4]),
        "overlap": image(centers=[*CENTERS[:3],(590,230),(641,230)]),
        "edge": image(centers=[(0,230),*CENTERS[1:]]),
        "not-row": image(centers=[(85,60),*CENTERS[1:]]),
        "similar": image(radii=[22,29,30,47,59]),
        "light": image(background=238),
        "blur": cv2.GaussianBlur(image(), (0,0), 8),
    }


class RowTests(unittest.TestCase):
    def test_one_row_and_optional_flip(self):
        model, marked = RowModel.propose(image())
        self.assertTrue(model.calibrated)
        self.assertFalse(np.array_equal(marked, image()))
        positions = [(110,80),(440,110),(200,370),(630,330),(405,265)]
        self.assertEqual(model.analyze(image(positions)).total, 38)
        mixed = image(positions, backs=(0,2,3))
        self.assertFalse(model.analyze(mixed).ready)
        with self.assertRaises(VisionError):
            RowModel.propose(image(), model)
        verified, _ = RowModel.propose(image(backs=range(5)), model)
        self.assertTrue(verified.analyze(mixed).ready)
        self.assertEqual(verified.analyze(mixed).total, 38)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"row.npz"
            verified.save(path)
            loaded = RowModel.load(path)
            self.assertEqual(loaded.analyze(mixed).counts, dict.fromkeys(DENOMINATIONS, 1))

    def test_refuses_bad_calibration_and_bad_batches(self):
        for name, frame in bad_rows().items():
            with self.subTest(name=name), self.assertRaises(VisionError):
                RowModel.propose(frame)
        model, _ = RowModel.propose(image())
        for name in ("overlap","edge","light"):
            self.assertFalse(model.analyze(bad_rows()[name]).ready)
