"""Single-row calibration in fixed camera coordinates, without metric scale."""
from __future__ import annotations

from copy import deepcopy

import cv2
import numpy as np

from .vision import DENOMINATIONS, VisionError, VisionModel, _validate_image


class RowModel(VisionModel):
    measure_row_edges = True

    @property
    def calibrated(self):
        return all(any(self._samples[str(d)].values()) for d in DENOMINATIONS)

    def calibration_summary(self):
        summary = super().calibration_summary()
        for entry in summary.values():
            entry["area_min_px2"] = entry.pop("area_min_mm2")
            entry["area_max_px2"] = entry.pop("area_max_mm2")
        return summary

    @staticmethod
    def side(obj):
        return "front" if obj.brightness_delta > 0 else "back"

    def _classify(self, obj, near):
        value, reason = super()._classify(obj, near)
        if value is None:
            return None, reason
        if abs(obj.brightness_delta) < 24 or not self._samples[str(value)][self.side(obj)]:
            return None, "Эта сторона не проверена. Переверните монету или сохраните перевёрнутый ряд."
        if not self.regular(obj):
            return None, "Нечёткая или искажённая граница. Проверьте фокус и раздвиньте монеты."
        return value, None

    @staticmethod
    def regular(obj):
        polygon = cv2.approxPolyDP(obj.contour, 0.017 * cv2.arcLength(obj.contour, True), True)
        return (6 <= len(polygon) <= 12 and obj.solidity >= .94 and obj.circularity >= .73
                and obj.elongation <= 1.25 and obj.edge_strength >= 0.10)

    @classmethod
    def from_row_background(cls, image):
        _validate_image(image)
        h, w = image.shape[:2]
        scale = min(1, 1200 / max(w, h))
        width, height = round(w * scale), round(h * scale)
        if min(width, height) < 80:
            raise VisionError("Поле слишком узкое. Поместите весь ряд в кадр.")
        matrix = np.diag([(width-1)/(w-1), (height-1)/(h-1), 1.0])
        small = cv2.warpPerspective(image, matrix, (width, height))
        # Fit a gently varying background plane using the majority of the image.
        # The excluded high-residual samples contain coins, lettering and shadows.
        ys, xs = np.mgrid[0:height:8, 0:width:8]
        design = np.column_stack((xs.ravel()/width, ys.ravel()/height, np.ones(xs.size)))
        colors = small[ys, xs].reshape(-1, 3).astype(float)
        median = np.median(colors, axis=0)
        keep = np.max(abs(colors-median), axis=1) < 28
        for _ in range(2):
            if keep.mean() < .69:
                raise VisionError("Нужен однотонный матовый фон среднего тона. Уберите предметы и резкие тени.")
            fit = np.linalg.lstsq(design[keep], colors[keep], rcond=None)[0]
            keep = np.max(abs(colors-design@fit), axis=1) < 10
        planes = (np.arange(width)[None, :, None]/width*fit[0]
                  + np.arange(height)[:, None, None]/height*fit[1] + fit[2])
        luminance = planes.mean(axis=2)
        if luminance.min() < 48 or luminance.max() > 210 or np.ptp(luminance) > 52:
            raise VisionError("Выровняйте свет и используйте матовый коврик среднего тона.")
        background = np.uint8(np.clip(planes, 0, 255))
        return cls((h, w), matrix, width-1, height-1, background)

    @classmethod
    def propose(cls, image, previous=None):
        model = deepcopy(previous) if previous is not None else cls.from_row_background(image)
        frame = model.rectify(image)
        objects, issues = model._find_objects(frame)
        if issues:
            raise VisionError(issues[0])
        if len(objects) != 5:
            raise VisionError(f"Найдено контуров: {len(objects)}. Оставьте пять монет в один ряд с зазорами.")
        if model._neighboring(objects):
            raise VisionError("Раздвиньте соседние монеты. Между ними должен быть виден фон.")
        objects.sort(key=lambda obj: obj.center[0])
        centers = np.array([obj.center for obj in objects])
        typical = np.median([obj.box[3] for obj in objects])
        if np.ptp(centers[:, 1]) > .48 * typical:
            raise VisionError("Выровняйте центры пяти монет по горизонтали слева направо.")
        for a, b in zip(objects, objects[1:]):
            if b.box[0] - a.box[0] - a.box[2] < max(5, .09*typical):
                raise VisionError("Увеличьте промежутки между монетами в ряду.")
        for d, obj in zip(DENOMINATIONS, objects):
            if model._at_edge(obj):
                raise VisionError("Монета у края. Перенесите весь ряд внутрь кадра.")
            if (obj.area < 200 or not model.regular(obj) or abs(obj.brightness_delta) < 28):
                raise VisionError(f"Проверьте образец {d}: нужен чёткий отдельный контур на контрастном фоне.")
            side = model.side(obj)
            if previous is not None:
                bounds = previous._range(d)
                if not bounds[0] * .96 <= obj.area <= bounds[1] * 1.04:
                    raise VisionError(f"Размер в позиции {d} изменился. Проверьте порядок, высоту камеры и масштаб.")
                if previous._samples[str(d)][side]:
                    raise VisionError(f"Переверните монету в позиции {d}, сохраняя порядок ряда.")
            model._samples[str(d)][side].append([obj.area, obj.solidity, obj.circularity, obj.elongation])
        bands = sorted((model._range(d), d) for d in DENOMINATIONS)
        for ((_, high), a), ((low, _), b) in zip(bands, bands[1:]):
            if low <= high * 1.03:
                raise VisionError(f"Размеры {a} и {b} слишком близки. Проверьте образцы и резкость; при повторе используйте ручной пересчёт.")
        annotated = frame.copy()
        for d, obj in zip(DENOMINATIONS, objects):
            cv2.drawContours(annotated, [obj.contour], 0, (35, 180, 65), 3)
            x, y = obj.center
            for color, line in [((0, 0, 0), 5), ((255, 255, 255), 2)]:
                cv2.putText(annotated, str(d), (x-8, y+6), cv2.FONT_HERSHEY_SIMPLEX, .75, color, line, cv2.LINE_AA)
        return model, annotated
