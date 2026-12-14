"""Reproducible, synthetic end-to-end (JPEG to JSON, not camera/network) AprilTag timings."""
import argparse
import json
from time import perf_counter

import numpy as np
from test_handheld_mat import (add_seam, build_calibration_sheet, decode_jpg, detect,
                               draw_coin_mm, photograph_sheet, render_mat_canvas)

A4 = 'Newcoins-Scan-Mat-A4-Wide.pdf'
A3 = 'Newcoins-A3-Wide-Print-on-2xA4.pdf'
COINS = [
    (74, 58, 1, 'B'), (122, 62, 10, 'A'), (155, 65, 1, 'A'), (178, 59, 1, 'B'),
    (203, 62, 1, 'B'), (46, 102, 1, 'A'), (76, 102, 2, 'A'), (112, 104, 5, 'A'),
    (156, 103, 10, 'A'), (215, 101, 20, 'A'), (76, 134, 5, 'A'), (122, 148, 20, 'B')
]


def calibrated_profile():
    profile = None
    for side, layout in [('A', 'light'), ('B', 'dark')]:
        sheet = build_calibration_sheet(A4, 'a4_wide', False, side)
        img = decode_jpg(photograph_sheet(sheet, scale=.8, tilt_x=10, tilt_y=-5))
        profile = detect(img, mode='calibrate', profile=profile, layout=layout, april_tag=True)['profile']
        assert profile and len(profile['glyphs']) == 5
    return profile


def scenes():
    sheet = render_mat_canvas(A4)
    for x, y, v, s in COINS:
        draw_coin_mm(sheet, 'a4_wide', x, y, v, side=s)
    values = [v for _, _, v, _ in COINS]
    for size in [(1920, 1080), (2048, 1536), (4032, 3024)]:
        yield 'A4-%dx%d' % size, photograph_sheet(sheet, size, scale=.80, tilt_x=10, tilt_y=-5), values
    large = add_seam(render_mat_canvas(A3), width_px=7, shade=50)
    many = []
    for row in range(4):
        for col in range(6):
            v = (1, 2, 5, 10, 20)[(row + col) % 5]
            draw_coin_mm(large, 'a3_wide', 80 + col * 52, 68 + row * 53, v,
                         side='B' if col == row else 'A', angle_deg=row*45+col*15)
            many.append(v)
    yield 'A3-2xA4-2048x1536', photograph_sheet(large, (2048, 1536), scale=.82, tilt_x=12, tilt_y=-8), many


def benchmark(n):
    profile = calibrated_profile()
    for label, jpeg, values in scenes():
        times = []
        for _ in range(n+1):
            start = perf_counter()
            result = detect(decode_jpg(jpeg), mode='scan', profile=profile, april_tag=True)
            json.dumps(result, ensure_ascii=False)
            times.append((perf_counter() - start) * 1000)
            got = [coin['value'] for coin in result['coins']]
            assert None not in got and sorted(got) == sorted(values), (label, got, values)
        print('%s: %d coins, %d NK, first %.1f ms; n=%d p50 %.1f p95 %.1f ms' %
              (label, len(values), sum(values), times[0], n, *np.percentile(times[1:], [50, 95])), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-n', type=int, default=10)
    benchmark(parser.parse_args().n)
