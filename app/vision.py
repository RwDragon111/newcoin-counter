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
    scale = 2 if min(h, w) >= 720 else 1
    small = cv.resize(frame, (w // scale, h // scale), interpolation=cv.INTER_AREA) if scale > 1 else frame
    sh, sw = small.shape[:2]
    mask = cv.inRange(cv.cvtColor(small, cv.COLOR_BGR2HSV), (98, 100, 65), (131, 255, 255))
    sx, sy = w / sw, h / sh
    centers = []
    for contour in cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        (x, y), r = cv.minEnclosingCircle(contour)
        if max(2.0, 3 / scale) < r < min(sh, sw) * .08 and cv.contourArea(contour) > 1.45 * r * r:
            centers.append((x * sx, y * sy))
    if len(centers) != 4:
        return frame, None, None
    p = np.float32(centers)
    c = p.mean(axis=0)
    p = p[np.argsort(np.arctan2(p[:, 1] - c[1], p[:, 0] - c[0]))]
    p = np.roll(p, -int(np.argmin(p.sum(axis=1))), axis=0)
    if not cv.isContourConvex(p) or cv.contourArea(p) < h * w * .08:
        return frame, None, None
    a, b, c_len, d = np.linalg.norm(np.roll(p, -1, axis=0) - p, axis=1)
    if b + d > a + c_len:
        p = np.roll(p, -1, axis=0)
    q = np.float32([[0, 0], [1300, 0], [1300, 850], [0, 850]])
    m = cv.getPerspectiveTransform(p, q)
    return cv.warpPerspective(frame, m, (1300, 850)), np.linalg.inv(m), p.tolist()


def masks(frame, trace=None):
    b,g,r=cv.split(cv.GaussianBlur(frame,(5,5),1.25))
    warmth=cv.subtract(r,b)
    # Sample the perimeter as well as the interior. A cluster in the middle
    # should not dictate the background, nor should a narrow border alone.
    def background(channel):
        grid=channel[::7,::7]
        y,x=(max(1,n//7) for n in grid.shape)
        rim=np.r_[grid[:y].ravel(),grid[-y:].ravel(),grid[y:-y,:x].ravel(),grid[y:-y,-x:].ravel()]
        return float(np.median(np.r_[grid.ravel(),rim]))
    level,base=background(g),background(warmth)
    def gt(arr,val):
        return cv.threshold(arr,int(np.floor(val)),255,cv.THRESH_BINARY)[1]
    def lt(arr,val):
        return cv.threshold(arr,int(np.ceil(val))-1,255,cv.THRESH_BINARY_INV)[1]
    # A white sheet can be darker than a coin on the next table.
    # Evaluate chroma and luminance separately at every exposure.
    gb=cv.subtract(g,b)
    warm=cv.bitwise_and(gt(warmth,max(29,base+21)),gt(gb,max(10,base*.36)))
    warm=cv.bitwise_and(warm,gt(g,level*.47))
    bright=gt(g,min(202,max(102,level+39)))
    white=base<33 and level>=95
    if white:
        light=cv.bitwise_or(warm,bright if level<171 else cv.bitwise_and(bright,gt(warmth,base+8)))
        if level>=170 and base<18 and min(g.shape)>=8:
            # Pale wood on white paper. Use local background chroma as well
            # as an absolute floor to reject neutral grey shadows.
            reduced=cv.resize(warmth,None,fx=.125,fy=.125,interpolation=cv.INTER_AREA)
            local=cv.morphologyEx(reduced,cv.MORPH_OPEN,np.ones((37,37),np.uint8))
            floor=cv.resize(local,(g.shape[1],g.shape[0]))
            pale=cv.bitwise_and(gt(warmth,max(12,base+10)),gt(cv.subtract(warmth,floor),9))
            pale=cv.bitwise_and(pale,gt(gb,6))
            pale=cv.bitwise_and(pale,gt(g,level*.55))
            light=cv.bitwise_or(light,pale)
        # Edge evidence breaks shadows bridging adjacent pale tokens.
        chroma_edges=cv.Canny(warmth,38,92)
        kill=cv.bitwise_and(chroma_edges,lt(warmth,base+24))
        light=cv.bitwise_and(light,cv.bitwise_not(kill))
    else:
        light=bright
    dark=cv.bitwise_and(lt(g,min(88,level*.59)),cv.bitwise_or(lt(cv.absdiff(r,g),21),lt(g,48)))
    if level<95:
        dark=cv.bitwise_and(dark,lt(g,level-17))
    if trace is not None:
        trace.update(level=level,base=base,masks={},components=[],filtered=[])
    kernel=cv.getStructuringElement(cv.MORPH_ELLIPSE,(5,5))
    for side,raw in [('A',light),('B',dark)]:
        mask=cv.medianBlur(raw,5)
        mask=cv.morphologyEx(mask,cv.MORPH_OPEN,kernel)
        if trace is not None:
            trace['masks'][side]=round(cv.countNonZero(mask)/mask.size,6)
        yield side,mask

def separate(c, minimum, templates, mask=None, log=None):
    """Distance peaks seed regular convex tokens. Require visible boundary support."""
    def reject(reason):
        if log is not None:
            log['reject']=reason
        return None
    x,y,w,h=cv.boundingRect(c)
    if min(w,h)<minimum*1.45 or max(w,h)>minimum*21:
        return reject('bounds')
    corner=np.int32([x-2,y-2])
    filled=np.zeros((h+4,w+4),np.uint8)
    cv.drawContours(filled,[c-corner],0,255,-1)
    if mask is not None:
        # RETR_EXTERNAL alone fills the gaps enclosed by a ring of touching
        # tokens. Keep substantial voids, close only strokes on the faces.
        patch=mask[y:y+h,x:x+w]
        k=max(5,int(minimum*.25)|1)
        closed=cv.morphologyEx(patch,cv.MORPH_CLOSE,cv.getStructuringElement(cv.MORPH_ELLIPSE,(k,k)))
        filled[2:-2,2:-2] &= closed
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
            return reject('too many peaks')
    if log is not None:
        log['peaks']=[[px+x-2,py+y-2,round(pr,1)] for px,py,pr in pts]
        log['parts']=[]
    if len(pts)<2:
        return reject('single peak')
    # With substantial occlusion the hidden extent is ambiguous.
    for i,(cx,cy,r) in enumerate(pts):
        for px,py,pr in pts[:i]:
            if np.hypot(cx-px,cy-py)<.81*(pr+r):
                return reject('overlap')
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
        support=len(np.unique(np.floor(angles*16/pi)))
        reason=''
        if templates is not None:
            diameter=np.median(radius[good])*1.94 if good.any() else 0
            if np.min(np.abs(diameter/np.asarray(templates)-1))>.18:
                reason='template'
        if support<20:
            reason='boundary'
        part=np.zeros_like(filled)
        subset=owner==i
        part[yy[subset],xx[subset]]=255
        seg=max(cv.findContours(part,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0],key=cv.contourArea)
        if cv.contourArea(seg)<2.68*r*r:
            reason='area'
        if log is not None:
            log['parts'].append(dict(support=support,area=cv.contourArea(seg),reject=reason))
        pieces.append((seg+corner,reason,2*r))
    if sum(not reason for _,reason,_ in pieces)<2:
        return reject('insufficient independent boundaries')
    return pieces


def segment(frame,minimum,profile,trace=None,roi=None):
    for side,mask in masks(frame,trace):
        output=[]
        if roi is not None:
            mask=cv.bitwise_and(mask,roi)
        for c in cv.findContours(mask,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0]:
            log=None
            if trace is not None:
                log=dict(side=side,box=cv.boundingRect(c),area=cv.contourArea(c),decision='small')
                trace['components'].append(log)
            if cv.contourArea(c)<AREA*minimum**2:
                continue
            hull=cv.convexHull(c)
            ha=cv.contourArea(hull)
            a,b=cv.minAreaRect(hull)[1]
            if log is not None:log['decision']='degenerate'
            if ha==0 or min(a,b)<max(a,b)*.19:
                continue
            pieces=None
            detail=log if log is not None else {}
            templates=profile['sizes' if side=='A' else 'back'] if profile else None
            suspect=.52*ha<cv.contourArea(c)<.97*ha or min(a,b)<.8*max(a,b)
            oversized=templates and ha>AREA*(templates[-1]*1.15)**2
            if log is not None:
                log['decision']='irregular' if suspect else 'oversized' if oversized else 'single'
            if suspect or oversized:
                pieces=separate(c,minimum,templates,mask,detail)
            ambiguous=detail.get('reject') in ('too many peaks','overlap','insufficient independent boundaries')
            output.extend(pieces or [(c,'compound' if ambiguous else '',None)])
        yield side,output
def measure(frame, inverse=None, minimum=24,profile=None,trace=None,polygon=None):
    h, w = frame.shape[:2]
    result = []
    roi=None
    if polygon is not None:
        roi=cv.fillConvexPoly(np.zeros((h,w),np.uint8),polygon,255)
        frame=frame.copy()
        # Outside colours must not set the exposure or chroma of the field.
        sample=frame[::5,::5][roi[::5,::5]>0]
        if not sample.size:
            raise ValueError('Поле слишком мало.')
        frame[roi==0]=np.median(sample,axis=0)
    for side, contours in segment(frame,minimum,profile,trace,roi):
        for contour,partial,inscribed in contours:
            def skip(reason):
                if trace is not None:trace['filtered'].append([side,cv.boundingRect(contour),reason])
            area = cv.contourArea(contour)
            if area < AREA * minimum**2:
                skip('area')
                continue
            hull = cv.convexHull(contour)
            box, (a,b), _ = cv.minAreaRect(hull)
            ha = cv.contourArea(hull)
            size = sqrt(ha / AREA)
            if min(a,b)<.915*max(a,b):
                size = .55*size+.45*max(a,b)
            if inscribed and not partial and .94*size < inscribed < size:
                # Contact seams can inflate a split convex hull. Use independent
                # inradius evidence only when the two estimates already agree.
                size=(size+inscribed)/2
            x,y,bw,bh = cv.boundingRect(hull)
            roundness = 4*pi*ha / cv.arcLength(hull,True)**2
            if area < .50*ha or min(a,b) < .32*max(a,b):
                skip('shape')
                continue
            border=min(x, y, w-x-bw, h-y-bh)
            if border<=2:
                # A half coin has aspect ~0.5 and circularity ~0.74. Keep
                # plausible fragments as warnings only, ignoring long sheet edges.
                limit=max(profile['sizes'][-1],profile['back'][-1])*1.25 if profile else min(w,h)*.37
                if min(a,b)<max(a,b)*.38 or roundness<.64 or size>limit:
                    skip('edge')
                    continue
            if area<.78*ha and size<minimum*1.55:
                skip('fragment')
                continue
            reason = ''
            convex_tilt = area >= .93 * ha
            min_aspect = .74 if convex_tilt else .81
            min_round = .865 if convex_tilt else .895
            if border <= max(2, .04*size):
                reason = 'Край кадра'
            elif min(a,b) < min_aspect*max(a,b) or area < .91*ha or roundness < min_round:
                reason = 'Форма или наложение'
            elif inverse is not None and (x < 32 or y < 32 or x+bw > w-32 or y+bh > h-32):
                reason = 'У границы поля'
            if partial and reason in ('','Форма или наложение'):
                reason='Не видна граница. Раздвиньте монеты.'
            if polygon is not None and any(
                    cv.pointPolygonTest(polygon,(int(px),int(py)),True)<=max(2,.04*size)
                    for px,py in hull[:,0]):
                reason='У границы поля'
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
            if trace is not None:trace['filtered'].append([c['x'],c['y'],'duplicate'])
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
    pts = np.array([[c['x'], c['y']] for c in row], float)
    origin = pts.mean(axis=0)
    _, _, vt = np.linalg.svd(pts - origin)
    if np.ptp((pts - origin) @ vt[1]) > sizes[-1]*.84:
        raise ValueError('Выровняйте ряд по линии.')
    if sizes[0] < 36:
        raise ValueError('Приблизьте камеру. Мелкая монета должна быть шире 36 пикселей.')
    if marked and abs(scale/5-1) > .085:
        raise ValueError('Проверьте расстояние между метками — 260 × 170 мм по центрам.')
    for c, v in zip(row, VALUES):
        c['value'] = v
    return sizes.tolist()


def prepare_rows(coins, inverse, marked, profile, layout, resolution):
    """Order on the rectified plane. Labels are tentative until all rows pass."""
    from itertools import combinations
    if layout not in (None,'single','double'):
        raise ValueError('Выберите один или два ряда.')
    double=layout=='double'
    points=np.float32([[[c['x'],c['y']]] for c in coins])
    if inverse is not None and coins:
        points=cv.perspectiveTransform(points,np.linalg.inv(inverse))
    groups={'A':[],'B':[]}
    for c,point in zip(coins,points):
        groups[c['side']].append(dict(c,x=float(point[0,0]),y=float(point[0,1]),original=c))
    sides='AB' if double else ('B' if groups['B'] and not groups['A'] else 'A')
    errors=[]
    samples={}
    if not double and groups['A'] and groups['B']:
        errors.append('В одном ряду нужны одинаковые стороны. Для двух рядов выберите «Два ряда».')
    if sides=='B' and not profile:
        errors.append('Сначала сохраните светлый ряд.')
    if double and groups['A'] and groups['B']:
        if max(c['y'] for c in groups['A'])>=min(c['y'] for c in groups['B']):
            errors.append('Разделите ряды. Светлые сверху, тёмные снизу.')
    for side in sides:
        name=('Верхний' if side=='A' else 'Нижний') if double else ('Светлый' if side=='A' else 'Тёмный')
        prefix=name+' ряд. '
        items=groups[side]
        if len(items)>=2:
            pts=np.array([[c['x'],c['y']] for c in items],float)
            origin=pts.mean(axis=0)
            _, _, vt=np.linalg.svd(pts-origin)
            axis=vt[0]
            if abs(axis[0])<abs(axis[1])*.35:
                if axis[1]<0:axis=-axis
            elif axis[0]<0:
                axis=-axis
            row=[items[i] for i in np.argsort((pts-origin)@axis)]
        else:
            row=list(items)
        good=[c for c in row if not c['shape']]
        if len(good)!=5 or len(row)!=5:
            # Compare all possible assignments. Never fill a missing slot
            # by shifting later coins one place to the left.
            options=[]
            other=sorted((c for c in groups['B' if side=='A' else 'A'] if not c['shape']),key=lambda c:c['x'])
            reference=None
            if double and len(other)==5:
                peer=np.asarray([c['d'] for c in other])/FLATS
                if max(abs(peer/np.median(peer)-1))<=.095:
                    reference=np.median(peer)
            if 0<len(good)<5:
                for indices in combinations(range(5),len(good)):
                    scales=np.array([c['d']/FLATS[i] for c,i in zip(good,indices)])
                    ref=5 if marked else (reference or np.median(scales))
                    if max(abs(scales/ref-1))<=.095 and (len(good)<3 or reference or marked or
                            max(abs(scales/ref-1))<=.05):
                        options.append(indices)
            missing=set(range(5))
            for indices in options:
                missing.difference_update(indices)
            for j,c in enumerate(good):
                possible={indices[j] for indices in options}
                if len(possible)==1:
                    c['original']['value']=VALUES[possible.pop()]
            if missing and (options or not good):
                detail='Проверьте места '+', '.join(f'{i+1} ({VALUES[i]} НК)' for i in sorted(missing))+'.'
            elif len(row)>5:
                detail='Уберите лишние предметы.'
            else:
                detail='Сверьте места с «?» и порядок 1, 2, 5, 10, 20.'
            errors.append(prefix+f'Целых монет {len(good)} из 5. '+detail)
            continue
        try:
            if good[0]['d']>good[-1]['d'] and layout:
                raise ValueError('Начните с 1 слева, завершите 20 справа.')
            samples[side]=calibrate(good,bool(marked))
            for c in good:
                c['original']['value']=c['value']
        except ValueError as exc:
            errors.append(prefix+str(exc))
    if errors:
        raise ValueError(' '.join(errors))
    sizes=samples['A'] if 'A' in samples else profile['sizes']
    if 'B' in samples:
        ratios=np.asarray(samples['B'])/sizes
        if max(abs(ratios-1))>(.085 if double else .17):
            raise ValueError('У рядов разный масштаб. Выровняйте камеру или включите четыре метки.')
        back=samples['B']
    else:
        # A bright rim adds a roughly constant number of pixels at each
        # diameter. Taking max(d/flat) magnifies that bias on small sensors.
        # Only subtract an offset if the whole row supports an affine fit.
        scale=np.median(sizes/FLATS)
        slope,offset=np.polyfit(FLATS,sizes,1)
        residual=max(abs(np.asarray(sizes)-(slope*FLATS+offset)))
        if 0<offset<7 and residual<1.8 and abs(slope/scale-1)<.075:
            scale=slope
        back=(FLATS*scale).round(2).tolist()
    return dict(resolution=resolution,sizes=sizes,marks=marked,back=back,learned='B' in samples)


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


def field_polygon(zone,w,h):
    p=zone.get('points')
    if (zone.get('v')!=2 or not isinstance(p,list) or len(p)!=4 or
            any(not isinstance(pt,list) or len(pt)!=2 or
                any(type(x) not in (int,float) or not 0<=x<=100 for x in pt) for pt in p)):
        raise ValueError('Укажите четыре угла поля.')
    a=np.array(p,dtype=float)
    u=np.roll(a,-1,axis=0)-a
    v=np.roll(u,-1,axis=0)
    turns=u[:,0]*v[:,1]-u[:,1]*v[:,0]
    poly=np.rint(a*[w,h]/100).astype(np.int32)
    if (not (np.all(turns>=10) or np.all(turns<=-10)) or
            abs(turns[0]+turns[2])<200 or not cv.isContourConvex(poly)):
        raise ValueError('Слишком маленькое поле или неверный порядок углов.')
    return poly


def detect(frame, mode='scan', profile=None, markers=False, zone=None, layout=None, trace=None, handheld=False):
    h,w = frame.shape[:2]
    field, inv, marks = plane(frame) if markers else (frame, None, None)
    if markers and marks is None:
        raise ValueError('Не видны четыре синие метки. Освободите углы поля.')
    if profile and ((sorted(profile['resolution'])!=[min(w,h),max(w,h)] and not (markers and handheld)) or bool(profile['marks'])!=markers):
        raise ValueError('Поле или разрешение изменилось. Повторите настройку.')
    if profile and markers and not handheld and np.max(np.linalg.norm(np.array(profile['marks'])-marks,axis=1)) > .045*min(w,h):
        raise ValueError('Камера сдвинулась. Верните её на место или повторите настройку.')
    # Insets on a marked sheet belong to the rectified plane. Detect the four
    # anchors on the full photo, then restrict segmentation to the selected pixels.
    polygon=None
    if isinstance(zone,dict):
        polygon=field_polygon(zone,field.shape[1],field.shape[0])
        # As for legacy margins, calibration on a marked plate uses all
        # four anchors and the full calibration rows.
        if markers and mode=='calibrate':
            polygon=None
    elif zone and (not markers or mode != 'calibrate'):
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
    if trace is not None:
        trace.update(marks=marks,inverse=inv.tolist() if inv is not None else None)
    coins = measure(field, inv, max(16, minimum),profile,trace,polygon)
    if mode=='empty':
        zone_g=field[::7,::7,1]
        if polygon is not None:
            roi=cv.fillConvexPoly(np.zeros(field.shape[:2],np.uint8),polygon,255)
            zone_g=zone_g[roi[::7,::7]>0]
        lo,hi=np.percentile(zone_g,[10,90])
        reason='Уберите предметы и проверьте границы зоны.' if coins else (
            'Низкая яркость. Добавьте свет для тёмных сторон.' if lo<60 else (
            'Блики или резкие тени. Выровняйте свет.' if hi-lo>76 or hi>249 else
            'Зона свободна. Освещение ровное.'))
        return dict(note=reason, objects=len(coins), range=[round(lo),round(hi)])
    if mode=='calibrate':
        try:
            profile=prepare_rows(coins,inv,marks,profile,layout,[w,h])
        except ValueError as exc:
            if not layout:
                raise
            return dict(coins=coins,marks=marks,profile=None,calibrationError=str(exc))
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
    if trace is not None:trace['coins']=coins
    return dict(coins=coins, profile=profile, marks=marks, note=note, level=level)
