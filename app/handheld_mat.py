"""AprilTag mat geometry, multi-scale detection, and perspective rectification."""
from functools import lru_cache
import json
import math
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

# Support both Wide mats (A4: 8-11, A3: 12-15) and earlier A4 (0-3) / A3 (4-7) AprilTag sheets
# so any printed AprilTag sheet works out of the box.
MATS = dict(SPEC['mats'])
MATS.setdefault('a4_std', {
    'id': 'a4_std',
    'label': 'A4 AprilTag',
    'widthMm': 297,
    'heightMm': 210,
    'tagSizeMm': 24,
    'tagOrder': ['tl', 'tr', 'br', 'bl'],
    'tags': [
        {'id': 0, 'corner': 'tl', 'xMm': 12, 'yMm': 12},
        {'id': 1, 'corner': 'tr', 'xMm': 261, 'yMm': 12},
        {'id': 2, 'corner': 'br', 'xMm': 261, 'yMm': 174},
        {'id': 3, 'corner': 'bl', 'xMm': 12, 'yMm': 174},
    ],
    'coinRectsMm': SPEC['mats']['a4_wide']['coinRectsMm'],
    'coinPolygonMm': SPEC['mats']['a4_wide']['coinPolygonMm'],
})
MATS.setdefault('a3_std', {
    'id': 'a3_std',
    'label': 'A3 AprilTag',
    'widthMm': 420,
    'heightMm': 297,
    'tagSizeMm': 32,
    'tagOrder': ['tl', 'tr', 'br', 'bl'],
    'tags': [
        {'id': 4, 'corner': 'tl', 'xMm': 12, 'yMm': 12},
        {'id': 5, 'corner': 'tr', 'xMm': 376, 'yMm': 12},
        {'id': 6, 'corner': 'br', 'xMm': 376, 'yMm': 253},
        {'id': 7, 'corner': 'bl', 'xMm': 12, 'yMm': 253},
    ],
    'coinRectsMm': SPEC['mats']['a3_wide']['coinRectsMm'],
    'coinPolygonMm': SPEC['mats']['a3_wide']['coinPolygonMm'],
})

_MAT_PRIORITY = ('a4_wide', 'a3_wide', 'a4_std', 'a3_std')
_TAG_TO_MAT = {
    int(tag['id']): mat_id
    for mat_id in _MAT_PRIORITY
    for tag in MATS[mat_id]['tags']
}
_MAT_ID_SETS = {
    mat_id: frozenset(int(tag['id']) for tag in MATS[mat_id]['tags'])
    for mat_id in _MAT_PRIORITY
}


def rectified_size(mat_id):
    mat = MATS[mat_id]
    return int(round(mat['widthMm'] * PX_PER_MM)), int(round(mat['heightMm'] * PX_PER_MM))


@lru_cache(maxsize=8)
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


@lru_cache(maxsize=8)
def tag_exclusion_mask(mat_id, quiet_mm=5.5):
    """Exact rectified binary mask covering all four AprilTag squares plus quiet zone."""
    mat = MATS[mat_id]
    fw, fh = rectified_size(mat_id)
    mask = np.zeros((fh, fw), np.uint8)
    s = float(mat['tagSizeMm'])
    for tag in mat['tags']:
        x0 = max(0, int(math.floor((tag['xMm'] - quiet_mm) * PX_PER_MM)))
        y0 = max(0, int(math.floor((tag['yMm'] - quiet_mm) * PX_PER_MM)))
        x1 = min(fw, int(math.ceil((tag['xMm'] + s + quiet_mm) * PX_PER_MM)))
        y1 = min(fh, int(math.ceil((tag['yMm'] + s + quiet_mm) * PX_PER_MM)))
        cv.rectangle(mask, (x0, y0), (x1 - 1, y1 - 1), 255, -1)
    return mask


@lru_cache(maxsize=4)
def mat_region(mat_id):
    """The rectified sheet geometry is fixed; cache only masks, never a camera image."""
    roi = cv.bitwise_and(coin_mask(mat_id), cv.bitwise_not(tag_exclusion_mask(mat_id)))
    distance = cv.distanceTransform(roi, cv.DIST_L2, 5)
    roi.flags.writeable = distance.flags.writeable = False
    return roi, distance


def coin_polygon_px(mat_id):
    mat = MATS[mat_id]
    return [[round(x * PX_PER_MM, 1), round(y * PX_PER_MM, 1)] for x, y in mat['coinPolygonMm']]


@lru_cache(maxsize=4)
def _cached_detector(refine, fast=False):
    if not hasattr(cv, 'aruco') or not hasattr(cv.aruco, 'DICT_APRILTAG_36h11'):
        raise ValueError('Установленная сборка OpenCV не поддерживает AprilTag (aruco).')
    dictionary = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_APRILTAG_36h11)
    params = cv.aruco.DetectorParameters()
    params.cornerRefinementMethod = refine
    params.adaptiveThreshWinSizeMin = 3
    params.adaptiveThreshWinSizeMax = 27 if fast else 53
    params.adaptiveThreshWinSizeStep = 12 if fast else 8
    params.minMarkerPerimeterRate = 0.008
    params.maxMarkerPerimeterRate = 3.5
    params.polygonalApproxAccuracyRate = 0.06
    return cv.aruco.ArucoDetector(dictionary, params)


def _has_complete_mat(by_id, counts, allow_legacy=True):
    allowed = _MAT_PRIORITY if allow_legacy else ('a4_wide', 'a3_wide')
    for mat_id in allowed:
        req = _MAT_ID_SETS[mat_id]
        if req <= set(by_id) and all(counts.get(i, 0) == 1 for i in req):
            return True
    return False


def _quick_tags(gray, allow_legacy):
    """Locate just the tags on a small image, then measure all 16 corners on the original."""
    h, w = gray.shape
    # Use integer reductions on common 1080p and 4K camera frames. Resize only
    # this grayscale search image; neither the colour image nor the mat is scaled.
    divisor = max(1, (max(h, w) + 1151) // 1152)
    if divisor > 4 or min(h, w) < 480:
        return None
    small = cv.resize(gray, (w // divisor, h // divisor), interpolation=cv.INTER_AREA) if divisor > 1 else gray
    detector = _cached_detector(cv.aruco.CORNER_REFINE_NONE, fast=True)
    corners, ids, _ = detector.detectMarkers(small)
    if ids is None or len(ids) != 4:
        return None
    counts = dict.fromkeys(map(int, ids.ravel()), 1)
    if len(counts) != 4 or not _has_complete_mat(counts, counts, allow_legacy):
        return None
    # Small or ambiguous tags go through the full multi-pass detector instead.
    pts = np.array(corners, dtype=np.float32).reshape(4, 4, 2)
    if np.min(np.linalg.norm(pts - np.roll(pts, 1, axis=1), axis=2)) < 24:
        return None
    # OpenCV resize maps pixel centres; use the actual x/y scales even on odd-sized frames.
    scale = np.float32([w / small.shape[1], h / small.shape[0]])
    initial = ((pts + .5) * scale - .5).reshape(-1, 2)
    refined = initial.copy()
    radius = max(5, 2 * divisor)
    cv.cornerSubPix(gray, refined, (radius, radius), (-1, -1),
                    (cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_MAX_ITER, 25, .02))
    if not np.all(np.isfinite(refined)) or np.max(np.abs(refined - initial)) > radius - 1:
        return None
    return dict(zip(counts, refined.reshape(4, 4, 2).astype(np.float64))), counts


def _detect_tags_multiscale(gray, allow_legacy=True):
    """Detect AprilTag 36h11 markers across native, CLAHE, downscaled (close-up) and upscaled (far) passes."""
    h, w = gray.shape[:2]
    quick = _quick_tags(gray, allow_legacy)
    if quick is not None:
        return quick
    det_subpix = _cached_detector(cv.aruco.CORNER_REFINE_SUBPIX)
    by_id = {}
    counts = {}

    def record(corners, ids, scale=1.0, first_pass=False):
        if ids is None or len(ids) == 0:
            return
        seen_this_pass = {}
        for tid_raw, c in zip(ids.flatten(), corners):
            tid = int(tid_raw)
            pts = c[0].astype(np.float64) / scale
            seen_this_pass[tid] = seen_this_pass.get(tid, 0) + 1
            if tid not in by_id:
                by_id[tid] = pts
        for tid, cnt in seen_this_pass.items():
            if first_pass or tid not in counts:
                counts[tid] = cnt
            else:
                counts[tid] = max(counts[tid], cnt)

    # Pass 1: native resolution + subpixel refinement
    c1, i1, _ = det_subpix.detectMarkers(gray)
    record(c1, i1, 1.0, first_pass=True)
    if _has_complete_mat(by_id, counts, allow_legacy):
        return by_id, counts

    # Pass 2: downscaled 0.5x for high-resolution close-ups where tag cells exceed adaptive window
    if max(h, w) >= 1400:
        small = cv.resize(gray, (w // 2, h // 2), interpolation=cv.INTER_AREA)
        cs, is_, _ = det_subpix.detectMarkers(small)
        if is_ is not None and len(is_):
            # Refine corners on native full-res grayscale
            term = (cv.TERM_CRITERIA_EPS + cv.TERM_CRITERIA_MAX_ITER, 20, 0.03)
            refined = []
            for c in cs:
                pts = (c[0] * 2.0).astype(np.float32)
                cv.cornerSubPix(gray, pts, (5, 5), (-1, -1), term)
                refined.append(pts[None, :, :])
            record(refined, is_, 1.0)
            if _has_complete_mat(by_id, counts, allow_legacy):
                return by_id, counts

    # Pass 3: CLAHE contrast enhancement for uneven shadow / glare
    clahe = cv.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8)).apply(gray)
    c3, i3, _ = det_subpix.detectMarkers(clahe)
    record(c3, i3, 1.0)
    if _has_complete_mat(by_id, counts, allow_legacy):
        return by_id, counts

    # Pass 4: AprilTag quad detector
    det_at = _cached_detector(cv.aruco.CORNER_REFINE_APRILTAG)
    c4, i4, _ = det_at.detectMarkers(gray)
    record(c4, i4, 1.0)
    if _has_complete_mat(by_id, counts, allow_legacy):
        return by_id, counts

    # Pass 5: 2x bicubic upscale for distant camera / video frames where tags are small (16-28 px)
    up_scale = min(2.2, 3400.0 / max(h, w))
    if up_scale >= 1.25:
        up = cv.resize(gray, (int(round(w * up_scale)), int(round(h * up_scale))), interpolation=cv.INTER_CUBIC)
        cu, iu, _ = det_subpix.detectMarkers(up)
        record(cu, iu, up_scale)
        if not _has_complete_mat(by_id, counts, allow_legacy):
            up_clahe = cv.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(up)
            cu2, iu2, _ = det_subpix.detectMarkers(up_clahe)
            record(cu2, iu2, up_scale)

    return by_id, counts


def rectify_apriltag_plane(frame, strict_wide=False):
    """Detect 4 corner AprilTags at any visible distance/angle and rectify to fixed PX_PER_MM.

    Returns (rectified, H_inv, mat_info, roi_mask, exclude_mask).
    When strict_wide=True (legacy handheld_mat API), enforces Wide IDs 8-15 and strict photo quality checks.
    When strict_wide=False (live camera & photo AprilTag mode), works across any visible distance,
    comfortable handheld angles, hand-taped 2xA4 sheets, and supports IDs 0-15.
    """
    h, w = frame.shape[:2]
    if min(h, w) < (480 if strict_wide else 240):
        raise ValueError('Снимок слишком маленький. Снимите лист целиком в хорошем качестве.')
    gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
    by_id, counts = _detect_tags_multiscale(gray, allow_legacy=not strict_wide)
    if not counts:
        raise ValueError('Метки AprilTag не найдены. Покажите в кадре все 4 квадрата по углам листа.')

    if strict_wide:
        legacy_seen = sorted(i for i in counts if i in LEGACY_TAG_IDS)
        if legacy_seen:
            raise ValueError(
                f'Обнаружены старые метки (ID {", ".join(map(str, legacy_seen))}). '
                'Распечатайте новый шаблон Wide (A4: ID 8–11 или A3: ID 12–15).'
            )

    dups = sorted(tid for tid, cnt in counts.items() if cnt > 1 and tid in _TAG_TO_MAT)
    if dups:
        raise ValueError(
            f'Обнаружена дублирующаяся метка (ID {", ".join(map(str, dups))}). '
            'Оставьте в кадре один лист.'
        )

    allowed_mats = ('a4_wide', 'a3_wide') if strict_wide else _MAT_PRIORITY
    valid_ids = {tid for tid in counts if tid in _TAG_TO_MAT and _TAG_TO_MAT[tid] in allowed_mats}
    if strict_wide:
        unknown = sorted(tid for tid in counts if tid not in valid_ids)
        if unknown:
            raise ValueError(
                f'В кадре посторонние метки (ID {", ".join(map(str, unknown))}). '
                'Используйте шаблон Wide (A4: 8–11 или A3: 12–15).'
            )

    # Check if a complete 4-tag set is present; detect mixed mats cleanly
    matched_mats = sorted({_TAG_TO_MAT[tid] for tid in valid_ids}, key=lambda m: _MAT_PRIORITY.index(m))
    if not matched_mats:
        raise ValueError('В кадре нет угловых меток поля AprilTag (ID 8–15 или 0–7).')

    complete_mats = [m for m in matched_mats if _MAT_ID_SETS[m] <= valid_ids]
    if len(matched_mats) > 1 and (strict_wide or len(complete_mats) != 1):
        raise ValueError('В кадре смешаны метки форматов A4 и A3. Оставьте один лист в кадре.')

    mat_id = complete_mats[0] if complete_mats else matched_mats[0]
    mat = MATS[mat_id]
    expected_ids = _MAT_ID_SETS[mat_id]
    found_for_mat = valid_ids & expected_ids
    if found_for_mat != expected_ids:
        missing = sorted(expected_ids - found_for_mat)
        raise ValueError(
            f'Видны не все метки поля {mat["label"]} ({len(found_for_mat)} из 4, не хватает ID '
            f'{", ".join(map(str, missing))}). Покажите все 4 угла листа в кадре.'
        )

    s_mm = float(mat['tagSizeMm'])
    tags = mat['tags']  # ordered TL, TR, BR, BL

    img_centers = np.array([by_id[int(t['id'])].mean(axis=0) for t in tags], dtype=np.float64)
    dst_centers = np.array(
        [[(t['xMm'] + s_mm / 2.0) * PX_PER_MM, (t['yMm'] + s_mm / 2.0) * PX_PER_MM] for t in tags],
        dtype=np.float64,
    )

    x_c, y_c = img_centers[:, 0], img_centers[:, 1]
    signed_area = 0.5 * float(np.sum(x_c * np.roll(y_c, -1) - np.roll(x_c, -1) * y_c))
    if signed_area <= 0:
        raise ValueError('Нарушен порядок меток или кадр отзеркален. Используйте заднюю камеру.')
    if not cv.isContourConvex(img_centers.astype(np.float32)):
        raise ValueError('Геометрия поля искажена. Расправьте лист на ровной поверхности.')

    H_coarse = cv.getPerspectiveTransform(
        dst_centers.astype(np.float32), img_centers.astype(np.float32)
    )
    src_pts, dst_pts, shifts = [], [], []
    for tag in tags:
        tid = int(tag['id'])
        det_c = by_id[tid]
        if strict_wide and (det_c[:, 0].min() < 1.0 or det_c[:, 1].min() < 1.0 or
                            det_c[:, 0].max() > w - 2.0 or det_c[:, 1].max() > h - 2.0):
            raise ValueError('Одна из меток обрезана краем кадра. Снимите лист целиком с небольшим запасом.')
        x, y = float(tag['xMm']), float(tag['yMm'])
        sheet_c = np.array([
            [x * PX_PER_MM, y * PX_PER_MM],
            [(x + s_mm) * PX_PER_MM, y * PX_PER_MM],
            [(x + s_mm) * PX_PER_MM, (y + s_mm) * PX_PER_MM],
            [x * PX_PER_MM, (y + s_mm) * PX_PER_MM],
        ], dtype=np.float64)
        pred_img = cv.perspectiveTransform(sheet_c[:, None, :].astype(np.float32), H_coarse)[:, 0, :].astype(np.float32)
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

    corners_consistent = len(set(shifts)) == 1 and shifts[0] in (0, 2)
    if strict_wide and not corners_consistent:
        raise ValueError('Неверная ориентация меток на листе (проверьте склейку двух листов A4). Переснимите.')

    src_all = np.vstack(src_pts).astype(np.float64)
    dst_all = np.vstack(dst_pts).astype(np.float64)
    H = None
    max_err_mm = 0.0
    mean_err_mm = 0.0
    max_err_src = 0.0

    if corners_consistent:
        H_cand, _ = cv.findHomography(src_all, dst_all, method=0)
        if H_cand is not None and np.all(np.isfinite(H_cand)):
            try:
                H_cand_inv = np.linalg.inv(H_cand)
                if np.all(np.isfinite(H_cand_inv)):
                    proj_dst = cv.perspectiveTransform(src_all[:, None, :], H_cand)[:, 0, :]
                    err_mm = np.linalg.norm(proj_dst - dst_all, axis=1) / PX_PER_MM
                    proj_src = cv.perspectiveTransform(dst_all[:, None, :], H_cand_inv)[:, 0, :]
                    err_src = np.linalg.norm(proj_src - src_all, axis=1)
                    max_err_mm = float(np.max(err_mm))
                    mean_err_mm = float(np.mean(err_mm))
                    max_err_src = float(np.max(err_src))
                    if strict_wide or max_err_mm <= 4.0:
                        H = H_cand
            except np.linalg.LinAlgError:
                pass

    # Fallback to 4-center perspective transform when hand-taped 2xA4 or curved sheet has minor corner skew
    if H is None:
        if strict_wide:
            raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист и переснимите.')
        H = cv.getPerspectiveTransform(img_centers.astype(np.float32), dst_centers.astype(np.float32)).astype(np.float64)

    try:
        H_inv = np.linalg.inv(H)
    except np.linalg.LinAlgError as exc:
        raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист.') from exc
    if not np.all(np.isfinite(H_inv)):
        raise ValueError('Не удалось вычислить перспективу поля. Расправьте лист.')

    fw, fh = rectified_size(mat_id)
    sheet_corners = np.array([[0.0, 0.0], [fw, 0.0], [fw, fh], [0.0, fh]], dtype=np.float64)
    hom = (H_inv @ np.hstack([sheet_corners, np.ones((4, 1))]).T).T
    if np.any(hom[:, 2] <= 1e-3):
        raise ValueError('Слишком острый угол камеры. Направьте камеру ближе к листу.')

    top_px = float(np.linalg.norm(img_centers[1] - img_centers[0]))
    right_px = float(np.linalg.norm(img_centers[2] - img_centers[1]))
    bottom_px = float(np.linalg.norm(img_centers[3] - img_centers[2]))
    left_px = float(np.linalg.norm(img_centers[0] - img_centers[3]))
    span_x_mm = float(tags[1]['xMm'] - tags[0]['xMm'])
    span_y_mm = float(tags[3]['yMm'] - tags[0]['yMm'])
    ppm_edges = [top_px / span_x_mm, bottom_px / span_x_mm, left_px / span_y_mm, right_px / span_y_mm]
    min_ppm = min(ppm_edges)
    avg_ppm = float(np.mean(ppm_edges))

    if strict_wide:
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

    if strict_wide:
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
    else:
        if min_ppm < 0.35:
            raise ValueError('Лист слишком мелкий в кадре. Поднесите камеру чуть ближе.')

    poly_px = np.array(coin_polygon_px(mat_id), dtype=np.float64)
    poly_frame = cv.perspectiveTransform(poly_px[:, None, :], H_inv)[:, 0, :]

    if (poly_frame[:, 0].min() < -2.0 or poly_frame[:, 1].min() < -2.0 or
            poly_frame[:, 0].max() > w + 1.0 or poly_frame[:, 1].max() > h + 1.0):
        raise ValueError('Рабочая зона поля частично вышла за край кадра. Снимите лист целиком.')

    info = dict(
        id=mat_id,
        label=mat['label'],
        version=SPEC_VERSION,
        pxPerMm=PX_PER_MM,
        widthMm=mat['widthMm'],
        heightMm=mat['heightMm'],
        polygonPx=coin_polygon_px(mat_id),
        polygonFramePx=np.round(poly_frame, 1).tolist(),
        reprojErrMm=round(max_err_mm, 2),
        minPpm=round(min_ppm, 2),
    )
    return rectified, H_inv, info, coin_mask(mat_id), tag_exclusion_mask(mat_id)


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
    fh, fw = rect_gray.shape[:2]
    s = mat['tagSizeMm']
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
        norm = (patch - np.float32(lo)) / np.float32(max(1.0, contrast))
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
    """Backwards-compatible strict handheld mat rectifier."""
    rectified, _, info, roi_mask, _ = rectify_apriltag_plane(frame, strict_wide=True)
    return rectified, info, roi_mask
