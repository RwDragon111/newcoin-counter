"""Rectify every new phone shot. Never reuse desktop geometry."""
import numpy as np
from vision import plane, detect


def phone(frame, mode, sizes=None, zone=None, back=None, layout=None, glyphs=None):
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
        prior=dict(resolution=[w,h],marks=marks,sizes=sizes,back=back or sizes) if sizes else None
        if prior and glyphs:
            prior['glyphs']=glyphs
        result=detect(frame,'calibrate',profile=prior,markers=True,layout=layout)
        saved=result['profile']
        return dict(marks=marks,sizes=saved and saved['sizes'],coins=result['coins'],
                    back=saved['back'] if saved and saved['learned'] else None,
                    glyphs=saved and saved.get('glyphs'),
                    calibrationError=result.get('calibrationError'))
    if not sizes or len(sizes) != 5:
        raise ValueError('Сначала снимите ряд.')
    # Markers restore the same 5 px/mm plane, regardless of sensor or zoom.
    profile = dict(resolution=[w,h], marks=marks, sizes=sizes, back=back or sizes)
    if glyphs:
        profile['glyphs']=glyphs
    result = detect(frame, profile=profile, markers=True, zone=zone)
    coins = result['coins']
    for coin in coins:
        if not back and coin['side'] == 'B' and not coin['shape']:
            coin.update(value=None, shape='Переверните монету цифрами вверх.')
    if len(coins) > 100:
        raise ValueError('Слишком много контуров. Уберите лишнее с поля.')
    return dict(marks=marks, coins=coins, note=result['note'])
