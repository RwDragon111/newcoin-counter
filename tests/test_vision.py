import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import cv2
import numpy as np

from newcoin.vision import DENOMINATIONS, VisionError, VisionModel


FIELD_WIDTH = 300
FIELD_HEIGHT = 240
FRAME_SIZE = (950, 750)
CORNERS = np.float32(((100, 36), (865, 100), (918, 698), (38, 664)))
RADII = dict(zip(DENOMINATIONS, (23, 30, 39, 50, 63)))


def render(coins=(), tint=115):
    flat = np.full((721, 901, 3), tint, dtype=np.uint8)
    for center, radius, front, angle in coins:
        angles = np.arange(8) * np.pi / 4 + angle
        points = (np.array(center) + radius * np.c_[np.cos(angles), np.sin(angles)]).round()
        color = (183, 205, 223) if front else (25, 29, 30)
        cv2.fillConvexPoly(flat, np.int32(points), color, lineType=cv2.LINE_AA)
        if front:
            cv2.putText(flat, "N", (center[0] - 8, center[1] + 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (90, 100, 113), 2)
    matrix = cv2.getPerspectiveTransform(
        np.float32(((0, 0), (900, 0), (900, 720), (0, 720))), CORNERS
    )
    frame = cv2.warpPerspective(flat, matrix, FRAME_SIZE)
    return frame, matrix


def model_from_empty():
    empty, _ = render()
    return VisionModel.create(empty, CORNERS, FIELD_WIDTH, FIELD_HEIGHT)


def calibrate(radii=RADII):
    model = model_from_empty()
    center = (450, 350)
    for value, radius in radii.items():
        for front in (True, False):
            frame, matrix = render([(center, radius, front, 0.0)])
            x, y = cv2.perspectiveTransform(np.float32([[center]]), matrix)[0, 0]
            model.add_sample(frame, value, "front" if front else "back", float(x), float(y))
    return model


class VisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = calibrate()

    def test_mixed_polarity_rotation_positions_and_value(self):
        centers = ((55, 55), (770, 80), (135, 510), (770, 552), (440, 350))
        coins = [(center, RADII[value], index % 2 == 0, 0.32 + 0.1 * index)
                 for index, (value, center) in enumerate(zip(DENOMINATIONS, centers))]
        frame, _ = render(coins, tint=119)
        result = self.model.analyze(frame)
        self.assertTrue(result.ready, [(item.reason, item.area_mm2) for item in result.detections])
        self.assertEqual(result.counts, dict.fromkeys(DENOMINATIONS, 1))
        self.assertEqual(result.total, 38)
        self.assertEqual(result.annotated.shape, (721, 901, 3))

    def test_refuses_edge_contact_visible_overlap_and_weak_contrast(self):
        scenarios = (
            (((4, 290), RADII[5], True, 0),),
            (((390, 330), RADII[1], True, 0), ((436, 330), RADII[1], False, 0)),
            (((390, 330), RADII[20], True, 0), ((450, 330), RADII[20], False, 0)),
            (((390, 330), RADII[1], True, 0), ((445, 330), RADII[1], False, 0)),
        )
        for coins in scenarios:
            with self.subTest(coins=coins):
                image, _ = render(coins)
                result = self.model.analyze(image)
                self.assertFalse(result.ready)
                self.assertTrue(result.detections)
                self.assertTrue(all(d.denomination is None for d in result.detections))
        weak, matrix = render()
        x, y = cv2.perspectiveTransform(np.float32([[[490, 350]]]), matrix)[0, 0]
        cv2.circle(weak, (round(x), round(y)), 27, (131, 131, 131), -1)
        result = self.model.analyze(weak)
        self.assertFalse(result.ready)
        self.assertTrue(result.detections)
        self.assertIn("контраст", result.detections[0].reason)

    def test_ambiguous_area_is_never_guessed(self):
        radii = {**RADII, 2: RADII[1]}
        model = calibrate(radii)
        frame, _ = render([((450, 355), RADII[1], True, 0.1)])
        result = model.analyze(frame)
        self.assertFalse(result.ready)
        self.assertEqual(result.counts, dict.fromkeys(DENOMINATIONS, 0))
        self.assertIn("нескольким", result.detections[0].reason)

    def test_missing_samples_and_lighting(self):
        frame, _ = render([((450, 355), RADII[1], True, 0.1)])
        incomplete = model_from_empty().analyze(frame)
        self.assertFalse(incomplete.ready)
        self.assertIn("Калибровка", incomplete.issues[0])
        changed, _ = render([((450, 355), RADII[1], True, 0.1)], tint=142)
        light = self.model.analyze(changed)
        self.assertFalse(light.ready)
        self.assertIn("Освещение", light.issues[0])

    def test_round_trip_and_wrong_size(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "калибровка.npz"
            self.model.save(path)
            loaded = VisionModel.load(path)
            self.assertEqual(self.model.calibration_summary(), loaded.calibration_summary())
        frame, _ = render([((450, 355), RADII[5], True, 0.1)])
        self.assertEqual(loaded.analyze(frame).total, 5)
        with self.assertRaisesRegex(VisionError, "Размер кадра"):
            loaded.analyze(frame[:100])

    def test_rejects_nonempty_reference_and_corrupt_file(self):
        frame, _ = render([((450, 355), RADII[1], True, 0.1)])
        with self.assertRaisesRegex(VisionError, "предметы"):
            VisionModel.create(frame, CORNERS, FIELD_WIDTH, FIELD_HEIGHT)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "калибровка.npz"
            path.write_bytes(b"PK\x03\x04invalid")
            with self.assertRaisesRegex(VisionError, "прочитать калибровку"):
                VisionModel.load(path)

    def test_rejects_bad_corner_order(self):
        frame, _ = render()
        with self.assertRaisesRegex(VisionError, "углы"):
            VisionModel.create(frame, CORNERS[[0, 3, 2, 1]], FIELD_WIDTH, FIELD_HEIGHT)

    def test_many_coins(self):
        coins = []
        expected = dict.fromkeys(DENOMINATIONS, 0)
        for index in range(30):
            value = DENOMINATIONS[index % 5]
            row, column = divmod(index, 6)
            coins.append(((75 + 150 * column, 73 + 142 * row), RADII[value], index % 2 == 0, index / 14))
            expected[value] += 1
        result = self.model.analyze(render(coins)[0])
        self.assertTrue(result.ready, (result.issues, [item.reason for item in result.detections]))
        self.assertEqual(result.counts, expected)

