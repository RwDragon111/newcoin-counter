"""Synthetic engraving checks: separate calibration/test frames, never touches real photos."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess as sp
import sys

import cv2 as cv
import numpy as np
from playwright.sync_api import sync_playwright

import vision

ROOT = Path(__file__).resolve().parents[1]


def coin_img(dst, cx, cy, d, val, ang_deg=0.0, back=False, glare=False, cover_zero=False):
    """Draw a synthetic octagon coin with optional realistic proportional digits + emblem motif."""
    sz = int(round(d * 1.4)) | 1
    c = sz / 2.0
    patch = np.full((sz, sz, 3), 232, np.uint8)
    angles = np.arange(8) * np.pi / 4 + np.pi / 8
    rad = d / (2.0 * np.cos(np.pi / 8))
    outer = np.int32(np.rint(np.c_[np.cos(angles), np.sin(angles)] * rad + [c, c]))
    cv.fillConvexPoly(patch, outer, (34, 33, 32) if back else (174, 210, 229))
    if not back:
        inner = np.int32(np.rint(np.c_[np.cos(angles), np.sin(angles)] * rad * 0.87 + [c, c]))
        cv.polylines(patch, [inner], True, (72, 96, 122), max(1, int(round(d * 0.012))))
        if val is not None:
            text_layer = np.full((sz, sz, 3), (174, 210, 229), np.uint8)
            txt = str(val)
            fs = d / 112.0
            th = max(2, int(round(d * 0.024)))
            (tw, th_px), _ = cv.getTextSize(txt, cv.FONT_HERSHEY_SIMPLEX, fs, th)
            # Draw number left of center and an emblem loop right of center, mirroring real coins.
            em_w = int(round(d * 0.13))
            gap = int(round(d * 0.05))
            total_w = tw + gap + em_w
            x_txt = int(round(c - total_w / 2.0))
            y_txt = int(round(c + th_px / 2.0))
            cv.putText(text_layer, txt, (x_txt, y_txt), cv.FONT_HERSHEY_SIMPLEX, fs, (68, 98, 128), th, cv.LINE_AA)
            ex0 = x_txt + tw + gap
            ey0 = int(round(c - th_px * 0.45))
            ey1 = int(round(c + th_px * 0.45))
            cv.line(text_layer, (ex0, ey0), (ex0, ey1), (68, 98, 128), th, cv.LINE_AA)
            cv.line(text_layer, (ex0 + em_w, ey0), (ex0 + em_w, ey1), (68, 98, 128), th, cv.LINE_AA)
            cv.line(text_layer, (ex0, int(c)), (ex0 + em_w, int(c - th_px * 0.18)), (68, 98, 128), th, cv.LINE_AA)
            if cover_zero and val in (10, 20):
                # Cover 0 while preserving left digit and right emblem.
                zx = x_txt + int(round(tw * 0.72))
                cv.circle(text_layer, (zx, int(c)), max(4, int(round(d * 0.14))), (174, 210, 229), -1)
            M = cv.getRotationMatrix2D((c, c), ang_deg, 1.0)
            text_rot = cv.warpAffine(text_layer, M, (sz, sz), borderValue=(174, 210, 229))
            if glare:
                Y, X = np.ogrid[:sz, :sz]
                spot = np.exp(-((X - c * 0.85) ** 2 + (Y - c * 0.85) ** 2) / (2 * (d * 0.18) ** 2))
                text_rot = np.clip(text_rot.astype(np.float32) + spot[:, :, None] * 60.0, 0, 255).astype(np.uint8)
            patch = text_rot
    # Blit octagon into destination image
    omask = np.zeros((sz, sz), np.uint8)
    cv.fillConvexPoly(omask, outer, 255)
    x0 = int(round(cx - c))
    y0 = int(round(cy - c))
    roi = dst[y0:y0 + sz, x0:x0 + sz]
    roi[omask > 0] = patch[omask > 0]


def make_scene(items, w=1420, h=960, bg=127, markers=True, contrast=1.0):
    img = np.full((h, w, 3), bg, np.uint8)
    if markers:
        for ax, ay in ((60, 55), (w - 60, 55), (w - 60, h - 55), (60, h - 55)):
            cv.circle(img, (ax, ay), 18, (230, 78, 10), -1)
    for spec in items:
        coin_img(img, *spec)
    if contrast != 1.0:
        img = cv.convertScaleAbs(img, alpha=contrast, beta=int(128 * (1 - contrast)))
    return cv.GaussianBlur(img, (3, 3), 0.7)


def warp_persp(img, w=1420, h=960):
    src = np.float32([[60, 55], [w - 60, 55], [w - 60, h - 55], [60, h - 55]])
    dst = np.float32([[220, 90], [w + 150, 145], [w + 270, h - 10], [130, h - 40]])
    M = cv.getPerspectiveTransform(src, dst)
    return cv.warpPerspective(img, M, (1920, 1080), borderValue=(95, 95, 95))


def test_detector():
    # 1. Separate calibration photo with rotated row coins and wood-like background.
    cal_items = [
        (220, 480, 100, 1, 15, False),
        (410, 480, 125, 2, 180, False),
        (610, 480, 150, 5, -90, False),
        (850, 480, 200, 10, 40, False),
        (1140, 480, 250, 20, -135, False),
    ]
    cal = warp_persp(make_scene(cal_items, markers=True))
    prof = vision.detect(cal, 'calibrate', markers=True)['profile']
    assert prof and set(prof.get('glyphs', {})) == {'1', '2', '5', '10', '20'}, prof

    # Old profile without glyphs still works identically cleanly.
    old_prof = {k: v for k, v in prof.items() if k != 'glyphs'}

    # 2. Scan with arbitrary rotations, glare, reverse sides, close coins, clipped coin, occluded 0, ambiguous size, conflict!
    scan_items = [
        (260, 270, 100, 1, 72, False),                     # 1 rotated
        (450, 270, 125, 2, 205, False, True),              # 2 with glare
        (660, 270, 150, 5, -55, False),                    # 5 rotated
        (930, 270, 200, 10, 130, False, False, True),      # 10 with covered 0!
        (290, 620, 250, 20, -25, False, False, True),      # 20 with covered 0!
        (560, 620, 150, None, 0, True),                    # dark empty back 'B'
        (760, 620, 125, 2, 18, False),                     # close pair left
        (890, 620, 125, 2, -162, False),                   # close pair right (gap 5 px)
        (1140, 620, 175, 10, 60, False),                   # ambiguous size (175 px between 10=200 & 5=150) -> hint only!
        (1140, 270, 200, 2, 10, False),                    # conflict: 200px size (=10) with '2' engraved!
    ]
    test_raw = make_scene(scan_items, markers=True, contrast=0.72)
    test_frame = warp_persp(test_raw)
    old_res = vision.detect(test_frame, profile=old_prof, markers=True)
    new_res = vision.detect(test_frame, profile=prof, markers=True)
    assert len(old_res['coins']) == len(new_res['coins']) == 10
    assert [c['value'] for c in old_res['coins']] == [c['value'] for c in new_res['coins']], 'Values must never be auto-changed!'
    assert not any(c.get('digitHint') or c.get('digitCheck') for c in old_res['coins'])

    by_val = {(c['d'] > 170 and c['d'] < 180 and 'ambig') or (c['side'] == 'B' and 'back') or c['value']: c for c in new_res['coins']}
    # Check close, rotated, glare coins confirmed cleanly
    matched = [c for c in new_res['coins'] if c['value'] in (1, 2, 5) and c['side'] == 'A' and c.get('digitCheck') == 'match']
    assert len(matched) == 5, new_res['coins']
    # Blank reverse emits no digit suggestion or mismatch
    back_c = next(c for c in new_res['coins'] if c['side'] == 'B')
    assert back_c['value'] == 5 and not back_c.get('digitCheck') and not back_c.get('digitHint')
    # Obscured zero on 10 & 20 NEVER becomes 1 or 2!
    for c in new_res['coins']:
        if c['value'] in (10, 20) and c.get('digitHint') in (1, 2) and c.get('digitCheck') == 'mismatch':
            # Only the intentional size-200 / '2'-glyph conflict coin at x≈1140 had real '2', whereas covered-0 10 & 20 must NOT!
            assert c['x'] > 950 and c['y'] < 450, c
    # Ambiguous intermediate coin (~175px) keeps value=None and gives hint=10!
    ambig = next(c for c in new_res['coins'] if c['value'] is None)
    assert ambig.get('digitCheck') == 'hint' and ambig.get('digitHint') == 10, ambig
    # Intentional mismatch coin (size=10, glyph=2) keeps value=10 and flags mismatch -> hint=2!
    conf = next(c for c in new_res['coins'] if c.get('digitCheck') == 'mismatch')
    assert conf['value'] == 10 and conf['digitHint'] == 2, conf
    assert 'размер и цифра' in new_res['note'], new_res['note']

    # 3. Distance invariance (0.65x zoom) without markers + zone=[8, 8, 8, 8] (pre-inverse offset test) + cropped edge coin
    small_cal = cv.resize(make_scene(cal_items, markers=False), (0, 0), fx=0.65, fy=0.65, interpolation=cv.INTER_AREA)
    prof_small = vision.detect(small_cal, 'calibrate')['profile']
    edge_items = cal_items + [(118, 220, 150, 5, 0, False)]  # clipped at left zone border -> 'Край кадра'
    small_scan = cv.resize(make_scene(edge_items, markers=False), (0, 0), fx=0.65, fy=0.65, interpolation=cv.INTER_AREA)
    z_res = vision.detect(small_scan, profile=prof_small, zone=[8, 8, 8, 8])
    for c in z_res['coins']:
        if c['shape']:
            assert not c.get('digitCheck') and not c.get('digitHint'), c
        else:
            assert c.get('digitCheck') == 'match' and c['digit'] == c['value'], c
    from phone import phone
    p_row = phone(cal, 'row')
    assert set(p_row.get('glyphs') or {}) == {'1', '2', '5', '10', '20'}, p_row.get('glyphs')
    p_cnt = phone(test_frame, 'count', sizes=p_row['sizes'], back=p_row['sizes'], glyphs=p_row['glyphs'])
    assert any(c.get('digitCheck') == 'mismatch' and c['digitHint'] == 2 for c in p_cnt['coins'])
    assert any(c.get('digitCheck') == 'hint' and c['digitHint'] == 10 and c['value'] is None for c in p_cnt['coins'])
    print('Engraving unit & geometry checks OK (1/2/5/10/20, tilt, glare, low-contrast, B, close, covered-0, ambig hint, conflict, clipped, zone)')
    return cal, test_frame


def test_ui_flow(cal, test_frame):
    # Verify Node server.js passes glyphs cleanly and Playwright UI renders mismatch (10≠2) + hint (10?) without changing sum!
    _, enc_cal = cv.imencode('.jpg', cal)
    _, enc_scan = cv.imencode('.jpg', test_frame)
    with TemporaryDirectory() as tmp:
        env = dict(os.environ, NEWCOINS_PORT='18549', NEWCOINS_PHONE_PORT='18551',
                   NEWCOINS_ISOLATED='1', NEWCOINS_DISABLE_GOOGLE='1', NEWCOINS_DATA_DIR=tmp)
        proc = sp.Popen(['node', 'server.js'], cwd=ROOT, env=env, stdout=sp.PIPE, text=True, encoding='utf8')
        try:
            line = proc.stdout.readline()
            assert '18549' in line, line
            url = 'http://127.0.0.1:18549/?test'
            with sync_playwright() as pw:
                b = pw.chromium.launch(channel='chrome', headless=True)
                pg = b.new_page(viewport={'width': 1366, 'height': 768})
                pg.goto(url)
                pg.click('#settings')
                pg.check('#markers')
                pg.locator('dialog').get_by_text('Применить', exact=True).click()
                pg.set_input_files('#file', {'name': 'cal.jpg', 'mimeType': 'image/jpeg', 'buffer': enc_cal.tobytes()})
                pg.wait_for_timeout(300)
                pg.get_by_text('Снять ряд', exact=True).click()
                pg.get_by_text('Сохранить ряд', exact=True).click()
                assert pg.evaluate("Object.keys(profile.glyphs||{}).length") == 5
                pg.set_input_files('#file', {'name': 'scan.jpg', 'mimeType': 'image/jpeg', 'buffer': enc_scan.tobytes()})
                pg.wait_for_timeout(300)
                pg.get_by_text('Посчитать', exact=True).click()
                pg.wait_for_function("() => mode === 'review' && !!result && result.coins.length === 10")
                # Sum excludes '?' ambiguous coin (5+1+2+5+2+2+10+20+10 = 57), needCheck=True due to ? and mismatch!
                info = pg.evaluate("({sum: sum(counts), needCheck, msg: document.querySelector('#message').textContent, hints: result.coins.map(c=>[c.value, c.digitCheck, c.digitHint])})")
                assert info['sum'] == 57 and info['needCheck'] is True, info
                assert 'размер и цифра' in info['msg'], info
                # Tap mismatched coin on canvas -> modal explains discrepancy & highlights suggested digit '2'
                pg.evaluate("""() => {
                    const c = result.coins.find(x => x.digitCheck === 'mismatch');
                    const box = canvas.getBoundingClientRect();
                    const k = Math.min(box.width / canvas.width, box.height / canvas.height);
                    const cx = (c.x - canvas.width / 2) * k + box.left + box.width / 2;
                    const cy = (c.y - canvas.height / 2) * k + box.top + box.height / 2;
                    canvas.dispatchEvent(new MouseEvent('click', {bubbles: true, clientX: cx, clientY: cy}));
                }""")
                assert 'гравировка — на 2 НК' in pg.inner_text('#body')
                pg.click('#close')
                b.close()
            print('UI hint/mismatch integration OK')
        finally:
            import urllib.request
            try:
                urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:18549/stop', data=b'',
                    headers={'Origin': 'http://127.0.0.1:18549', 'X-Newcoins': 'stop'}), timeout=5).read()
                proc.wait(timeout=8)
            except Exception:
                proc.kill()


if __name__ == '__main__':
    c_img, s_img = test_detector()
    test_ui_flow(c_img, s_img)
