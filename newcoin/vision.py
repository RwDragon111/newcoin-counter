"""Perspective correction and conservative, sample-based coin recognition."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, pi
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile
import json

import cv2
import numpy as np


DENOMINATIONS = (1, 2, 5, 10, 20)
SIDES = ("front", "back")
FIELD_MARGIN_MM = 3
MIN_CONTOUR_PIXELS = 20
LOW_CONTRAST = 12
SAMPLE_CONTRAST = 24


class VisionError(ValueError):
    """The current image or calibration cannot be used."""


@dataclass(frozen=True)
class Detection:
    number: int
    denomination: int | None
    reason: str | None
    area_mm2: float
    center: tuple[int, int]


@dataclass(frozen=True)
class Result:
    annotated: np.ndarray
    detections: tuple[Detection, ...]
    issues: tuple[str, ...]

    @property
    def counts(self) -> dict[int, int]:
        counts = dict.fromkeys(DENOMINATIONS, 0)
        for detection in self.detections:
            if detection.denomination is not None:
                counts[detection.denomination] += 1
        return counts

    @property
    def total(self) -> int:
        return sum(value * count for value, count in self.counts.items())

    @property
    def ready(self) -> bool:
        return bool(self.detections) and not self.issues and all(
            item.denomination is not None for item in self.detections
        )


@dataclass(frozen=True)
class _Object:
    contour: np.ndarray
    area: float
    center: tuple[int, int]
    box: tuple[int, int, int, int]
    solidity: float
    circularity: float
    elongation: float
    contrast: float
    brightness_delta: float
    edge_strength: float


def _validate_image(image: np.ndarray) -> None:
    if (
        not isinstance(image, np.ndarray)
        or image.dtype != np.uint8
        or image.ndim != 3
        or image.shape[2] != 3
        or min(image.shape[:2]) < 50
    ):
        raise VisionError("Нужно цветное изображение BGR размером от 50 × 50 пикселей.")


class VisionModel:
    measure_row_edges = False

    def __init__(
        self,
        frame_shape: tuple[int, int],
        matrix: np.ndarray,
        width_mm: float,
        height_mm: float,
        background: np.ndarray,
        samples: dict | None = None,
    ):
        self.frame_shape = frame_shape
        self.matrix = matrix
        self.width_mm = width_mm
        self.height_mm = height_mm
        self.background = background
        rows, columns = background.shape[:2]
        self._pixel_area = width_mm * height_mm / ((columns - 1) * (rows - 1))
        self._background_blur = cv2.GaussianBlur(background, (5, 5), 0)
        self._samples = samples if samples is not None else {
            str(value): {side: [] for side in SIDES} for value in DENOMINATIONS
        }

    @classmethod
    def create(
        cls, empty_bgr: np.ndarray, points, width_mm: float, height_mm: float
    ) -> VisionModel:
        _validate_image(empty_bgr)
        if not all(isfinite(size) and 50 <= size <= 3000 for size in (width_mm, height_mm)):
            raise VisionError("Укажите размеры рабочей области от 50 до 3000 мм.")
        corners = np.asarray(points, dtype=np.float32)
        rows, columns = empty_bgr.shape[:2]
        if (
            corners.shape != (4, 2)
            or not np.all(np.isfinite(corners))
            or not np.all((corners >= 0) & (corners < (columns, rows)))
            or not cv2.isContourConvex(corners)
            or cv2.contourArea(corners, oriented=True) < 0.10 * rows * columns
            or np.min(np.linalg.norm(corners - np.roll(corners, 1, axis=0), axis=1)) < 40
            or corners[0, 1] + corners[1, 1] >= corners[2, 1] + corners[3, 1]
            or corners[0, 0] + corners[3, 0] >= corners[1, 0] + corners[2, 0]
        ):
            raise VisionError("Отметьте углы поля по порядку ↖ ↗ ↘ ↙. Поле должно занимать не менее 10% кадра.")
        scale = min(3, 1400 / max(width_mm, height_mm))
        rectified_width = round(width_mm * scale) + 1
        rectified_height = round(height_mm * scale) + 1
        if min(rectified_width, rectified_height) < 50:
            raise VisionError("Рабочее поле слишком узкое для надёжного измерения площади.")
        destination = np.float32([
            [0, 0],
            [rectified_width - 1, 0],
            [rectified_width - 1, rectified_height - 1],
            [0, rectified_height - 1],
        ])
        matrix = cv2.getPerspectiveTransform(corners, destination)
        background = cv2.warpPerspective(empty_bgr, matrix, (rectified_width, rectified_height))
        grey = cv2.cvtColor(background, cv2.COLOR_BGR2GRAY)[::4, ::4]
        low, median, high = np.percentile(grey, (5, 50, 95))
        if not 45 <= median <= 210 or high - low > 45:
            raise VisionError("Для пустого кадра нужно равномерно освещённое матовое поле среднего тона.")
        grid = cv2.GaussianBlur(background, (5, 5), 0)[::4, ::4].astype(np.int16)
        deviation = np.abs(grid - np.median(grid, axis=(0, 1))).max(axis=2)
        objects, _ = cv2.findContours(np.uint8(deviation > 24), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if any(cv2.contourArea(contour) >= 6 for contour in objects):
            raise VisionError("Пустое поле содержит предметы, тени или блики. Уберите их и снимите поле заново.")
        return cls((rows, columns), matrix, float(width_mm), float(height_mm), background)

    def rectify(self, image: np.ndarray) -> np.ndarray:
        _validate_image(image)
        if image.shape[:2] != self.frame_shape:
            raise VisionError("Размер кадра изменился. Повторите калибровку поля для этой камеры.")
        rows, columns = self.background.shape[:2]
        return cv2.warpPerspective(image, self.matrix, (columns, rows))

    @property
    def calibrated(self) -> bool:
        return all(self._samples[str(value)][side] for value in DENOMINATIONS for side in SIDES)

    def _range(self, value: int) -> tuple[float, float] | None:
        areas = [sample[0] for side in SIDES for sample in self._samples[str(value)][side]]
        if not areas:
            return None
        low, high = min(areas), max(areas)
        # Allow segmentation variation while preserving an explicit refusal
        # whenever an area falls in more than one denomination's interval.
        return low * 0.94, high * 1.06

    def calibration_summary(self) -> dict[int, dict]:
        summary = {}
        for value in DENOMINATIONS:
            bounds = self._range(value) or (None, None)
            summary[value] = {
                **{side: len(self._samples[str(value)][side]) for side in SIDES},
                "area_min_mm2": bounds[0],
                "area_max_mm2": bounds[1],
            }
        return summary

    def _find_objects(self, rectified: np.ndarray) -> tuple[list[_Object], list[str]]:
        blurred = cv2.GaussianBlur(rectified, (5, 5), 0)
        # Estimate exposure drift on a sparse grid. A rigid camera and a
        # visible majority of background are required for this estimate.
        difference_grid = blurred[::5, ::5].astype(np.int16)
        difference_grid -= self._background_blur[::5, ::5]
        shift = np.median(difference_grid, axis=(0, 1))
        if np.max(np.abs(shift)) > 12:
            return [], ["Освещение заметно изменилось. Снимите заново после проверки пустого поля."]
        reference = cv2.add(self._background_blur, (*map(float, shift), 0.0))
        contrast = cv2.absdiff(blurred, reference).max(axis=2)
        mask = cv2.inRange(contrast, LOW_CONTRAST, 255)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        if self.measure_row_edges:
            gray = cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY)
            signed = gray.astype(np.int16) - cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
            gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
            gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
            gradient = np.maximum(np.abs(gx), np.abs(gy))
        issues = []
        if cv2.countNonZero(mask) > 0.39 * mask.size:
            issues.append("Занято слишком много поля. Разложите монеты свободнее или разделите партию.")
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if len(contours) > 1500:
            return [], ["Слишком много контуров. Уберите узорчатый фон и разделите партию."]
        objects = []
        for contour in contours:
            pixel_area = cv2.contourArea(contour)
            if pixel_area < MIN_CONTOUR_PIXELS:
                continue
            x, y, width, height = cv2.boundingRect(contour)
            moments = cv2.moments(contour)
            perimeter = cv2.arcLength(contour, True)
            hull_area = cv2.contourArea(cv2.convexHull(contour))
            short, long = sorted(cv2.minAreaRect(contour)[1])
            local_mask = np.zeros((height, width), dtype=np.uint8)
            cv2.drawContours(local_mask, [contour - np.array([x, y], np.int32)], 0, 255, cv2.FILLED)
            local_contrast = contrast[y:y + height, x:x + width][local_mask != 0]
            contrast_median = float(np.median(local_contrast))
            brightness_delta = edge_strength = 0.0
            if self.measure_row_edges:
                border = contour[:, 0, :]
                brightness_delta = np.median(signed[y:y + height, x:x + width][local_mask != 0])
                edge_strength = np.median(gradient[border[:, 1], border[:, 0]]) / max(1, 4 * contrast_median)
            objects.append(_Object(
                contour,
                pixel_area * self._pixel_area,
                (round(moments["m10"] / moments["m00"]), round(moments["m01"] / moments["m00"])),
                (x, y, width, height),
                pixel_area / hull_area,
                4 * pi * pixel_area / perimeter**2,
                long / max(short, 1),
                contrast_median,
                float(brightness_delta),
                float(edge_strength),
            ))
        return sorted(objects, key=lambda obj: (obj.center[1], obj.center[0])), issues

    def _at_edge(self, obj: _Object) -> bool:
        margin = max(3, round(FIELD_MARGIN_MM / self._pixel_area**0.5))
        x, y, width, height = obj.box
        rows, columns = self.background.shape[:2]
        return min(x, y, columns - x - width, rows - y - height) < margin

    def _neighboring(self, objects: list[_Object]) -> set[int]:
        gap = max(2, round(2.5 / self._pixel_area**0.5))
        labels = np.zeros(self.background.shape[:2], dtype=np.int32)
        for index, obj in enumerate(objects, 1):
            cv2.drawContours(labels, [obj.contour], 0, index, cv2.FILLED)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * gap + 1, 2 * gap + 1))
        near = set()
        rows, columns = labels.shape
        for index, obj in enumerate(objects, 1):
            x, y, width, height = obj.box
            region = labels[max(0, y - gap):min(rows, y + height + gap),
                            max(0, x - gap):min(columns, x + width + gap)]
            expanded = cv2.dilate(np.uint8(region == index), kernel)
            if np.any((expanded != 0) & (region != 0) & (region != index)):
                near.add(index)
                near.update(int(other) for other in np.unique(region[expanded != 0]) if other)
        return near

    def add_sample(
        self, image: np.ndarray, denomination: int, side: str, x: float, y: float
    ) -> float:
        if denomination not in DENOMINATIONS or side not in SIDES:
            raise VisionError("Выберите известный номинал и сторону образца.")
        frame = self.rectify(image)
        if not all(isfinite(coordinate) for coordinate in (x, y)):
            raise VisionError("Отметьте центр монеты на снимке.")
        position = cv2.perspectiveTransform(np.float32([[[x, y]]]), self.matrix)[0, 0]
        objects, issues = self._find_objects(frame)
        if issues:
            raise VisionError(issues[0])
        matches = [
            (index, obj) for index, obj in enumerate(objects, 1)
            if cv2.pointPolygonTest(obj.contour, tuple(map(float, position)), False) >= 0
        ]
        if not matches:
            raise VisionError("Контур под указателем не найден. Проверьте контраст поля и монеты.")
        index, obj = matches[0]
        if (
            self._at_edge(obj)
            or index in self._neighboring(objects)
            or obj.solidity < 0.87
            or obj.circularity < 0.55
            or obj.elongation > 1.45
            or obj.contrast < SAMPLE_CONTRAST
            or obj.area / self._pixel_area < 100
        ):
            raise VisionError("Образец должен быть целиком виден, контрастен и лежать отдельно от других.")
        existing = self._range(denomination)
        if existing and not existing[0] / 1.12 <= obj.area <= existing[1] * 1.12:
            raise VisionError("Площадь сильно отличается от образцов этого номинала. Проверьте монету и поле.")
        self._samples[str(denomination)][side].append(
            [obj.area, obj.solidity, obj.circularity, obj.elongation]
        )
        return obj.area

    def _classify(self, obj: _Object, near: bool) -> tuple[int | None, str | None]:
        if self._at_edge(obj):
            return None, "Объект у края поля. Переместите его к центру."
        if near or obj.solidity < 0.87 or obj.circularity < 0.55 or obj.elongation > 1.45:
            return None, "Возможен контакт, наложение или посторонний предмет. Разложите монеты отдельно."
        if obj.contrast < SAMPLE_CONTRAST:
            return None, "Слабый контраст. Проверьте поле и освещение."
        if not self.calibrated:
            return None, "Нужны образцы обеих сторон всех пяти номиналов."

        candidates = []
        for value in DENOMINATIONS:
            bounds = self._range(value)
            if bounds is not None and bounds[0] <= obj.area <= bounds[1]:
                candidates.append(value)
        if len(candidates) != 1:
            return None, "Площадь вне эталонов или подходит нескольким номиналам."
        value = candidates[0]
        shapes = [sample for side in SIDES for sample in self._samples[str(value)][side]]
        if (
            obj.solidity < min(sample[1] for sample in shapes) - 0.075
            or obj.circularity < min(sample[2] for sample in shapes) - 0.12
            or obj.elongation > max(sample[3] for sample in shapes) + 0.16
        ):
            return None, "Форма отличается от образца. Возможен контакт монет или посторонний предмет."
        return value, None

    def analyze(self, image: np.ndarray) -> Result:
        frame = self.rectify(image)
        objects, issues = self._find_objects(frame)
        if not self.calibrated:
            issues.append("Калибровка не завершена. Снимите лицевую и оборотную стороны всех пяти номиналов.")
        if not objects and not issues:
            issues.append("Монеты не найдены. Проверьте поле и снимок.")
        near = self._neighboring(objects)
        detections = []
        for number, obj in enumerate(objects, 1):
            value, reason = self._classify(obj, number in near)
            detections.append(Detection(number, value, reason, obj.area, obj.center))
            color = (40, 155, 30) if value is not None else (0, 80, 255)
            cv2.drawContours(frame, [obj.contour], 0, color, 2, cv2.LINE_AA)
            text = f"{number}: {value if value is not None else '?'}"
            x, y = obj.center
            x = max(0, min(x + 4, frame.shape[1] - 80))
            y = max(17, y - 4)
            cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 4, cv2.LINE_AA)
            cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        return Result(frame, tuple(detections), tuple(issues))

    def save(self, path: str | Path) -> None:
        path = Path(path)
        metadata = {
            "version": 1,
            "frame_shape": self.frame_shape,
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "samples": self._samples,
        }
        temp = None
        try:
            with NamedTemporaryFile(dir=path.parent, prefix="calibration-", delete=False) as handle:
                temp = Path(handle.name)
                np.savez_compressed(
                    handle, metadata=json.dumps(metadata), matrix=self.matrix, background=self.background
                )
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: str | Path) -> VisionModel:
        try:
            with Path(path).open("rb") as handle, np.load(handle, allow_pickle=False) as data:
                metadata = json.loads(data["metadata"].item())
                matrix = data["matrix"]
                background = data["background"]
            frame_shape = tuple(metadata["frame_shape"])
            width = float(metadata["width_mm"])
            height = float(metadata["height_mm"])
            samples = metadata["samples"]
            if (
                metadata["version"] != 1
                or len(frame_shape) != 2
                or any(type(size) is not int or size < 50 for size in frame_shape)
                or matrix.shape != (3, 3)
                or not np.all(np.isfinite(matrix))
                or abs(np.linalg.det(matrix)) < 1e-12
                or not all(50 <= size <= 3000 for size in (width, height))
                or set(samples) != set(map(str, DENOMINATIONS))
            ):
                raise ValueError("calibration metadata")
            _validate_image(background)
            if max(background.shape[:2]) > 1401:
                raise ValueError("background size")
            for values in samples.values():
                if set(values) != set(SIDES):
                    raise ValueError("calibration sides")
                for side_samples in values.values():
                    for sample in side_samples:
                        if len(sample) != 4 or any(not isfinite(metric) or metric <= 0 for metric in sample):
                            raise ValueError("calibration sample")
            return cls(frame_shape, matrix, width, height, background, samples)
        except (OSError, TypeError, ValueError, KeyError, AttributeError, EOFError, BadZipFile) as error:
            raise VisionError("Не удалось прочитать калибровку. Откройте исправный файл или выполните её заново.") from error

