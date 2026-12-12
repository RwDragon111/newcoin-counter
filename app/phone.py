"""Rectify every new phone shot. Never reuse desktop geometry."""
import numpy as np
from vision import plane, detect


def phone(frame, mode, sizes=None, zone=None):
    h, w = frame.shape[:2]
    if max(w, h) > 2048 or min(w, h) < 480 or mode not in ('field', 'row', 'count'):
        raise ValueError('Снимите всё поле крупнее. Минимум 480 пикселей по короткой стороне.')
    _, _, marks = plane(frame)
    if marks is None:
        raise ValueError('Нужны все четыре синие точки. Снимите лист целиком при ровном свете.')
    xy = np.asarray(marks)
    a, b, c, d = np.linalg.norm(np.roll(xy, -1, axis=0)-xy, axis=1)
    if (not 1.30 < (a+c)/(b+d) < 1.78 or min(a/c, c/a, b/d, d/b) < .72
            or min(a, c) < 540 or np.min(xy) < 8 or np.min(np.array([w,h])-xy) < 8):
        raise ValueError('Держите телефон прямо над листом. Длинная сторона поля должна идти поперёк кадра.')
    if mode == 'field':
        return dict(marks=marks)
    if mode == 'row':
        result = detect(frame, 'calibrate', markers=True)
        if len(result['coins']) != 5:
            raise ValueError('Оставьте только пять целых монет в ряд.')
        sizes = result['profile']['sizes']
        return dict(marks=marks, sizes=sizes, coins=result['coins'])
    if not sizes or len(sizes) != 5:
        raise ValueError('Сначала снимите ряд.')
    # Markers restore the same 5 px/mm plane, regardless of sensor or zoom.
    profile = dict(resolution=[w,h], marks=marks, sizes=sizes, back=sizes)
    result = detect(frame, profile=profile, markers=True, zone=zone)
    coins = result['coins']
    for coin in coins:
        if coin['side'] == 'B' and not coin['shape']:
            coin.update(value=None, shape='Переверните монету цифрами вверх.')
    if len(coins) > 100:
        raise ValueError('Слишком много контуров. Уберите лишнее с поля.')
    return dict(marks=marks, coins=coins, note=result['note'])
