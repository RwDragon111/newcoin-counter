"""Single-frame coin detector. Geometry is measured on a rectified image."""
import cv2 as cv
import numpy as np
from math import sqrt, pi

VALUES = [1, 2, 5, 10, 20]
FLATS = np.array([20, 25, 30, 40, 50], float)
AREA = 2 * (sqrt(2) - 1)   # area of a regular octagon / across-flats distance squared
cv.setNumThreads(3)


def plane(frame):
    # Four blue markers on the corners of a 260 x 170 mm rectangle.
    h, w = frame.shape[:2]
    mask = cv.inRange(cv.cvtColor(frame, cv.COLOR_BGR2HSV), (98, 100, 65), (131, 255, 255))
    centers = []
    for contour in cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        (x, y), r = cv.minEnclosingCircle(contour)
        if 3 < r < min(h, w)*.08 and cv.contourArea(contour) > 1.45*r*r:
            centers.append((x, y))
    if len(centers) != 4:
        return frame, None, None
    p = np.float32(centers)
    s, d = p.sum(axis=1), p[:, 0]-p[:, 1]
    p = p[[s.argmin(), d.argmax(), s.argmax(), d.argmin()]]
    if not cv.isContourConvex(p) or cv.contourArea(p) < h*w*.22:
        return frame, None, None
    q = np.float32([[0, 0], [1300, 0], [1300, 850], [0, 850]])
    m = cv.getPerspectiveTransform(p, q)
    return cv.warpPerspective(frame, m, (1300, 850)), np.linalg.inv(m), p.tolist()


def masks(frame):
    b,g,r=cv.split(cv.GaussianBlur(frame,(5,5),1.25))
    level=float(np.median(g[::7,::7]))
    warmth=cv.subtract(r,b)
    base=float(np.median(warmth[::7,::7]))
    # A white sheet can be darker than a coin on the next table.
    # Evaluate chroma and luminance separately at every exposure.
    warm=(warmth>max(29,base+21)) & (cv.subtract(g,b)>max(10,base*.36)) & (g>level*.47)
    bright=g>min(202,max(102,level+39))
    white=base<33 and level>=95
    light=warm | (bright if level<171 else (bright & (warmth>base+8))) if white else bright
    if white:
        # Edge evidence breaks shadows bridging adjacent pale tokens.
        chroma_edges=cv.Canny(warmth,38,92)
        light[(chroma_edges!=0)&(warmth<base+24)]=False
    dark=(g<min(88,level*.59)) & ((cv.absdiff(r,g)<21)|(g<48))
    if level<67:
        dark[:]=False
    for side,raw in [('A',light),('B',dark)]:
        mask=cv.medianBlur(raw.astype('uint8')*255,5)
        kernel=cv.getStructuringElement(cv.MORPH_ELLIPSE,(5,5))
        yield side,cv.morphologyEx(mask,cv.MORPH_OPEN,kernel)

def separate(c, minimum, templates):
    """Distance peaks seed regular convex tokens. Require visible boundary support."""
    x,y,w,h=cv.boundingRect(c)
    if min(w,h)<minimum*1.45 or max(w,h)>minimum*21:
        return None
    corner=np.int32([x-2,y-2])
    filled=np.zeros((h+4,w+4),np.uint8)
    cv.drawContours(filled,[c-corner],0,255,-1)
    d=cv.distanceTransform(filled,cv.DIST_L2,5)
    smooth=cv.GaussianBlur(d,(0,0),max(1,minimum*.055))
    span=max(3,int(minimum*.52))
    maxima=(smooth==cv.dilate(smooth,np.ones((span,span),np.uint8))) & (d>minimum*.68)
    pts=[]
    for yy,xx in sorted(np.argwhere(maxima),key=lambda p:-d[tuple(p)]):
        r=float(d[yy,xx])
        if all(np.hypot(px-xx,py-yy)>max(r,pr)*.86 for px,py,pr in pts):
            pts.append((float(xx),float(yy),r))
        if len(pts)>18:
            return None
    if len(pts)<2:
        return None
    # With substantial occlusion the hidden extent is ambiguous.
    for i,(cx,cy,r) in enumerate(pts):
        for px,py,pr in pts[:i]:
            if np.hypot(cx-px,cy-py)<.81*(pr+r):
                return None
    yy,xx=np.nonzero(filled)
    dist=np.array([np.hypot(xx-px,yy-py)-r for px,py,r in pts])
    owner=dist.argmin(axis=0)
    edges=cv.morphologyEx(filled,cv.MORPH_GRADIENT,np.ones((3,3),np.uint8))
    ey,ex=np.nonzero(edges)
    pieces=[]
    for i,(cx,cy,r) in enumerate(pts):
        # Fit visible octagon edges via polar bins, including modest perspective.
        radius=np.hypot(ex-cx,ey-cy)
        good=(radius>.87*r)&(radius<1.24*r)
        angles=np.arctan2(ey[good]-cy,ex[good]-cx)
        if templates is not None:
            # Compare the visible sides with the five calibrated octagons.
            # A broad window here only rules out implausible split locations.
            median_radius=np.median(radius[good]) if good.any() else 0
            widths=np.asarray(templates)
            if np.min(np.abs(median_radius*1.94/widths-1))>.18:
                return None
        if len(np.unique(np.floor(angles*16/pi)))<20:
            return None
        part=np.zeros_like(filled)
        subset=owner==i
        part[yy[subset],xx[subset]]=255
        seg=max(cv.findContours(part,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0],key=cv.contourArea)
        if cv.contourArea(seg)<2.68*r*r:
            return None
        pieces.append(seg+corner)
    return pieces


def segment(frame,minimum,profile):
    for side,mask in masks(frame):
        output=[]
        for c in cv.findContours(mask,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0]:
            if cv.contourArea(c)<AREA*minimum**2:
                continue
            hull=cv.convexHull(c)
            ha=cv.contourArea(hull)
            a,b=cv.minAreaRect(hull)[1]
            if ha==0 or min(a,b)<max(a,b)*.19:
                continue
            pieces=None
            if .52*ha<cv.contourArea(c)<.97*ha or min(a,b)<.8*max(a,b):
                templates=profile['sizes' if side=='A' else 'back'] if profile else None
                pieces=separate(c,minimum,templates)
            output.extend(pieces or [c])
        yield side,output
def measure(frame, inverse=None, minimum=24,profile=None):
    h, w = frame.shape[:2]
    result = []
    for side, contours in segment(frame,minimum,profile):
        for contour in contours:
            area = cv.contourArea(contour)
            if area < AREA * minimum**2:
                continue
            hull = cv.convexHull(contour)
            box, (a,b), _ = cv.minAreaRect(hull)
            ha = cv.contourArea(hull)
            size = sqrt(ha / AREA)
            if min(a,b)<.915*max(a,b):
                size = .55*size+.45*max(a,b)
            x,y,bw,bh = cv.boundingRect(hull)
            roundness = 4*pi*ha / cv.arcLength(hull,True)**2
            if area < .50*ha or min(a,b) < .32*max(a,b):
                continue
            border=min(x, y, w-x-bw, h-y-bh)
            if border<=2:
                # A half coin has aspect ~0.5 and circularity ~0.74. Keep
                # plausible fragments as warnings only, ignoring long sheet edges.
                limit=max(profile['sizes'][-1],profile['back'][-1])*1.25 if profile else min(w,h)*.37
                if min(a,b)<max(a,b)*.38 or roundness<.64 or size>limit:
                    continue
            if area<.78*ha and size<minimum*1.55:
                continue
            reason = ''
            if border <= max(2, .04*size):
                reason = 'Край кадра'
            elif min(a,b) < .81*max(a,b) or area < .91*ha or roundness < .895:
                reason = 'Форма или наложение'
            elif inverse is not None and (x < 32 or y < 32 or x+bw > w-32 or y+bh > h-32):
                reason = 'У границы поля'
            poly = cv.approxPolyDP(contour, max(1, size*.012), True).astype('float32')
            center = np.float32([[box]])
            if inverse is not None:
                center = cv.perspectiveTransform(center, inverse)
                poly = cv.perspectiveTransform(poly, inverse)
            result.append(dict(x=round(float(center[0,0,0])), y=round(float(center[0,0,1])),
                d=round(size,2), side=side, shape=reason, value=None,
                points=poly[:,0,:].round().astype(int).tolist()))
    # Both edges of a laser-etched rim may form full contours. Keep the
    # outer one, including its "cut off" state when it meets the frame.
    unique = []
    for c in sorted(result, key=lambda z: (z['shape']=='Форма или наложение', -z['d'])):
        if any(abs(c['x']-k['x'])+abs(c['y']-k['y']) < k['d']*.19
               and c['d'] > k['d']*.58 for k in unique):
            continue
        unique.append(c)
    return sorted(unique, key=lambda c: c['x'])


def calibrate(coins, marked):
    row = [c for c in coins if not c['shape']]
    message = 'Положите в ряд по одной монете каждого номинала с промежутками.'
    if len(row)!=5:
        raise ValueError(f'Целых монет в ряду — {len(row)}. '+message)
    if row[0]['d'] > row[-1]['d']:
        row.reverse()
    sizes = np.array([c['d'] for c in row])
    scales = sizes/FLATS
    scale = np.median(scales)
    if np.max(abs(scales/scale-1))>.095 or np.min(np.diff(sizes)/sizes[:-1]) < .12:
        raise ValueError('Проверьте порядок 1, 2, 5, 10, 20 и наклон камеры.')
    if np.ptp([c['y'] for c in row]) > sizes[-1]*.84:
        raise ValueError('Выровняйте ряд по горизонтали.')
    if sizes[0] < 36:
        raise ValueError('Приблизьте камеру. Мелкая монета должна быть шире 36 пикселей.')
    if marked and abs(scale/5-1) > .085:
        raise ValueError('Проверьте расстояние между метками — 260 × 170 мм по центрам.')
    for c, v in zip(row, VALUES):
        c['value'] = v
    return sizes.tolist()


def classify(coins, profile):
    for coin in coins:
        sizes = profile['sizes'] if coin['side']=='A' else profile['back']
        error = np.abs(np.asarray(sizes)-coin['d'])/np.asarray(sizes)
        i,j = error.argsort()[:2]
        if not coin['shape'] and (error[i] > .093 or error[j]-error[i] <= .038):
            coin['reject'] = 'size' if error[i] > .093 else 'margin'
            coin['gap'] = round(float(error[j]-error[i])*100, 1)
        coin['error'] = round(float(error[i])*100,1)
        if not coin['shape'] and error[i] <= .093 and error[j]-error[i] > .038:
            coin['value'] = VALUES[i]
        elif not coin['shape']:
            coin['uncertain'] = 'Промежуточный размер'
    return coins



def local_twenty(coins, profile):
    """Only reconsider an intact face between the two largest templates.

    On an unmarked plane the projected width changes smoothly. Fit a local
    linear approximation from independent accepted faces, never from the
    candidate or a previous correction. Decline noisy or sparse layouts.
    """
    ten, twenty = profile['sizes'][-2:]
    faces = [c for c in coins if c['side'] == 'A' and not c['shape']]
    targets = [c for c in faces if c.get('uncertain') and
               1.04 * ten < c['d'] < .96 * twenty]
    if not targets:
        return
    refs = [c for c in faces if c['value']]
    values = {c['value'] for c in refs}
    if len(refs) < 6 or len(values) < 3 or not {10, 20} <= values:
        return
    xy = np.array([[c['x'], c['y']] for c in refs], float)
    scales = np.array([c['d']/FLATS[VALUES.index(c['value'])] for c in refs])
    # Use observed face widths, not the nominal distance between centres.
    origin = xy.mean(axis=0)
    design = np.column_stack(((xy-origin)/twenty, np.ones(len(xy))))
    inv = np.linalg.pinv(design)
    fit = inv @ scales
    residual = scales - design @ fit
    if np.linalg.matrix_rank(design) != 3 or max(abs(residual/scales)) > .04:
        return
    reference = np.median([c['d'] for c in refs if c['value'] == 20])
    for c in targets:
        pos = np.array([c['x'], c['y']])
        near = np.linalg.norm(xy-pos, axis=1) < 2.2*c['d']
        if sum(near) < 3 or len({r['value'] for r, ok in zip(refs, near) if ok}) < 2:
            continue
        weights = np.r_[(pos-origin)/twenty, 1.] @ inv
        scale = float(weights @ scales)
        if scale <= 0 or np.linalg.norm(weights) > 1.25:
            continue
        # Independent check against nearby faces and the full-size twenty.
        expected = scale * FLATS[-1]
        error = abs(c['d']/expected - 1)
        c['localScale'] = round(scale, 3)
        c['localError20'] = round(float(100*error), 1)
        if not .80 < expected/reference < .94 or error > .04:
            continue
        if abs(np.median(scales[near])/scale - 1) > .075:
            continue
        if any(np.hypot(c['x']-r['x'], c['y']-r['y']) < .49*(c['d']+r['d'])
               for r in coins if r is not c):
            continue
        c['value'] = 20
        c['localCheck'] = True
        del c['uncertain']


def detect(frame, mode='scan', profile=None, markers=False, zone=None):
    h,w = frame.shape[:2]
    field, inv, marks = plane(frame) if markers else (frame, None, None)
    if markers and marks is None:
        raise ValueError('Не видны четыре синие метки. Освободите углы поля.')
    if profile and (profile['resolution']!=[w,h] or bool(profile['marks'])!=markers):
        raise ValueError('Поле или разрешение изменилось. Повторите настройку.')
    if profile and markers and np.max(np.linalg.norm(np.array(profile['marks'])-marks,axis=1)) > .045*min(w,h):
        raise ValueError('Камера сдвинулась. Верните её на место или повторите настройку.')
    # Insets on a marked sheet belong to the rectified plane. Detect the four
    # anchors on the full photo, then restrict segmentation to the selected pixels.
    if zone and (not markers or mode != 'calibrate'):
        if (len(zone)!=4 or not all(type(z) in (int,float) and 0<=z<=90 for z in zone)
                or zone[0]+zone[2]>90 or zone[1]+zone[3]>90):
            raise ValueError('Оставьте хотя бы 10 % ширины и высоты поля.')
        left,top,right,bottom=zone
        fh,fw=field.shape[:2]
        x,y=round(fw*left/100),round(fh*top/100)
        x2,y2=fw-round(fw*right/100),fh-round(fh*bottom/100)
        field=field[y:y2,x:x2]
        translate=np.array([[1.,0,x],[0,1.,y],[0,0,1.]])
        inv=inv@translate if markers else translate
    minimum = profile['sizes'][0]*.47 if profile else min(field.shape[:2])*.036
    coins = measure(field, inv, max(16, minimum),profile)
    if mode=='empty':
        zone_g=field[::7,::7,1]
        lo,hi=np.percentile(zone_g,[10,90])
        reason='Уберите предметы и проверьте границы зоны.' if coins else (
            'Низкая яркость. Добавьте свет для тёмных сторон.' if lo<60 else (
            'Блики или резкие тени. Выровняйте свет.' if hi-lo>76 or hi>249 else
            'Зона свободна. Освещение ровное.'))
        return dict(note=reason, objects=len(coins), range=[round(lo),round(hi)])
    if mode=='calibrate':
        sizes = calibrate(coins, markers)
        row = [c for c in coins if c['value']]
        sides = set(c['side'] for c in row)
        if len(sides)!=1:
            raise ValueError('Поверните все пять монет одинаковой стороной вверх.')
        if sides=={'B'}:
            if not profile:
                raise ValueError('Сначала снимите ряд цифрами вверх.')
            if max(abs(np.array(sizes)/profile['sizes']-1)) > .17:
                raise ValueError('Масштаб изменился. Повторите настройку с лицевой стороны.')
            profile = dict(profile, back=sizes, learned=True)
        else:
            back = (FLATS * np.max(sizes/FLATS)).round(2).tolist()
            profile = dict(resolution=[w,h], sizes=sizes, marks=marks, back=back, learned=False)
    elif profile:
        classify(coins, profile)
        # Never combine a severely truncated region with a confident neighbour.
        if not markers:
            for i,a in enumerate(coins):
                for b in coins[:i]:
                    if np.hypot(a['x']-b['x'], a['y']-b['y']) < .385*(a['d']+b['d']):
                        for c in (a,b):
                            c.update(shape='Сильное перекрытие. Раздвиньте монеты.',value=None)
            local_twenty(coins, profile)
    level = float(np.median(field[::8, ::8, 1]))
    note = 'Очень тёмный фон. Проверьте обороты или подложите белый лист.' if level <= 75 else ''
    if any(c.get('localCheck') for c in coins):
        note = (note + ' Сверьте 20 с оранжевой меткой. Размер уточнён по соседним монетам.').strip()
    return dict(coins=coins, profile=profile, marks=marks, note=note, level=level)
