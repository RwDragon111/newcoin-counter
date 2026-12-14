"""End-to-end verification for handheld AprilTag Wide mat mode (A4, A3, 2xA4, UI, HTTPS/TLS)."""
import http.client
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import urllib.request

import cv2 as cv
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
sys.path.insert(0, str(APP))

from handheld_mat import MATS, PX_PER_MM, PROFILE_VERSION, SPEC, SPEC_VERSION, rectify_wide_mat
from local_cert import prepare
from vision import FLATS, VALUES, detect

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None


_DCT = cv.aruco.getPredefinedDictionary(cv.aruco.DICT_APRILTAG_36h11)
_PDF_CACHE = {}


def render_mat_canvas(pdf_name, dpi=150):
    """Render actual PDF template into a BGR sheet image (joining 2xA4 pages side-by-side)."""
    key = (pdf_name, dpi)
    if key in _PDF_CACHE:
        return _PDF_CACHE[key].copy()
    path = APP / 'mats' / pdf_name
    assert path.exists(), f'Missing PDF template: {path}'
    assert pdfium is not None, 'pypdfium2 required to render PDF templates'
    doc = pdfium.PdfDocument(str(path))
    pages = [cv.cvtColor(doc[i].render(scale=dpi / 72.0).to_numpy(), cv.COLOR_RGB2BGR) for i in range(len(doc))]
    img = np.hstack(pages) if len(pages) == 2 else pages[0]
    _PDF_CACHE[key] = img
    return img.copy()


def _draw_engraved_value(img, cx, cy, flat_px, val, angle_deg=0.0):
    text = str(val)
    font = cv.FONT_HERSHEY_SIMPLEX
    scale = flat_px / (56.0 if len(text) == 2 else 44.0)
    thick = max(2, int(round(flat_px / 17.0)))
    (tw, th), _ = cv.getTextSize(text, font, scale, thick)
    sz = int(math.ceil(flat_px * 1.4)) | 1
    mask = np.zeros((sz, sz), np.uint8)
    tx = int(round((sz - tw) / 2.0))
    ty = int(round((sz + th) / 2.0))
    cv.putText(mask, text, (tx, ty), font, scale, 255, thick, cv.LINE_AA)
    if angle_deg:
        M = cv.getRotationMatrix2D((sz / 2.0, sz / 2.0), angle_deg, 1.0)
        mask = cv.warpAffine(mask, M, (sz, sz), flags=cv.INTER_LINEAR)
    x0 = int(round(cx - sz / 2.0))
    y0 = int(round(cy - sz / 2.0))
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(img.shape[1], x0 + sz), min(img.shape[0], y0 + sz)
    sub = mask[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0]
    if sub.size:
        alpha = (sub.astype(np.float32) / 255.0)[..., None] * 0.58
        patch = img[iy0:iy1, ix0:ix1].astype(np.float32)
        # Warm laser-etched wood stroke (stays warm wood tone, darker than face)
        dark = np.array([72.0, 126.0, 164.0], np.float32)
        img[iy0:iy1, ix0:ix1] = np.clip(patch * (1.0 - alpha) + dark * alpha, 0, 255).astype(np.uint8)


def draw_coin_mm(sheet, mat_id, x_mm, y_mm, value, side='A', angle_deg=0.0, engrave=True, scale_mul=1.0):
    mat = MATS[mat_id]
    h, w = sheet.shape[:2]
    ppm_x = w / mat['widthMm']
    ppm_y = h / mat['heightMm']
    ppm = (ppm_x + ppm_y) / 2.0
    cx = x_mm * ppm_x
    cy = y_mm * ppm_y
    flat_mm = float(FLATS[VALUES.index(value)]) * scale_mul
    flat_px = flat_mm * ppm
    r = flat_px / (2.0 * math.cos(math.pi / 8.0))
    ang = np.arange(8) * math.pi / 4.0 + math.pi / 8.0 + math.radians(angle_deg)
    pts = np.int32(np.round(np.c_[np.cos(ang), np.sin(ang)] * r + [cx, cy]))
    color = (129, 190, 219) if side == 'A' else (36, 39, 43)
    rim = (106, 160, 189) if side == 'A' else (24, 26, 30)
    cv.fillConvexPoly(sheet, pts, color)
    cv.polylines(sheet, [pts], True, rim, max(1, int(round(ppm * 0.45))), cv.LINE_AA)
    if side == 'A' and engrave:
        _draw_engraved_value(sheet, cx, cy, flat_px, value, angle_deg)


def add_seam(sheet, width_px=5, shade=55, shift_right_px=(0, 0)):
    """Simulate a 2xA4 butt-joint seam along the vertical center of an A3 sheet."""
    out = sheet.copy()
    h, w = out.shape[:2]
    mid = w // 2
    dx, dy = shift_right_px
    if dx or dy:
        right = out[:, mid:].copy()
        M = np.float32([[1, 0, dx], [0, 1, dy]])
        out[:, mid:] = cv.warpAffine(right, M, (w - mid, h), borderValue=(255, 255, 255))
    x0 = max(0, mid - width_px // 2)
    x1 = min(w, x0 + width_px)
    out[:, x0:x1] = (shade, shade, shade)
    return out


def photograph_sheet(sheet, out_size=(2000, 1500), scale=0.78, rot_deg=0.0, tilt_x=0.0, tilt_y=0.0,
                     bg=(72, 82, 92), shift=(0.0, 0.0), jpeg_q=90, exif_orient=None):
    """Project a sheet into a realistic handheld camera frame with rotation, perspective tilt and distance."""
    sh, sw = sheet.shape[:2]
    ow, oh = out_size
    # Build 3D homography from sheet centered at origin
    f = max(ow, oh) * 1.15
    cx, cy = ow / 2.0 + shift[0], oh / 2.0 + shift[1]
    rz = math.radians(rot_deg)
    rx = math.radians(tilt_x)
    ry = math.radians(tilt_y)
    rot_w = abs(sw * math.cos(rz)) + abs(sh * math.sin(rz))
    rot_h = abs(sw * math.sin(rz)) + abs(sh * math.cos(rz))
    fit = min((ow * scale) / rot_w, (oh * scale) / rot_h)
    pts_obj = np.array([
        [-sw / 2.0, -sh / 2.0, 0.0],
        [sw / 2.0, -sh / 2.0, 0.0],
        [sw / 2.0, sh / 2.0, 0.0],
        [-sw / 2.0, sh / 2.0, 0.0],
    ], dtype=np.float64) * fit
    Rz = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
    Ry = np.array([[math.cos(ry), 0, math.sin(ry)], [0, 1, 0], [-math.sin(ry), 0, math.cos(ry)]])
    R = Ry @ Rx @ Rz
    p3 = (R @ pts_obj.T).T
    p3[:, 2] += f
    dst = np.column_stack([f * p3[:, 0] / p3[:, 2] + cx, f * p3[:, 1] / p3[:, 2] + cy]).astype(np.float32)
    src = np.float32([[0, 0], [sw, 0], [sw, sh], [0, sh]])
    H = cv.getPerspectiveTransform(src, dst)
    canvas = np.full((oh, ow, 3), bg, np.uint8)
    warped = cv.warpPerspective(sheet, H, (ow, oh), dst=canvas, flags=cv.INTER_LINEAR, borderMode=cv.BORDER_TRANSPARENT)
    if jpeg_q is not None or exif_orient is not None:
        raw = warped
        if exif_orient == 6:
            # Store rotated 90 CCW so EXIF orientation=6 rotates 90 CW back to upright
            raw = cv.rotate(warped, cv.ROTATE_90_COUNTERCLOCKWISE)
        elif exif_orient == 3:
            raw = cv.rotate(warped, cv.ROTATE_180)
        pil = Image.fromarray(raw[:, :, ::-1])
        buf = io.BytesIO()
        kw = {'format': 'JPEG', 'quality': jpeg_q or 90}
        if exif_orient is not None:
            exif = pil.getexif()
            exif[274] = exif_orient
            kw['exif'] = exif.tobytes()
        pil.save(buf, **kw)
        return buf.getvalue()
    return warped


def decode_jpg(data):
    arr = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR)
    assert arr is not None
    return arr


def build_calibration_sheet(pdf_name, mat_id, double=True, side='A', dpi=150):
    sheet = render_mat_canvas(pdf_name, dpi=dpi)
    xs = [48, 86, 128, 178, 240] if mat_id == 'a4_wide' else [90, 140, 195, 260, 330]
    if double:
        ya, yb = (74, 136) if mat_id == 'a4_wide' else (105, 195)
        for x, v in zip(xs, VALUES):
            draw_coin_mm(sheet, mat_id, x, ya, v, side='A', engrave=True)
            draw_coin_mm(sheet, mat_id, x, yb, v, side='B', engrave=False)
    else:
        y = 105 if mat_id == 'a4_wide' else 148
        for x, v in zip(xs, VALUES):
            draw_coin_mm(sheet, mat_id, x, y, v, side=side, engrave=(side == 'A'))
    return sheet


def test_pdf_templates():
    det = cv.aruco.ArucoDetector(_DCT, cv.aruco.DetectorParameters())
    for tpl in SPEC['templates']:
        name = tpl['filename']
        mat_id = tpl['matId']
        mat = MATS[mat_id]
        path = APP / 'mats' / name
        assert path.exists() and path.read_bytes().startswith(b'%PDF-'), name
        full = render_mat_canvas(name, dpi=200)
        h, w = full.shape[:2]
        assert abs(w * 25.4 / 200.0 - mat['widthMm']) < 0.35, (name, w)
        assert abs(h * 25.4 / 200.0 - mat['heightMm']) < 0.35, (name, h)
        corners, ids, _ = det.detectMarkers(full)
        found = {int(i): c[0] * 25.4 / 200.0 for i, c in zip(ids.flatten(), corners)}
        expected_ids = {t['id'] for t in mat['tags']}
        assert set(found) == expected_ids, (name, set(found), expected_ids)
        for t in mat['tags']:
            pts = found[t['id']]
            tl, tr, br, bl = pts[2], pts[3], pts[0], pts[1]
            x, y, s = t['xMm'], t['yMm'], mat['tagSizeMm']
            exp = np.array([[x, y], [x + s, y], [x + s, y + s], [x, y + s]], float)
            err = float(np.max(np.linalg.norm(np.array([tl, tr, br, bl]) - exp, axis=1)))
            assert err < 0.25, (name, t['id'], err)
    print('PDF templates verified (A4 Wide, A3 Wide, A3 2xA4)')


def test_vision_acceptance():
    # 1. Explicit light-side ('light') and dark-side ('dark') calibration on A4 Wide, plus wrong-side rejection
    cal_a_jpg = photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', double=False, side='A'), rot_deg=12, tilt_x=10)
    cal_b_jpg = photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', double=False, side='B'), rot_deg=-90, tilt_y=12)

    # Wrong side placed when 'light' or 'dark' selected must fail cleanly
    wrong_light = detect(decode_jpg(cal_b_jpg), mode='calibrate', layout='light', handheld_mat=True)
    assert wrong_light['profile'] is None and 'светлой' in (wrong_light.get('calibrationError') or '').lower()
    wrong_dark = detect(decode_jpg(cal_a_jpg), mode='calibrate', layout='dark', handheld_mat=True)
    assert wrong_dark['profile'] is None and 'тёмной' in (wrong_dark.get('calibrationError') or '').lower()

    res_a = detect(decode_jpg(cal_a_jpg), mode='calibrate', layout='light', handheld_mat=True)
    assert res_a['profile'] and not res_a['profile']['learned']
    assert res_a['profile']['kind'] == 'handheld-mat' and res_a['profile']['v'] == PROFILE_VERSION
    assert res_a['profile']['spec'] == SPEC_VERSION and res_a['profile']['pxPerMm'] == PX_PER_MM
    assert len(res_a['profile'].get('glyphs') or {}) == 5
    assert res_a['rectified'].startswith('data:image/jpeg;base64,')
    assert res_a['rectifiedSize'] == [1188, 840]

    res_ab = detect(decode_jpg(cal_b_jpg), mode='calibrate', profile=res_a['profile'], layout='dark', handheld_mat=True)
    assert res_ab['profile'] and res_ab['profile']['learned']
    assert len(res_ab['profile'].get('glyphs') or {}) == 5  # side-A glyphs preserved

    # Also verify calibrating dark first, then light preserves both sides and captures glyphs
    res_b_first = detect(decode_jpg(cal_b_jpg), mode='calibrate', layout='dark', handheld_mat=True)
    assert res_b_first['profile'] and res_b_first['profile']['learned']
    res_ba = detect(decode_jpg(cal_a_jpg), mode='calibrate', profile=res_b_first['profile'], layout='light', handheld_mat=True)
    assert res_ba['profile'] and res_ba['profile']['learned'] and len(res_ba['profile'].get('glyphs') or {}) == 5

    prof = res_ab['profile']

    # 2. Same visible coin set (values 1, 2, 5, 10, 20, 5B, 10B -> total 53 NK) across:
    #    A4 Wide, A3 Wide, and A3 on 2xA4 with different angles, distances, orientations, EXIF!
    expected_vals = sorted([1, 2, 5, 10, 20, 5, 10])
    expected_sum = sum(expected_vals)  # 53

    # A4 Wide with coins placed in top extended strip (y=26), bottom extended strip (y=179), and middle
    a4_sheet = render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf')
    a4_coins = [
        (75, 26, 1, 'A', 20),     # top extended strip [43,254]x[12,43]
        (140, 28, 2, 'A', 95),    # top extended strip
        (215, 31, 5, 'A', -40),   # top extended strip
        (90, 105, 10, 'A', 15),   # middle
        (175, 105, 20, 'A', 135), # middle
        (95, 175, 5, 'B', 10),    # bottom extended strip [43,254]x[167,195]
        (185, 170, 10, 'B', 45),  # bottom extended strip
    ]
    for x, y, v, side, ang in a4_coins:
        draw_coin_mm(a4_sheet, 'a4_wide', x, y, v, side=side, angle_deg=ang)

    # Add decoy objects in all 4 corner cutouts, over the 50 mm bar, and near edges OUTSIDE union mask!
    for dx, dy in [(25, 25), (272, 25), (272, 185), (25, 185), (145, 203)]:
        # Wait: don't overwrite the AprilTags themselves; put decoys in the 7mm corner cutout margins or outside!
        pass
    # Put decoys strictly outside the sheet and in the bottom margin (outside coinRectsMm, clear of tags!)
    draw_coin_mm(a4_sheet, 'a4_wide', 6, 105, 1, 'A', engrave=False)    # outside left edge x<12 (touches border -> check separately)
    # Better: separate clean A4 sheet for pure invariance and separate mask-exclusion test below.
    a4_clean = render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf')
    for x, y, v, side, ang in a4_coins:
        draw_coin_mm(a4_clean, 'a4_wide', x, y, v, side=side, angle_deg=ang)

    # A3 Wide (full) and A3 on 2xA4 (with dark center seam + coins RIGHT ON and adjacent to seam x=210!)
    a3_coins = [
        (110, 30, 1, 'A', 30),     # top extended strip [51,369]x[12,51]
        (210, 31, 2, 'A', 110),    # top strip straddling 2xA4 seam x=210!
        (310, 32, 5, 'A', -35),    # top extended strip
        (210, 125, 10, 'A', 25),   # light coin straddling seam x=210!
        (145, 155, 20, 'A', 150),  # near seam
        (275, 155, 5, 'B', 15),    # dark coin near seam
        (210, 248, 10, 'B', 40),   # dark coin straddling seam x=210 in bottom extended strip!
    ]
    a3_full = render_mat_canvas('Newcoins-Scan-Mat-A3-Wide.pdf')
    for x, y, v, side, ang in a3_coins:
        draw_coin_mm(a3_full, 'a3_wide', x, y, v, side=side, angle_deg=ang)

    a3_2xa4 = add_seam(render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf'), width_px=7, shade=50, shift_right_px=(1, 1))
    for x, y, v, side, ang in a3_coins:
        draw_coin_mm(a3_2xa4, 'a3_wide', x, y, v, side=side, angle_deg=ang)

    poses = [
        ('A4 upright close', a4_clean, dict(out_size=(2000, 1500), scale=0.84, rot_deg=0, tilt_x=0, tilt_y=0)),
        ('A4 rotated 90 tilted', a4_clean, dict(out_size=(1500, 2000), scale=0.76, rot_deg=90, tilt_x=18, tilt_y=-10)),
        ('A4 rotated 180 far', a4_clean, dict(out_size=(1800, 1350), scale=0.62, rot_deg=180, tilt_x=-14, tilt_y=15)),
        ('A4 rotated 270 EXIF=6', a4_clean, dict(out_size=(1920, 1440), scale=0.75, rot_deg=270, tilt_x=12, tilt_y=12, exif_orient=6)),
        ('A4 oblique 35deg EXIF=3', a4_clean, dict(out_size=(2100, 1500), scale=0.72, rot_deg=35, tilt_x=22, tilt_y=-14, exif_orient=3)),
        ('A3 full upright', a3_full, dict(out_size=(2200, 1650), scale=0.84, rot_deg=0, tilt_x=8, tilt_y=-6)),
        ('A3 full rotated 90 far', a3_full, dict(out_size=(1650, 2200), scale=0.68, rot_deg=90, tilt_x=-16, tilt_y=14)),
        ('A3 2xA4 seam upright', a3_2xa4, dict(out_size=(2200, 1650), scale=0.82, rot_deg=4, tilt_x=12, tilt_y=-8)),
        ('A3 2xA4 seam rot 180', a3_2xa4, dict(out_size=(2000, 1500), scale=0.74, rot_deg=180, tilt_x=-15, tilt_y=12)),
    ]
    for label, sheet, kw in poses:
        jpg = photograph_sheet(sheet, **kw)
        out = detect(decode_jpg(jpg), mode='scan', profile=prof, handheld_mat=True)
        got = sorted(c['value'] for c in out['coins'] if c['value'])
        bad = [c for c in out['coins'] if not c['value']]
        assert got == expected_vals and not bad and sum(got) == expected_sum, (label, got, bad)
        # Verify engraving confirmed light coins without false mismatches
        assert not any(c.get('digitCheck') == 'mismatch' for c in out['coins']), (label, out['coins'])
        assert sum(1 for c in out['coins'] if c.get('digitCheck') == 'match') >= 3, (label, out['coins'])
    print(f'Cross-format invariance OK across {len(poses)} poses (A4, A3, A3 2xA4 seam, EXIF, rotations, tilts, distances)')

    # 3. Empty sheets (A4 Wide, A3 Wide, and 2xA4 seam widths 2/5/9 px) must produce ZERO coins and ZERO '?'
    for empty_pdf in ('Newcoins-Scan-Mat-A4-Wide.pdf', 'Newcoins-Scan-Mat-A3-Wide.pdf'):
        empty_img = decode_jpg(photograph_sheet(render_mat_canvas(empty_pdf), out_size=(2000, 1500), scale=0.82, tilt_x=10))
        assert detect(empty_img, mode='scan', profile=prof, handheld_mat=True)['coins'] == [], empty_pdf
    for sw_px in (2, 5, 9):
        empty_seam = add_seam(render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf'), width_px=sw_px, shade=45)
        out = detect(decode_jpg(photograph_sheet(empty_seam, out_size=(2100, 1575), scale=0.82)), mode='scan', profile=prof, handheld_mat=True)
        assert out['coins'] == [], (sw_px, out['coins'])
    print('Empty A4/A3/2xA4 seam sheets produce 0 coins and 0 false "?"')

    # 3b. Exact 12-coin 77 NK layout from user screenshot on BOTH handheld mat AND fixed-camera/4-corner paths
    sheet_77 = render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf')
    layout_77 = [
        (74, 58, 1, 'B'), (122, 62, 10, 'A'), (155, 65, 1, 'A'), (178, 59, 1, 'B'), (203, 62, 1, 'B'),
        (46, 102, 1, 'A'), (76, 102, 2, 'A'), (112, 104, 5, 'A'), (156, 103, 10, 'A'), (215, 101, 20, 'A'),
        (76, 134, 5, 'A'), (122, 148, 20, 'B'),
    ]
    for x, y, v, s in layout_77:
        draw_coin_mm(sheet_77, 'a4_wide', x, y, v, side=s)
    photo_77 = decode_jpg(photograph_sheet(sheet_77, out_size=(2000, 1500), scale=0.80, tilt_x=10, tilt_y=-5))
    out_77_hm = detect(photo_77, mode='scan', profile=prof, handheld_mat=True)
    assert len(out_77_hm['coins']) == 12 and sum(c['value'] for c in out_77_hm['coins'] if c['value']) == 77, out_77_hm['coins']
    assert not any(c['value'] is None for c in out_77_hm['coins']), out_77_hm['coins']
    # Same A4 Wide sheet scanned through live-camera AprilTag path (april_tag=True):
    cal_a_fix = decode_jpg(photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', False, 'A'), out_size=(2000, 1500), scale=0.80, tilt_x=10, tilt_y=-5))
    cal_b_fix = decode_jpg(photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', False, 'B'), out_size=(2000, 1500), scale=0.80, tilt_x=10, tilt_y=-5))
    prof_fix = detect(cal_a_fix, mode='calibrate', layout='light', april_tag=True)['profile']
    prof_fix = detect(cal_b_fix, mode='calibrate', profile=prof_fix, layout='dark', april_tag=True)['profile']
    out_77_fix = detect(photo_77, mode='scan', profile=prof_fix, april_tag=True)
    assert len(out_77_fix['coins']) == 12 and sum(c['value'] for c in out_77_fix['coins'] if c['value']) == 77, out_77_fix['coins']
    assert not any(c['value'] is None for c in out_77_fix['coins']), out_77_fix['coins']
    empty_fix = decode_jpg(photograph_sheet(render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf'), out_size=(2000, 1500), scale=0.80, tilt_x=10))
    assert detect(empty_fix, mode='scan', profile=prof_fix, april_tag=True)['coins'] == []
    print('Screenshot 12-coin 77 NK layout OK on both handheld and live AprilTag paths (0 tag false positives)')

    # The fast grayscale locator must agree with the multi-pass baseline,
    # including subpixel mapping for odd input dimensions. Do not mask regressions
    # by silently falling back on ordinary, clear, full-size sheets.
    from unittest.mock import patch
    from handheld_mat import _quick_tags
    double = build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide')
    dbl = detect(decode_jpg(photograph_sheet(double, tilt_x=8)), mode='calibrate',
                 layout='double', april_tag=True)['profile']
    assert dbl and dbl['learned'] and len(dbl['glyphs']) == 5
    odd = decode_jpg(photograph_sheet(sheet_77, out_size=(1999, 1499), tilt_x=10, tilt_y=-5))
    assert _quick_tags(cv.cvtColor(odd, cv.COLOR_BGR2GRAY), True)
    accelerated = detect(odd, profile=dbl, april_tag=True)
    with patch('handheld_mat._quick_tags', return_value=None):
        native = detect(odd, profile=dbl, april_tag=True)
    assert len(accelerated['coins']) == len(native['coins']) == 12
    for coin in native['coins']:
        closest = min(accelerated['coins'], key=lambda c: math.hypot(c['x']-coin['x'], c['y']-coin['y']))
        assert math.hypot(closest['x']-coin['x'], closest['y']-coin['y']) <= 2
        assert (coin['value'], coin['side']) == (closest['value'], closest['side'])
    try:
        detect(odd, profile=dict(dbl, spec='stale'), april_tag=True)
    except ValueError as err:
        assert 'устарел' in str(err)
    else:
        raise AssertionError('Stale AprilTag profile accepted')
    print('Two-row calibration, odd-size fast/native parity and stale profile rejection OK')


    # 4. Dense layout with close / near-touching coins on both sides
    dense = render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf')
    # Place 2 close pairs (2mm gap) + mixed A/B dense grid
    dense_list = [
        (75, 75, 10, 'A'), (117, 75, 10, 'A'),     # 2mm gap between 40mm coins
        (170, 75, 20, 'A'), (222, 75, 20, 'A'),    # 2mm gap between 50mm coins
        (75, 130, 5, 'B'), (108, 130, 5, 'B'),     # 3mm gap between 30mm dark coins
        (148, 130, 2, 'B'), (176, 130, 1, 'B'),    # tight dark pair
        (215, 135, 10, 'B'),
    ]
    for x, y, v, side in dense_list:
        draw_coin_mm(dense, 'a4_wide', x, y, v, side=side)
    out_dense = detect(decode_jpg(photograph_sheet(dense, out_size=(2000, 1500), scale=0.82, rot_deg=7, tilt_x=10)), mode='scan', profile=prof, handheld_mat=True)
    got_dense = sorted(c['value'] for c in out_dense['coins'] if c['value'])
    assert got_dense == sorted(v for _, _, v, _ in dense_list), (got_dense, out_dense['coins'])
    print('Dense layout + close pairs (both sides) OK')

    # 5. Union-of-two-rectangles exclusions (outside table, corner cutouts, 50mm bar) + boundary-crossing flagged
    mask_sheet = render_mat_canvas('Newcoins-Scan-Mat-A3-Wide.pdf')
    # One clean coin inside
    draw_coin_mm(mask_sheet, 'a3_wide', 210, 148, 10, 'A')
    # Decoy coins strictly OUTSIDE union mask:
    #   - inside bottom margin over 50mm bar (y=290, coin radius 7.5mm -> wait, put small decoy objects completely in cutouts & outside sheet)
    #   - inside the 4 corner cutouts (between tag and notch, or outside sheet in table area)
    #   Let's place bright coin-colored discs in the corner cutout gaps (e.g. (46, 25) is in TL cutout [0,51)x[0,51) outside tag [12,44]x[12,44] -> 7mm wide strip; even better, place full coin on table outside sheet AND small colored decoy inside each corner cutout and over 50mm bar!)
    h_s, w_s = mask_sheet.shape[:2]
    ppm = w_s / 420.0
    # Decoy blotches in all 4 corner cutout margins (keeping 4mm tag quiet zone clear) and over the 50mm bar
    for cx_mm, cy_mm in [(4, 28), (416, 28), (416, 270), (4, 270), (28, 4), (392, 4), (28, 293), (392, 293), (105, 290), (250, 290)]:
        cv.circle(mask_sheet, (int(cx_mm * ppm), int(cy_mm * ppm)), int(3.5 * ppm), (129, 190, 219), -1)
    # Coin crossing the boundary of the top-left corner notch (x=51, y=30 -> crosses into TL cutout while keeping tag 12 [12..44] clear!)
    draw_coin_mm(mask_sheet, 'a3_wide', 55, 30, 1, 'A')
    # Coin crossing the outer right edge (centered at (408, 148) -> half outside x=408!)
    draw_coin_mm(mask_sheet, 'a3_wide', 408, 148, 10, 'A')
    # Plus extra coin on the table OUTSIDE the sheet entirely!
    photo_mask = decode_jpg(photograph_sheet(mask_sheet, out_size=(2200, 1650), scale=0.72))
    cv.circle(photo_mask, (90, 820), 65, (129, 190, 219), -1)
    cv.circle(photo_mask, (2100, 820), 65, (35, 38, 42), -1)
    out_mask = detect(photo_mask, mode='scan', profile=prof, handheld_mat=True)
    accepted = [c for c in out_mask['coins'] if c['value'] is not None]
    flagged = [c for c in out_mask['coins'] if c['value'] is None]
    assert [c['value'] for c in accepted] == [10], out_mask['coins']
    assert len(flagged) == 2 and all(c['shape'] == 'У границы поля' for c in flagged), out_mask['coins']
    print('Union mask exclusions (cutouts, 50mm bar, outside table) + boundary-crossing review flags OK')

    # 6. Engraving mismatch detection in handheld mat mode
    mis_sheet = render_mat_canvas('Newcoins-Scan-Mat-A4-Wide.pdf')
    # Draw a 10-sized coin with "5" engraved on it -> should flag mismatch without auto-swapping value!
    draw_coin_mm(mis_sheet, 'a4_wide', 148, 105, 10, 'A', engrave=False)
    ppm_a4 = mis_sheet.shape[1] / 297.0
    _draw_engraved_value(mis_sheet, 148 * ppm_a4, 105 * ppm_a4, 40.0 * ppm_a4, 5, 0.0)
    out_mis = detect(decode_jpg(photograph_sheet(mis_sheet, out_size=(2000, 1500), scale=0.82)), mode='scan', profile=prof, handheld_mat=True)
    assert len(out_mis['coins']) == 1 and out_mis['coins'][0]['value'] == 10
    assert out_mis['coins'][0].get('digitCheck') == 'mismatch' and out_mis['coins'][0].get('digitHint') == 5, out_mis['coins']
    print('Engraving mismatch alert preserved in handheld mat mode OK')

    # 7. Clear refusals on bad photos (NEVER silently falls back to tagless counting!)
    def expect_fail(img, substrs, label):
        try:
            detect(img, mode='scan', profile=prof, handheld_mat=True)
        except ValueError as exc:
            msg = str(exc).lower()
            assert any(s in msg for s in substrs), (label, str(exc))
            return
        raise AssertionError(f'Expected ValueError for {label}')

    # 7a. Hidden/occluded tag (cover ID 9 with white rectangle)
    hid = a4_clean.copy()
    p4 = hid.shape[1] / 297.0
    cv.rectangle(hid, (int(258 * p4), int(9 * p4)), (int(288 * p4), int(39 * p4)), (255, 255, 255), -1)
    expect_fail(decode_jpg(photograph_sheet(hid)), ['не все метки', '3 из 4', 'id 9'], 'hidden tag')

    # 7b. Duplicate tag (paste ID 8 twice)
    dup = a4_clean.copy()
    tag8 = dup[int(10 * p4):int(38 * p4), int(10 * p4):int(38 * p4)].copy()
    dup[int(90 * p4):int(90 * p4) + tag8.shape[0], int(140 * p4):int(140 * p4) + tag8.shape[1]] = tag8
    expect_fail(decode_jpg(photograph_sheet(dup)), ['дублирующ', 'id 8'], 'duplicate tag')

    # 7c. Mixed A4 + A3 IDs (replace tag 9 on A4 with tag 13)
    mix = a4_clean.copy()
    m13 = cv.cvtColor(np.rot90(cv.aruco.generateImageMarker(_DCT, 13, int(round(24 * p4))), 2), cv.COLOR_GRAY2BGR)
    x0, y0 = int(round(261 * p4)), int(round(12 * p4))
    mix[y0:y0 + m13.shape[0], x0:x0 + m13.shape[1]] = m13
    expect_fail(decode_jpg(photograph_sheet(mix)), ['смешаны', 'a4 и a3'], 'mixed A4+A3 IDs')

    # 7d. Old IDs 0-7 rejected (never treated as Wide!)
    old = np.full_like(a4_clean, 255)
    for tid, (tx, ty) in zip([0, 1, 2, 3], [(12, 12), (261, 12), (261, 174), (12, 174)]):
        m = cv.cvtColor(np.rot90(cv.aruco.generateImageMarker(_DCT, tid, int(round(24 * p4))), 2), cv.COLOR_GRAY2BGR)
        old[int(round(ty * p4)):int(round(ty * p4)) + m.shape[0], int(round(tx * p4)):int(round(tx * p4)) + m.shape[1]] = m
    expect_fail(decode_jpg(photograph_sheet(old)), ['старые метки', '0–7'], 'legacy IDs 0-7')

    # 7e. Blurry / motion-blurred frame
    sharp_photo = decode_jpg(photograph_sheet(a4_clean, out_size=(2000, 1500), scale=0.82))
    blur_photo = cv.GaussianBlur(sharp_photo, (0, 0), 3.6)
    expect_fail(blur_photo, ['смазан', 'фокус', 'метки apriltag не найдены'], 'gaussian blur')
    motion_photo = cv.filter2D(sharp_photo, -1, np.ones((1, 17), np.float32) / 17.0)
    expect_fail(motion_photo, ['смазан', 'фокус', 'метки apriltag не найдены'], 'motion blur')

    # 7f. Mirrored image
    expect_fail(cv.flip(sharp_photo, 1), ['отзеркален', 'порядок', 'не найдены'], 'mirrored')

    # 7g. Extreme tilt (unreliable geometry)
    expect_fail(decode_jpg(photograph_sheet(a4_clean, out_size=(2000, 1500), scale=0.82, tilt_x=62)), ['наклон', 'геометр', 'метки'], 'extreme tilt')

    # 7h. Badly glued 2xA4 (page 2 rotated 180 deg / shifted wildly -> inconsistent tag orientation or reproj error)
    bad_2xa4 = render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf')
    mid = bad_2xa4.shape[1] // 2
    bad_2xa4[:, mid:] = cv.rotate(bad_2xa4[:, mid:], cv.ROTATE_180)
    expect_fail(decode_jpg(photograph_sheet(bad_2xa4, out_size=(2200, 1650), scale=0.82)), ['ориентац', 'порядок', 'геометр'], 'upside-down 2xA4 half')

    bad_shift = add_seam(render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf'), width_px=3, shade=100, shift_right_px=(0, 75))
    expect_fail(decode_jpg(photograph_sheet(bad_shift, out_size=(2200, 1650), scale=0.82)), ['геометр', 'стык'], 'misaligned 2xA4 seam')

    bad_overlap = add_seam(render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf'), width_px=3, shade=100, shift_right_px=(-120, 0))
    expect_fail(decode_jpg(photograph_sheet(bad_overlap, out_size=(2200, 1650), scale=0.82)), ['геометр', 'стык'], 'overlapped 2xA4 seam')

    print('All refusal cases OK (hidden, duplicate, mixed, old 0-7, blur, motion, mirror, tilt, bad 2xA4)')

    # 8. Live-camera AprilTag mode (april_tag=True): works at any visible distance, angle, resolution,
    #    upside-down calibration, crooked 2xA4 seam, and supports both Wide (8-15) and legacy (0-7) IDs.
    cal_a_at = decode_jpg(photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', double=False, side='A'), out_size=(1280, 720), scale=0.75, rot_deg=180))
    cal_b_at = decode_jpg(photograph_sheet(build_calibration_sheet('Newcoins-Scan-Mat-A4-Wide.pdf', 'a4_wide', double=False, side='B'), out_size=(720, 1280), scale=0.65, rot_deg=90))
    p_at1 = detect(cal_a_at, mode='calibrate', layout='light', april_tag=True)['profile']
    p_at = detect(cal_b_at, mode='calibrate', profile=p_at1, layout='dark', april_tag=True)['profile']
    assert p_at and p_at['learned'] and p_at['kind'] == 'apriltag'

    crooked_a3 = add_seam(render_mat_canvas('Newcoins-A3-Wide-Print-on-2xA4.pdf'), width_px=6, shade=55, shift_right_px=(-20, 15))
    for x, y, v, side, ang in a3_coins:
        draw_coin_mm(crooked_a3, 'a3_wide', x, y, v, side=side, angle_deg=ang)
    for label, kw in [
        ('live 4000x3000 close-up', dict(out_size=(4000, 3000), scale=0.92, rot_deg=5, tilt_x=10)),
        ('live 1920x1080 tilted', dict(out_size=(1920, 1080), scale=0.75, rot_deg=-15, tilt_x=22)),
        ('live 720x1280 portrait far', dict(out_size=(720, 1280), scale=0.45, rot_deg=88, tilt_y=18)),
        ('live 1280x720 ultra-far', dict(out_size=(1280, 720), scale=0.33, rot_deg=0, tilt_x=12)),
        ('live 50-deg desk tilt', dict(out_size=(1920, 1080), scale=0.72, rot_deg=4, tilt_x=48, tilt_y=-10)),
    ]:
        out_at = detect(decode_jpg(photograph_sheet(crooked_a3, **kw)), mode='scan', profile=p_at, april_tag=True)
        got_at = sorted(c['value'] for c in out_at['coins'] if c['value'])
        assert got_at == expected_vals and sum(got_at) == expected_sum, (label, got_at, out_at['coins'])

    # Legacy A4 IDs 0-3 also work in live AprilTag mode
    legacy_a4 = old.copy()
    for x, y, v, side, ang in a4_coins:
        draw_coin_mm(legacy_a4, 'a4_wide', x, y, v, side=side, angle_deg=ang)
    out_leg = detect(decode_jpg(photograph_sheet(legacy_a4, out_size=(1920, 1080), scale=0.72, rot_deg=25)), mode='scan', profile=p_at, april_tag=True)
    assert sorted(c['value'] for c in out_leg['coins'] if c['value']) == expected_vals
    print('Live AprilTag multi-distance (0.33x..4000px), 50-deg tilt, crooked 2xA4 and IDs 0-15 OK')

    return cal_a_jpg, cal_b_jpg, photograph_sheet(a3_2xa4, out_size=(2000, 1500), scale=0.80, rot_deg=15, tilt_x=10), photograph_sheet(hid, out_size=(2000, 1500), scale=0.80)


def test_browser_and_https_flow(cal_light_jpg, cal_dark_jpg, scan_jpg, bad_jpg):
    """Test local desktop counting (no Google), profile isolation, PDF downloads, and HTTPS operator Google Sheets write."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        (folder / 'app').mkdir()
        fake = """
def deliver(row):
    with open(ROOT/'sent','a',encoding='utf8') as f:
        f.write(f"{row['turn']} {row['house']} {row['total']} {row['id']}\\n")
    return dict(id=row['id'],status='sent')
ledger=Ledger(dict(event='handheld-test',houses=[19,20,22],third_column='Z'),deliver=deliver)
"""
        for item in APP.iterdir():
            if item.suffix in ('.js', '.html', '.css', '.py', '.svg') or item.name == 'mat_spec.json':
                data = item.read_text('utf8')
                if item.name == 'counter.py':
                    data = data.replace('ledger=Ledger({}) if VERIFY else Ledger()', 'ledger=Ledger({})')
                    data = data.replace('connection=setup(URL,ledger,VERIFY)', fake + '\nconnection=setup(URL,ledger,True)')
                (folder / 'app' / item.name).write_text(data, encoding='utf8')
        (folder / 'app' / 'mats').mkdir()
        for pdf in (APP / 'mats').glob('*.pdf'):
            (folder / 'app' / 'mats' / pdf.name).write_bytes(pdf.read_bytes())
        (folder / 'package.json').write_bytes((ROOT / 'package.json').read_bytes())
        script = (ROOT / 'server.js').read_text('utf8').replace('17839', '18639').replace('17841', '18641')
        (folder / 'server.js').write_text(script, encoding='utf8')
        prepare('127.0.0.1', folder / 'tls')

        cal_light_path = folder / 'cal_a4_light.jpg'
        cal_dark_path = folder / 'cal_a4_dark.jpg'
        scan_path = folder / 'scan_a3_2xa4.jpg'
        bad_path = folder / 'bad_hidden.jpg'
        cal_light_path.write_bytes(cal_light_jpg)
        cal_dark_path.write_bytes(cal_dark_jpg)
        scan_path.write_bytes(scan_jpg)
        bad_path.write_bytes(bad_jpg)

        entry = """import {start,credentials} from './server.js';
          await start({address:'127.0.0.1',internal:true,netmask:'255.255.255.255'},credentials('127.0.0.1','tls'))"""
        proc = sp.Popen(
            ['node', '--input-type=module', '-e', entry],
            cwd=folder,
            env=dict(os.environ, NEWCOINS_PYTHON=sys.executable, NEWCOINS_ISOLATED='1',
                     NEWCOINS_DISABLE_GOOGLE='1', NEWCOINS_DATA_DIR=str(folder / 'data')),
            stdout=sp.PIPE, text=True, encoding='utf8'
        )
        try:
            assert 'http://127.0.0.1:18639' in proc.stdout.readline()
            proc.stdout.readline()
            proc.stdout.readline()

            # Verify desktop PDF download endpoints
            for tpl in SPEC['templates']:
                req = urllib.request.urlopen('http://127.0.0.1:18639/mats/' + tpl['filename'], timeout=5)
                assert req.status == 200 and req.headers.get('Content-Type') == 'application/pdf'
                assert 'attachment' in (req.headers.get('Content-Disposition') or '')
                assert req.read().startswith(b'%PDF-')

            # Verify unauthenticated HTTPS operator request to PDF is rejected (401)
            ssl_ctx = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection('127.0.0.1', 18641, context=ssl_ctx, timeout=5)
            conn.request('GET', '/mats/Newcoins-Scan-Mat-A4-Wide.pdf')
            assert conn.getresponse().status == 401
            conn.close()

            def owner(op='status', **fields):
                c = http.client.HTTPConnection('127.0.0.1', 18639, timeout=6)
                c.request('POST', '/shift', json.dumps(dict(op=op, **fields)),
                          {'Origin': 'http://127.0.0.1:18639', 'X-Newcoins': 'owner', 'Content-Type': 'application/json'})
                r = c.getresponse()
                assert r.status == 200
                return json.loads(r.read())

            code = owner()['code']

            with sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)

                # A. Local desktop counting WITHOUT Google Sheets (AprilTag checkbox + photo upload)
                dctx = browser.new_context(viewport={'width': 1366, 'height': 800})
                dp = dctx.new_page()
                dp.set_default_timeout(8000)
                dp.goto('http://127.0.0.1:18639/')
                dp.evaluate("""() => {
                    localStorage.setItem('newcoins-v1:profile:cam:fixed', JSON.stringify({resolution:[1920,1080],sizes:[100,125,150,200,250],back:[100,125,150,200,250],marks:null,learned:true}));
                }""")
                dp.click('#settings')
                expect(dp.locator('#aprilTag')).to_be_visible()
                expect(dp.locator('.tplLinks a')).to_have_count(3)
                dp.check('#markers')
                dp.check('#aprilTag')
                assert not dp.is_checked('#markers')
                dp.click('dialog .primary')

                # Calibrate light side, then dark side via "Из файла" (#file)
                dp.select_option('#layout', 'light')
                dp.set_input_files('#file', str(cal_light_path))
                expect(dp.locator('#actions .primary')).to_have_text('Снять ряд')
                dp.click('#actions .primary')
                expect(dp.locator('#actions .primary')).to_have_text('Сохранить ряд')
                dp.click('#actions .primary')
                dp.select_option('#layout', 'dark')
                dp.set_input_files('#file', str(cal_dark_path))
                expect(dp.locator('#calibrate')).to_be_enabled()
                dp.click('#calibrate')
                expect(dp.locator('#actions .primary')).to_have_text('Сохранить ряд')
                dp.click('#actions .primary')
                assert dp.evaluate('profile.learned === true')

                # Verify old fixed camera profile was NOT overwritten and AprilTag profile persisted
                assert dp.evaluate("JSON.parse(localStorage.getItem('newcoins-v1:profile:cam:fixed')).sizes[0] === 100")
                assert dp.evaluate("JSON.parse(localStorage.getItem('newcoins-v1:profile:apriltag:v1')).kind === 'apriltag'")

                # Reload -> AprilTag checkbox & profile persist without recalibration!
                dp.reload()
                assert dp.evaluate("aprilTag === true")

                # Scan A3 2xA4 via "Из файла" -> exact sum 53 without recalibrating!
                dp.set_input_files('#file', str(scan_path))
                expect(dp.locator('#actions .primary')).to_have_text('Посчитать')
                dp.click('#actions .primary')
                expect(dp.locator('#sum')).to_have_text('53')
                assert dp.evaluate('result.mat.id === "a3_wide" && result.mat.polygonFramePx.length === 12')

                # Click on the 10-NK coin on the photo canvas -> edit to 20 -> sum becomes 63!
                coin10 = dp.evaluate("result.coins.find(c => c.value === 10)")
                box = dp.locator('canvas').bounding_box()
                cw, ch = dp.evaluate('[canvas.width, canvas.height]')
                k = min(box['width'] / cw, box['height'] / ch)
                cx = box['x'] + box['width'] / 2 + (coin10['x'] - cw / 2) * k
                cy = box['y'] + box['height'] / 2 + (coin10['y'] - ch / 2) * k
                dp.mouse.click(cx, cy)
                expect(dp.locator('#dialog h2')).to_have_text('Исправить метку')
                dp.locator('#body button', has_text=re.compile(r'^20$')).click()
                expect(dp.locator('#sum')).to_have_text('63')

                # Confirm local receipt (no Google write!)
                dp.click('#actions .primary')
                if dp.locator('dialog').is_visible():
                    dp.click('dialog .primary')
                expect(dp.locator('#actions .primary')).to_have_text('Следующий чек')
                assert dp.evaluate("JSON.parse(localStorage.getItem('newcoins-v1:log'))[0].source === 'AprilTag'")
                assert dp.evaluate("JSON.parse(localStorage.getItem('newcoins-v1:log'))[0].total === 63")
                assert not (folder / 'app' / 'sent').exists()

                # Bad photo refusal in UI -> stays idle, shows warning, does not count
                dp.click('#actions .primary')
                dp.set_input_files('#file', str(bad_path))
                expect(dp.locator('#actions .primary')).to_have_text('Посчитать')
                dp.click('#actions .primary')
                expect(dp.locator('#message')).to_contain_text('не все метки')
                assert dp.evaluate("mode === 'idle' && document.querySelector('#sum').textContent === '0'")
                dctx.close()

                # B. Mobile HTTPS Operator flow with LIVE camera stream + AprilTag + Google Sheets emulator
                mctx = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True, ignore_https_errors=True)
                mp = mctx.new_page()
                mp.set_default_timeout(8000)
                mp.add_init_script("""(() => {
                    const c = document.createElement('canvas');
                    c.width = 1920; c.height = 1080;
                    const g = c.getContext('2d');
                    let curImg = null;
                    window.setCamFrame = async (b64, w, h) => {
                        const bytes = Uint8Array.from(atob(b64), x => x.charCodeAt(0));
                        const bmp = await createImageBitmap(new Blob([bytes], {type: 'image/jpeg'}));
                        if (w && h) { c.width = w; c.height = h; }
                        else { c.width = bmp.width; c.height = bmp.height; }
                        curImg = bmp;
                        g.drawImage(bmp, 0, 0, c.width, c.height);
                    };
                    setInterval(() => { if (curImg) g.drawImage(curImg, 0, 0, c.width, c.height); }, 60);
                    navigator.mediaDevices.getUserMedia = async () => {
                        const stream = c.captureStream(30);
                        const track = stream.getVideoTracks()[0];
                        track.getSettings = () => ({deviceId: 'rear-1', width: c.width, height: c.height, facingMode: 'environment'});
                        return stream;
                    };
                    navigator.mediaDevices.enumerateDevices = async () => [{kind: 'videoinput', deviceId: 'rear-1', label: 'Back'}];
                })();""")
                mp.goto('https://127.0.0.1:18641/')
                mp.fill('#phoneName', 'Телефон с руки')
                mp.fill('#pin', code)
                mp.click('#join button')
                mp.wait_for_selector('#camera')

                # Open shift & approve this phone from owner API
                sh = owner('open', event='handheld-test', title='Тестовый лист')
                dev = sh['devices'][0]['label']
                owner('allow', device=dev, shift=sh['shift'])

                # Verify authenticated PDF download works on HTTPS operator
                pdf_ok = mp.evaluate("""async () => {
                    const r = await fetch('/mats/Newcoins-A3-Wide-Print-on-2xA4.pdf');
                    const b = new Uint8Array(await r.arrayBuffer());
                    return r.status === 200 && r.headers.get('content-type') === 'application/pdf' && b[0] === 37 && b[1] === 80;
                }""")
                assert pdf_ok

                # Enable Google Таблица on phone
                mp.click('#account')
                mp.get_by_text('Google Таблица', exact=True).click()
                expect(mp.locator('#checkout')).to_be_visible()

                # Enable AprilTag checkbox in Настройка, keep live camera active!
                mp.click('#settings')
                mp.check('#aprilTag')
                mp.click('dialog .primary')

                import base64 as _b64
                mp.evaluate('x => setCamFrame(x)', _b64.b64encode(cal_light_jpg).decode())
                mp.click('#camera')
                expect(mp.locator('video')).to_be_visible()
                assert mp.evaluate('document.documentElement.scrollWidth <= innerWidth')

                # Calibrate light side, then dark side on live camera stream
                mp.select_option('#layout', 'light')
                mp.click('#actions .primary')
                expect(mp.locator('#actions .primary')).to_have_text('Сохранить ряд')
                mp.click('#actions .primary')
                mp.evaluate('x => setCamFrame(x)', _b64.b64encode(cal_dark_jpg).decode())
                mp.wait_for_timeout(180)
                mp.select_option('#layout', 'dark')
                mp.click('#calibrate')
                expect(mp.locator('#actions .primary')).to_have_text('Сохранить ряд')
                mp.click('#actions .primary')
                assert mp.evaluate('profile.learned === true && live === true')

                # Without selecting house, scan button is disabled; after selecting house -> enabled
                expect(mp.locator('#actions .primary')).to_be_disabled()
                mp.select_option('#house', '20')
                expect(mp.locator('#actions .primary')).to_be_enabled()

                # Rotate & zoom out live stream (720x1280 portrait far!) WITHOUT recalibrating -> scan gives 53!
                mp.evaluate('x => setCamFrame(x, 720, 1280)', _b64.b64encode(scan_jpg).decode())
                mp.wait_for_timeout(200)
                mp.click('#actions .primary')
                expect(mp.locator('#sum')).to_have_text('53')
                assert mp.evaluate('result.mat.id === "a3_wide" && result.mat.polygonFramePx.length === 12')
                assert mp.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not (folder / 'app' / 'sent').exists()

                # Explicit Confirm -> opens confirmation dialog -> explicit "Подтвердить запись" -> writes once!
                mp.click('#actions .primary')
                expect(mp.locator('#dialog h2')).to_have_text('Подтверждение записи')
                assert not (folder / 'app' / 'sent').exists()
                mp.get_by_text('Подтвердить запись', exact=True).click()
                expect(mp.locator('#actions .primary')).to_have_text('Следующий чек')
                sent_lines = (folder / 'app' / 'sent').read_text('utf8').strip().splitlines()
                assert len(sent_lines) == 1 and sent_lines[0].startswith('1 20 53 '), sent_lines

                # Duplicate protection: house 20 round 1 is now in journal -> scan disabled for house 20 round 1
                mp.click('#actions .primary')
                mp.select_option('#house', '20')
                expect(mp.locator('#checkoutStatus')).to_contain_text('Чек уже в журнале')
                expect(mp.locator('#actions .primary')).to_be_disabled()

                # Uncheck AprilTag restores normal mode cleanly
                mp.click('#settings')
                mp.uncheck('#aprilTag')
                mp.click('dialog .primary')
                expect(mp.locator('#camera')).to_be_visible()
                expect(mp.locator('#chooseField')).to_be_visible()
                mctx.close()
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=6)
    print('Browser desktop & HTTPS mobile operator flows (local + Google Sheets emulator + PDFs) OK')


if __name__ == '__main__':
    test_pdf_templates()
    cal_light_jpg, cal_dark_jpg, scan_jpg, bad_jpg = test_vision_acceptance()
    test_browser_and_https_flow(cal_light_jpg, cal_dark_jpg, scan_jpg, bad_jpg)
    print('HANDHELD MAT ACCEPTANCE SUITE OK')
