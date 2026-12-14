"""Versioned AprilTag Wide mat geometry, detection, verification and rectification."""
from functools import lru_cache
import json
from pathlib import Path

import cv2 as cv
import numpy as np

ROOT = Path(__file__).resolve().parent
SPEC_PATH = ROOT / 'mat_spec.json'
SPEC = json.loads(SPEC_PATH.read_text('utf8'))

SPEC_VERSION = SPEC['version']
PROFILE_VERSION = int(SPEC['profileVersion'])
PX_PER_MM = float(SPEC['pxPerMm'])
LEGACY_TAG_IDS = frozenset(int(i) for i in SPEC['legacyTagIds'])
MATS = SPEC['mats']

_TAG_TO_MAT = {
    int(tag['id']): mat_id
    for mat_id, mat in MATS.items()
    for tag in mat['tags']
}
_MAT_ID_SETS = {
    mat_id: frozenset(int(tag['id']) for tag in mat['tags'])
    for mat_id, mat in MATS.items()
}


def rectified_size(mat_id):
    mat = MATS[mat_id]
    return int(round(mat['widthMm'] * PX_PER_MM)), int(round(mat['heightMm'] * PX_PER_MM))


@lru_cache(maxsize=4)
def coin_mask(mat_id):
    """Exact binary mask for the union of the two Wide coin rectangles."""
    mat = MATS[mat_id]
    fw, fh = rectified_size(mat_id)
    mask = np.zeros((fh, fw), np.uint8)
    for x0, y0, x1, y1 in mat['coinRectsMm']:
        p0 = (int(round(x0 * PX_PER_MM)), int(round(y0 * PX_PER_MM)))
        p1 = (int(round(x1 * PX_PER_MM)) - 1, int(round(y1 * PX_PER_MM)) - 1)
        cv.rectangle(mask, p0, p1, 255, -1)
    return mask


def coin_polygon_px(mat_id):
    mat = MATS[mat_id]
    return [[round(x * PX_PER_MM, 1), round(y * PX_PER_MM, 1)] for x, y in mat['coinPolygonMm']]


def _make_detector(refine):
    if not hasattr(cv, 'aruco') or not hasattr(cv.aruco, 'DICT_APRILTAG_36h11'):
        raise ValueError('Установленная сборка OpenCV не поддерживает AprilTag (aruco).')
    dictionary = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_APRILTAG_36h11)
    params = cv.aruco.DetectorParameters()
    params.cornerRefinementMethod = refine
    params.adaptiveThreshWinSizeMin = 5
    params.adaptiveThreshWinSizeMax = 45
    params.adaptiveThreshWinSizeStep = 10
    params.minMarkerPerimeterRate = 0.015
    params.maxMarkerPerimeterRate = 2.0
    params.polygonalApproxAccuracyRate = 0.05
    return cv.aruco.ArucoDetector(dictionary, params)


@lru_cache(maxsize=4)
def _cached_detector(refine):
    return _make_detector(refine)


def _detect_tags_raw(gray):
    """Run AprilTag 36h11 detection with fallback passes for tough lighting/tilt."""
    det_subpix = _cached_detector(cv.aruco.CORNER_REFINE_SUBPIX)
    corners, ids, _ = det_subpix.detectMarkers(gray)
    best = (corners, ids)
    if ids is not None and len(ids) >= 4:
        return best
    det_at = _cached_detector(cv.aruco.CORNER_REFINE_APRILTAG)
    c2, i2, _ = det_at.detectMarkers(gray)
    if i2 is not None and (best[1] is None or len(i2) > len(best[1])):
        best = (c2, i2)
    if best[1] is not None and len(best[1]) >= 4:
        return best
    clahe = cv.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(gray)
    c3, i3, _ = det_subpix.detectMarkers(clahe)
    if i3 is not None and (best[1] is None or len(i3) > len(best[1])):
        best = (c3, i3)
    return best


def _quad_angles_deg(pts):
    angles = []
    for i in range(4):
        prev = pts[(i - 1) % 4]
        curr = pts[i]
        nxt = pts[(i + 1) % 4]
        v1 = prev - curr
        v2 = nxt - curr
        n1 = float(np.linalg.norm(v1))
        n2 = float(np.linalg.norm(v2))
        if n1 < 1e-6 or n2 < 1e-6:
            return [0.0, 0.0, 0.0, 0.0]
        cos_a = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
        angles.append(float(np.degrees(np.arccos(cos_a))))
    return angles


def _measure_tag_sharpness(rect_gray, mat, avg_ppm):
    """Measure distance-normalized directional sharpness on the four printed AprilTags."""
    fh, fw = rect_gray.shape[:2]
    s = mat['tagSizeMm']
    # Compensate mildly if source image was slightly lower resolution than PX_PER_MM,
    # so a sharp distant shot is not misflagged while blurred shots still fail.
    upsample = min(1.8, max(1.0, PX_PER_MM / max(1.0, avg_ppm)))
    contrasts, min_dirs = [], []
    for tag in mat['tags']:
        x0 = max(0, int(round((tag['xMm'] - 2.0) * PX_PER_MM)))
        y0 = max(0, int(round((tag['yMm'] - 2.0) * PX_PER_MM)))
        x1 = min(fw, int(round((tag['xMm'] + s + 2.0) * PX_PER_MM)))
        y1 = min(fh, int(round((tag['yMm'] + s + 2.0) * PX_PER_MM)))
        patch = rect_gray[y0:y1, x0:x1].astype(np.float32)
        if patch.size < 400:
            continue
        lo, hi = np.percentile(patch, [10, 90])
        contrast = float(hi - lo)
        contrasts.append(contrast)
        norm = (patch - lo) / max(1.0, contrast)
        gx = cv.Sobel(norm, cv.CV_32F, 1, 0, ksize=3)
        gy = cv.Sobel(norm, cv.CV_32F, 0, 1, ksize=3)
        d1 = (gx + gy) * 0.70710678
        d2 = (gx - gy) * 0.70710678
        dirs = [float(np.percentile(np.abs(a), 98)) * upsample for a in (gx, gy, d1, d2)]
        min_dirs.append(min(dirs))
    if not contrasts:
        return 0.0, 0.0
    return float(np.median(contrasts)), float(np.median(min_dirs))


def rectify_wide_mat(frame):
    """Detect A4/A3 Wide AprilTag mat on the full photo, verify geometry and rectify at fixed px/mm."""
    h, w = frame.shape[:2]
    if min(h, w) < 480:
        raise ValueError('Снимок слишком маленький. Снимите лист целиком в хорошем качестве.')
    gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
    corners, ids = _detect_tags_raw(gray)
    if ids is None or len(ids) == 0:
        raise ValueError('Метки AprilTag не найдены. Убедитесь, что в кадре весь лист с четырьмя метками, и переснимите.')

    raw_ids = [int(i) for i in ids.flatten()]
    legacy_seen = sorted({i for i in raw_ids if i in LEGACY_TAG_IDS})
    if legacy_seen:
        raise ValueError(
            f'Обнаружены старые метки (ID {", ".join(map(str, legacy_seen))}). '
            'Распечатайте новый шаблон Wide (A4: ID 8–11 или A3: ID 12–15).'
        )

    counts = {}
    for tid in raw_ids:
        counts[tid] = counts.get(tid, 0) + 1
    dups = sorted(tid for tid, cnt in counts.items() if cnt > 1)
    if dups:
        raise ValueError(
            f'Обнаружена дублирующаяся метка (ID {", ".join(map(str, dups))}). '
            'Уберите второй лист из кадра и переснимите.'
        )

    unknown = sorted(tid for tid in counts if tid not in _TAG_TO_MAT)
    if unknown:
        raise ValueError(
            f'В кадре посторонние метки (ID {", ".join(map(str, unknown))}). '
            'Используйте только шаблон Wide (A4: 8–11 или A3: 12–15) и переснимите.'
        )

    matched_mats = sorted({_TAG_TO_MAT[tid] for tid in counts})
    if len(matched_mats) > 1:
        raise ValueError('В кадре смешаны метки форматов A4 и A3. Оставьте один лист и переснимите.')

    mat_id = matched_mats[0]
    mat = MATS[mat_id]
    expected_ids = _MAT_ID_SETS[mat_id]
    found_ids = set(counts)
    if found_ids != expected_ids:
        missing = sorted(expected_ids - found_ids)
        raise ValueError(
            f'Видны не все метки поля {mat["label"]} ({len(found_ids)} из 4, не хватает ID '
            f'{", ".join(map(str, missing))}). Освободите углы листа и переснимите.'
        )

    by_id = {int(tid): c[0].astype(np.float64) for tid, c in zip(raw_ids, corners)}
    s_mm = float(mat['tagSizeMm'])
    tags = mat['tags']  # ordered TL, TR, BR, BL

    img_centers = np.array([by_id[int(t['id'])].mean(axis=0) for t in tags], dtype=np.float64)
    dst_centers = np.array(
        [[(t['xMm'] + s_mm / 2.0) * PX_PER_MM, (t['yMm'] + s_mm / 2.0) * PX_PER_MM] for t in tags],
        dtype=np.float64,
    )

    # Signed area in image coordinates (y down): clockwise TL->TR->BR->BL must be > 0.
    x_c, y_c = img_centers[:, 0], img_centers[:, 1]
    signed_area = 0.5 * float(np.sum(x_c * np.roll(y_c, -1) - np.roll(x_c, -1) * y_c))
    if signed_area <= 0:
        raise ValueError('Нарушен порядок меток или снимок отзеркален. Переснимите задней камерой.')
    if not cv.isContourConvex(img_centers.astype(np.float32)):
        raise ValueError('Геометрия поля искажена. Расправьте лист на ровной поверхности и переснимите.')

    H_coarse = cv.getPerspectiveTransform(
        dst_centers.astype(np.float32), img_centers.astype(np.float32)
    )
    src_pts, dst_pts, shifts = [], [], []
    for tag in tags:
        tid = int(tag['id'])
        det_c = by_id[tid]
        if (det_c[:, 0].min() < 1.0 or det_c[:, 1].min() < 1.0 or
                det_c[:, 0].max() > w - 2.0 or det_c[:, 1].max() > h - 2.0):
            raise ValueError('Одна из меток обрезана краем кадра. Снимите лист целиком с небольшим запасом.')
        x, y = float(tag['xMm']), float(tag['yMm'])
        sheet_c = np.array([
            [x * PX_PER_MM, y * PX_PER_MM],
            [(x + s_mm) * PX_PER_MM, y * PX_PER_MM],
            [(x + s_mm) * PX_PER_MM, (y + s_mm) * PX_PER_MM],
            [x * PX_PER_MM, (y + s_mm) * PX_PER_MM],
        ], dtype=np.float64)
        pred_img = cv.perspectiveTransform(sheet_c[:, None, :].astype(np.float32), H_coarse)[:, 0, :].astype(np.float64)
        best_shift, best_err = 0, float('inf')
        for sh in range(4):
            cand = np.roll(det_c, -sh, axis=0)
            err = float(np.mean(np.linalg.norm(cand - pred_img, axis=1)))
            if err < best_err:
                best_err = err
                best_shift = sh
        shifts.append(best_shift)
        src_pts.append(np.roll(det_c, -best_shift, axis=0))
        dst_pts.append(sheet_c)

    if len(set(shifts)) != 1 or shifts[0] not in (0, 2):
        raise ValueError('Неверная ориентация меток на листе (проверьте склейку двух листов A4). Переснимите.')

    src_all = np.vstack(src_pts).astype(np.float64)
    dst_all = np.vstack(dst_pts).astype(np.float64)
    H, _ = cv.findHomography(src_all, dst_all, method=0)
    if H is None or not np.all(np.isfinite(H)):
        raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист и переснимите.')
    try:
        H_inv = np.linalg.inv(H)
    except np.linalg.LinAlgError as exc:
        raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист и переснимите.') from exc
    if not np.all(np.isfinite(H_inv)):
        raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист и переснимите.')

    proj_dst = cv.perspectiveTransform(src_all[:, None, :], H)[:, 0, :]
    err_mm = np.linalg.norm(proj_dst - dst_all, axis=1) / PX_PER_MM
    proj_src = cv.perspectiveTransform(dst_all[:, None, :], H_inv)[:, 0, :]
    err_src = np.linalg.norm(proj_src - src_all, axis=1)
    max_err_mm = float(np.max(err_mm))
    mean_err_mm = float(np.mean(err_mm))
    max_err_src = float(np.max(err_src))

    fw, fh = rectified_size(mat_id)
    sheet_corners = np.array([[0.0, 0.0], [fw, 0.0], [fw, fh], [0.0, fh]], dtype=np.float64)
    hom = (H_inv @ np.hstack([sheet_corners, np.ones((4, 1))]).T).T
    if np.any(hom[:, 2] <= 1e-3):
        raise ValueError('Слишком сильный наклон камеры. Держите телефон ближе к вертикали и переснимите.')

    top_px = float(np.linalg.norm(img_centers[1] - img_centers[0]))
    right_px = float(np.linalg.norm(img_centers[2] - img_centers[1]))
    bottom_px = float(np.linalg.norm(img_centers[3] - img_centers[2]))
    left_px = float(np.linalg.norm(img_centers[0] - img_centers[3]))
    span_x_mm = float(tags[1]['xMm'] - tags[0]['xMm'])
    span_y_mm = float(tags[3]['yMm'] - tags[0]['yMm'])
    ppm_edges = [top_px / span_x_mm, bottom_px / span_x_mm, left_px / span_y_mm, right_px / span_y_mm]
    min_ppm = min(ppm_edges)
    avg_ppm = float(np.mean(ppm_edges))

    persp = max(
        top_px / max(1.0, bottom_px),
        bottom_px / max(1.0, top_px),
        left_px / max(1.0, right_px),
        right_px / max(1.0, left_px),
    )
    ppm_x = (top_px + bottom_px) / (2.0 * span_x_mm)
    ppm_y = (left_px + right_px) / (2.0 * span_y_mm)
    aniso = max(ppm_x / max(1e-6, ppm_y), ppm_y / max(1e-6, ppm_x))
    angles = _quad_angles_deg(img_centers)
    if persp > 2.15 or aniso > 1.65 or min(angles) < 45.0 or max(angles) > 135.0:
        raise ValueError('Слишком сильный наклон камеры. Держите телефон ближе к вертикали над листом и переснимите.')

    if min_ppm < 1.35:
        raise ValueError('Телефон слишком далеко от листа. Поднесите ближе и переснимите.')

    rectified = cv.warpPerspective(frame, H, (fw, fh), flags=cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)
    rect_gray = cv.cvtColor(rectified, cv.COLOR_BGR2GRAY)
    contrast, sharpness = _measure_tag_sharpness(rect_gray, mat, avg_ppm)
    if contrast < 40.0:
        raise ValueError('Низкий контраст меток или засвет. Выровняйте освещение и переснимите.')
    if sharpness < 0.92:
        raise ValueError('Кадр смазан или не в фокусе. Зафиксируйте руку на секунду и переснимите.')

    if max_err_mm > 0.75 or mean_err_mm > 0.50 or max_err_src > max(5.0, 0.008 * min(h, w)):
        raise ValueError(
            'Ненадёжная геометрия поля (лист согнут, смещён стык или метки искажены). '
            'Расправьте лист и переснимите.'
        )

    # Also verify that the entire notched coin polygon projects inside the source photo.
    poly_px = np.array(coin_polygon_px(mat_id), dtype=np.float64)
    poly_src = cv.perspectiveTransform(poly_px[:, None, :], H_inv)[:, 0, :]
    if (poly_src[:, 0].min() < -2.0 or poly_src[:, 1].min() < -2.0 or
            poly_src[:, 0].max() > w + 1.0 or poly_src[:, 1].max() > h + 1.0):
        raise ValueError('Рабочая зона поля частично вышла за край кадра. Снимите лист целиком.')

    info = dict(
        id=mat_id,
        label=mat['label'],
        version=SPEC_VERSION,
        pxPerMm=PX_PER_MM,
        widthMm=mat['widthMm'],
        heightMm=mat['heightMm'],
        polygonPx=coin_polygon_px(mat_id),
        reprojErrMm=round(max_err_mm, 2),
        minPpm=round(min_ppm, 2),
        sharpness=round(sharpness, 2),
    )
    return rectified, info, coin_mask(mat_id)
