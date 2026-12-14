"""Single-frame coin detector. Geometry is measured on a rectified image."""
import base64
from collections import OrderedDict
from math import sqrt, pi
from functools import lru_cache
import threading
import zlib

import cv2 as cv
import numpy as np

VALUES = [1, 2, 5, 10, 20]
FLATS = np.array([20, 25, 30, 40, 50], float)
AREA = 2 * (sqrt(2) - 1)   # area of a regular octagon / across-flats distance squared
cv.setNumThreads(3)

_GLYPH_SIZE = 36
_GLYPH_PAD = 5
_GLYPH_RAD = 0.405
_GLYPH_CROP = 0.46
_GLYPH_Y, _GLYPH_X = np.ogrid[:_GLYPH_SIZE, :_GLYPH_SIZE]
_GLYPH_CENTER = (_GLYPH_SIZE - 1) / 2.0
_GLYPH_DISK = ((_GLYPH_X - _GLYPH_CENTER) ** 2 + (_GLYPH_Y - _GLYPH_CENTER) ** 2) <= (
    (_GLYPH_RAD / _GLYPH_CROP) * (_GLYPH_SIZE / 2.0)
) ** 2
_GLYPH_DISK_COUNT = int(_GLYPH_DISK.sum())
_GLYPH_CLOSE = cv.getStructuringElement(cv.MORPH_ELLIPSE, (7, 7))
_GLYPH_ERODE = cv.getStructuringElement(cv.MORPH_ELLIPSE, (3, 3))
_GLYPH_DIL = np.ones((3, 3), np.float32)
_GLYPH_ZERO_PAIRS = {1: 10, 2: 20}
_GLYPH_SHIFTS = ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1))
_GLYPH_CACHE = OrderedDict()
_GLYPH_LOCK = threading.Lock()


def _extract_face(gray, cx, cy, d, contour):
    """Extract a scale/contrast-normalized face engraving patch inside contour."""
    r_crop = d * _GLYPH_CROP
    full = _GLYPH_SIZE + 2 * _GLYPH_PAD
    if r_crop <= 0:
        return None
    scale = full / (2.0 * r_crop)
    warp = np.float32([[scale, 0, full / 2.0 - scale * cx],
                       [0, scale, full / 2.0 - scale * cy]])
    patch = cv.warpAffine(gray, warp, (full, full),
                          flags=cv.INTER_AREA if scale < 1 else cv.INTER_LINEAR,
                          borderMode=cv.BORDER_REPLICATE)
    x0 = max(0, int(np.floor(cx - d * 0.6)))
    y0 = max(0, int(np.floor(cy - d * 0.6)))
    x1 = min(gray.shape[1], int(np.ceil(cx + d * 0.6)))
    y1 = min(gray.shape[0], int(np.ceil(cy + d * 0.6)))
    if x1 <= x0 or y1 <= y0:
        return None
    sub_mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv.drawContours(sub_mask, [contour - np.int32([x0, y0])], 0, 255, -1)
    warp_mask = np.float32([[scale, 0, full / 2.0 - scale * (cx - x0)],
                            [0, scale, full / 2.0 - scale * (cy - y0)]])
    mask = cv.warpAffine(sub_mask, warp_mask, (full, full), flags=cv.INTER_NEAREST)
    mask = cv.erode(mask, _GLYPH_ERODE)
    imask = (mask[_GLYPH_PAD:-_GLYPH_PAD, _GLYPH_PAD:-_GLYPH_PAD] > 128) & _GLYPH_DISK
    if cv.countNonZero(imask.astype(np.uint8)) < 120:
        return None
    bg = cv.morphologyEx(patch, cv.MORPH_CLOSE, _GLYPH_CLOSE)
    diff = np.maximum(0.0, bg.astype(np.float32) - patch.astype(np.float32))
    raw_vals = diff[_GLYPH_PAD:-_GLYPH_PAD, _GLYPH_PAD:-_GLYPH_PAD][imask]
    raw40, raw96 = np.percentile(raw_vals, [40, 96])
    if float(raw96 - raw40) < 10.0:
        return None
    rel = diff / (bg.astype(np.float32) + 28.0)
    inner = rel[_GLYPH_PAD:-_GLYPH_PAD, _GLYPH_PAD:-_GLYPH_PAD]
    vals = inner[imask]
    p40, p82, p96 = np.percentile(vals, [40, 82, 96])
    strength = float(p96 - p40)
    if strength < 0.065:
        return None
    floor = float(p40 + max(0.02, strength * 0.14))
    stroke_mid = float(max(0.04, (p82 - floor) * 0.85))
    clean = np.tanh(np.maximum(np.float32(0.0), inner - np.float32(floor)) / np.float32(stroke_mid)).astype(np.float32)
    clean[~imask] = 0.0
    clean = cv.GaussianBlur(clean, (3, 3), 0.72)
    clean[~imask] = 0.0
    fg = float(np.mean(clean[imask] > 0.25))
    if fg < 0.035 or fg > 0.58:
        return None
    return clean


def _encode_glyph(face):
    q = np.clip(np.rint(face * 255.0), 0, 255).astype(np.uint8)
    return base64.b64encode(zlib.compress(q[_GLYPH_DISK].tobytes(), 9)).decode('ascii')


def _decode_glyph(token):
    raw = zlib.decompress(base64.b64decode(token))
    if len(raw) != _GLYPH_DISK_COUNT:
        raise ValueError('Invalid glyph template length')
    img = np.zeros((_GLYPH_SIZE, _GLYPH_SIZE), np.float32)
    img[_GLYPH_DISK] = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 255.0
    return img


def _shift_view(padded, dx, dy):
    y = 2 - dy
    x = 2 - dx
    return padded[y:y + _GLYPH_SIZE, x:x + _GLYPH_SIZE]


def _glyph_vectors(views):
    """Normalize a batch of shifted templates; skip only the same zero-energy views."""
    vectors = np.ascontiguousarray(np.asarray(views)[:, _GLYPH_DISK], dtype=np.float32)
    vectors -= vectors.mean(axis=1, keepdims=True)
    norms = np.sqrt(np.einsum('ij,ij->i', vectors, vectors))
    valid = np.flatnonzero(norms > 1e-6)
    return vectors[valid] / norms[valid, None], valid


def _glyph_bank(glyphs):
    if not isinstance(glyphs, dict):
        return None
    key = tuple(sorted((str(k), v) for k, v in glyphs.items() if isinstance(v, str)))
    if len(key) < 2:
        return None
    with _GLYPH_LOCK:
        cached = _GLYPH_CACHE.get(key)
        if cached is not None:
            _GLYPH_CACHE.move_to_end(key)
            return cached
    mats, slices = [], []
    offset = 0
    for k, token in key:
        try:
            v = int(k)
            if v not in VALUES:
                continue
            tpl = _decode_glyph(token)
        except Exception:
            continue
        views, meta = [], []
        for ang in range(0, 360, 10):
            M = cv.getRotationMatrix2D((_GLYPH_CENTER, _GLYPH_CENTER), ang, 1.0)
            rot = cv.warpAffine(tpl, M, (_GLYPH_SIZE, _GLYPH_SIZE), flags=cv.INTER_LINEAR, borderValue=0.0)
            padded = cv.copyMakeBorder(rot, 2, 2, 2, 2, cv.BORDER_CONSTANT, value=0.0)
            for dx, dy in _GLYPH_SHIFTS:
                views.append(_shift_view(padded, dx, dy))
                meta.append((ang, dx, dy))
        vecs, valid = _glyph_vectors(views)
        if len(vecs):
            mats.append(vecs)
            slices.append((v, offset, offset + len(vecs), [meta[i] for i in valid], tpl))
            offset += len(vecs)
    bank = (np.vstack(mats), slices, {s[0] for s in slices}) if len(slices) >= 2 else None
    with _GLYPH_LOCK:
        _GLYPH_CACHE[key] = bank
        if len(_GLYPH_CACHE) > 4:
            _GLYPH_CACHE.popitem(last=False)
    return bank


# Only cache calibration-derived views. The bounded caches (~18 MB total)
# never hold a camera patch or a recognition result, even for the same pose.
@lru_cache(maxsize=96)
def _rotation_candidates(tpl_bytes, base_ang, bdx, bdy):
    tpl = np.frombuffer(tpl_bytes, np.float32).reshape(_GLYPH_SIZE, _GLYPH_SIZE)
    views, shifts = [], []
    for da in (-4, 0, 4):
        ang = (base_ang + da) % 360
        M = cv.getRotationMatrix2D((_GLYPH_CENTER, _GLYPH_CENTER), ang, 1.0)
        rot = cv.warpAffine(tpl, M, (_GLYPH_SIZE, _GLYPH_SIZE), flags=cv.INTER_LINEAR, borderValue=0.0)
        padded = cv.copyMakeBorder(rot, 2, 2, 2, 2, cv.BORDER_CONSTANT, value=0.0)
        for dx in range(max(-2, bdx - 1), min(2, bdx + 1) + 1):
            for dy in range(max(-2, bdy - 1), min(2, bdy + 1) + 1):
                views.append(_shift_view(padded, dx, dy))
                shifts.append((ang, dx, dy))
    vectors, valid = _glyph_vectors(views)
    return vectors, valid, views, shifts


@lru_cache(maxsize=256)
def _scaled_template(tpl_bytes, angle, scale):
    tpl = np.frombuffer(tpl_bytes, np.float32).reshape(_GLYPH_SIZE, _GLYPH_SIZE)
    matrix = cv.getRotationMatrix2D((_GLYPH_CENTER, _GLYPH_CENTER), angle, scale)
    rot = cv.warpAffine(tpl, matrix, (_GLYPH_SIZE, _GLYPH_SIZE), flags=cv.INTER_LINEAR, borderValue=0.0)
    return cv.copyMakeBorder(rot, 2, 2, 2, 2, cv.BORDER_CONSTANT, value=0.0)


@lru_cache(maxsize=512)
def _scale_candidate(tpl_bytes, angle, scale, dx, dy):
    view = _shift_view(_scaled_template(tpl_bytes, angle, scale), dx, dy)
    vec = view[_GLYPH_DISK]
    vec -= vec.mean()
    norm = float(np.linalg.norm(vec))
    return (view, vec, norm)


def _refine_glyph(tpl, qnorm, base_ang, bdx, bdy):
    key = tpl.tobytes()
    vectors, valid, views, shifts = _rotation_candidates(key, base_ang, bdx, bdy)
    if not len(valid):
        return (-1.0, base_ang, bdx, bdy, np.zeros_like(tpl))
    scores = np.einsum('ij,j->i', vectors, qnorm)
    winner = int(scores.argmax())
    i = valid[winner]
    best = (float(scores[winner]), *shifts[i], views[i])
    # Refine modest radial contour scale variance (+-8%) around the locked orientation.
    best_ang = best[1]
    for sc in (0.92, 1.09):
        for dx in (best[2], 0) if best[2] else (0,):
            for dy in (best[3], 0) if best[3] else (0,):
                s, vec, n = _scale_candidate(key, best_ang, sc, dx, dy)
                if n > 1e-6:
                    corr = float(np.dot(vec, qnorm) / n)
                    if corr > best[0]:
                        best = (corr, best_ang, dx, dy, s.copy())
    return best


def _iou_glyph(t_img, q_img):
    t = t_img[_GLYPH_DISK]
    q = q_img[_GLYPH_DISK]
    inter = float(np.minimum(t, q).sum())
    prec = inter / (float(q.sum()) + 1e-6)
    rec = inter / (float(t.sum()) + 1e-6)
    return 2 * prec * rec / (prec + rec + 1e-6)


def _match_glyphs(coins, glyphs):
    """Verify intact coin faces against calibration engraving templates."""
    bank = _glyph_bank(glyphs)
    if bank is None:
        return
    mat_all, slices, available = bank
    qnorms, targets = [], []
    for c in coins:
        face = c.get('_face')
        if face is None or c['shape']:
            continue
        qv = face[_GLYPH_DISK].astype(np.float32)
        qv = qv - qv.mean()
        qn = float(np.linalg.norm(qv))
        if qn < 1e-6:
            continue
        qnorms.append(qv / qn)
        targets.append((c, face))
    if not targets:
        return
    Q = np.asarray(qnorms, np.float32)
    # Avoid starting a second BLAS thread pool for a small matrix on every scan.
    C = cv.gemm(mat_all, Q, 1, None, 0, flags=cv.GEMM_2_T)
    for col, (c, query) in enumerate(targets):
        qnorm = Q[col]
        scores_vec = C[:, col]
        coarse = []
        for v, s0, s1, meta, tpl in slices:
            sub = scores_vec[s0:s1]
            bi = int(np.argmax(sub))
            coarse.append((float(sub[bi]), v, meta[bi], tpl))
        coarse.sort(reverse=True)
        need_refine = {x[1] for x in coarse[:3]}
        pair0 = _GLYPH_ZERO_PAIRS.get(coarse[0][1])
        if pair0 in available:
            need_refine.add(pair0)
        scores, aligned, corrs_best, f1s = {}, {}, {}, {}
        for cc, v, (ang, dx, dy), tpl in coarse:
            if v in need_refine:
                cb, _, _, _, r_img = _refine_glyph(tpl, qnorm, ang, dx, dy)
                f1 = _iou_glyph(r_img, query)
                scores[v] = 0.72 * cb + 0.28 * f1
                aligned[v] = r_img
                corrs_best[v] = cb
                f1s[v] = f1
            else:
                scores[v] = 0.72 * cc
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        v1, s1 = ranked[0]
        v2, s2 = ranked[1]
        gap = s1 - s2
        corr1 = corrs_best.get(v1, s1 / 0.72)
        f1_1 = f1s.get(v1, 0.0)
        # Protect 1/10 and 2/20 when a 0 is partially obscured or faint.
        zero_blocked = False
        pair = _GLYPH_ZERO_PAIRS.get(v1)
        if pair in aligned and scores.get(pair, 0.0) >= 0.52:
            dil1 = cv.dilate(aligned[v1], _GLYPH_DIL)
            unexplained = np.maximum(0.0, query - dil1)
            extra = (aligned[pair] - dil1 > 0.22) & _GLYPH_DISK
            if np.any(extra) and (
                float(np.mean(unexplained[extra])) > 0.11
                or float(np.percentile(unexplained[extra], 90)) > 0.35
            ):
                zero_blocked = True
        val = c['value']
        if val is None:
            if len(available) >= 3 and not zero_blocked and s1 >= 0.72 and corr1 >= 0.76 and f1_1 >= 0.66 and gap >= 0.045:
                c['digitHint'] = v1
                c['digitCheck'] = 'hint'
        elif v1 == val:
            if not zero_blocked and s1 >= 0.70 and gap >= 0.035:
                c['digitCheck'] = 'match'
                c['digit'] = v1
        elif val in available:
            is_zero_pair = {v1, val} in ({1, 10}, {2, 20})
            min_s = 0.82 if is_zero_pair else 0.76
            min_gap = 0.09 if is_zero_pair else 0.06
            if not zero_blocked and s1 >= min_s and corr1 >= 0.80 and f1_1 >= 0.72 and gap >= min_gap:
                c['digitHint'] = v1
                c['digitCheck'] = 'mismatch'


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


def masks(frame, trace=None, suppress_seam=False):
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
        reduced=None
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
        if suppress_seam and min(g.shape)>=16:
            # Keep the 50% chroma edge on distant/upscaled AprilTag frames so JPEG halos do not inflate small coins.
            if reduced is None:
                reduced=cv.resize(warmth,None,fx=.125,fy=.125,interpolation=cv.INTER_AREA)
            w_peak=cv.resize(cv.dilate(reduced,np.ones((7,7),np.uint8)),(g.shape[1],g.shape[0]))
            # A uint8 peak has just 256 possible thresholds. For integer warmth,
            # comparison with floor(threshold) is exact and avoids two full float images.
            lut=np.maximum(base+10.0,base+(np.arange(256,dtype=np.float32)-base)*.45).astype(np.uint8)
            light=cv.bitwise_and(light,cv.compare(warmth,cv.LUT(w_peak,lut),cv.CMP_GT))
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
    seam_kernel=cv.getStructuringElement(cv.MORPH_ELLIPSE,(15,15)) if suppress_seam else None
    for side,raw in [('A',light),('B',dark)]:
        mask=cv.medianBlur(raw,5)
        mask=cv.morphologyEx(mask,cv.MORPH_OPEN,kernel)
        if side=='B' and seam_kernel is not None:
            # Break narrow dark sheet seams without excluding the central strip.
            mask=cv.morphologyEx(mask,cv.MORPH_OPEN,seam_kernel)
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


def segment(frame,minimum,profile,trace=None,roi=None,suppress_seam=False):
    for side,mask in masks(frame,trace,suppress_seam=suppress_seam):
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
def measure(frame, inverse=None, minimum=24,profile=None,trace=None,polygon=None,need_faces=False,roi_mask=None,suppress_seam=False,exclude_mask=None,keep_rect_xy=False,mat_region=None):
    h, w = frame.shape[:2]
    raw_field = frame
    result = []
    roi=None
    dist_in=None
    if mat_region is not None:
        roi,dist_in=mat_region
    else:
        roi=roi_mask
        if exclude_mask is not None:
            keep=cv.bitwise_not(exclude_mask)
            roi=keep if roi is None else cv.bitwise_and(roi,keep)
        if roi_mask is not None:
            dist_in=cv.distanceTransform(roi,cv.DIST_L2,5)
        if polygon is not None:
            poly_roi=cv.fillConvexPoly(np.zeros((h,w),np.uint8),polygon,255)
            roi=poly_roi if roi is None else cv.bitwise_and(roi,poly_roi)
    if roi is not None:
        # Outside colours must not set the exposure or chroma of the field.
        sample=frame[::5,::5][roi[::5,::5]>0]
        if not sample.size:
            raise ValueError('Поле слишком мало.')
        background=tuple(map(int,np.median(sample,axis=0)))
        frame=np.empty_like(raw_field)
        cv.rectangle(frame,(0,0),(w-1,h-1),background,-1)
        cv.copyTo(raw_field,roi,frame)
    for side, contours in segment(frame,minimum,profile,trace,roi,suppress_seam=suppress_seam):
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
            roi_edge_dist=None
            if dist_in is not None:
                hx=np.clip(hull[:,0,0],0,w-1)
                hy=np.clip(hull[:,0,1],0,h-1)
                roi_edge_dist=float(dist_in[hy,hx].min())
                border=min(border,roi_edge_dist)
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
            elif dist_in is None and inverse is not None and (x < 32 or y < 32 or x+bw > w-32 or y+bh > h-32):
                reason = 'У границы поля'
            if partial and reason in ('','Форма или наложение'):
                reason='Не видна граница. Раздвиньте монеты.'
            if polygon is not None and any(
                    cv.pointPolygonTest(polygon,(int(px),int(py)),True)<=max(2,.04*size)
                    for px,py in hull[:,0]):
                reason='У границы поля'
            if roi is not None:
                cx_i=int(np.clip(round(float(box[0])),0,w-1))
                cy_i=int(np.clip(round(float(box[1])),0,h-1))
                if roi[cy_i,cx_i]==0 or (exclude_mask is not None and exclude_mask[cy_i,cx_i]>0):
                    skip('outside_roi')
                    continue
                bx0,by0,bw0,bh0=cv.boundingRect(contour)
                bx1,by1=min(w,bx0+bw0),min(h,by0+bh0)
                if bx1>bx0 and by1>by0:
                    cm=np.zeros((by1-by0,bx1-bx0),np.uint8)
                    cv.drawContours(cm,[contour-np.int32([bx0,by0])],0,255,-1)
                    total_px=cv.countNonZero(cm)
                    if total_px>0:
                        in_roi=cv.countNonZero(cv.bitwise_and(cm,roi[by0:by1,bx0:bx1]))
                        if in_roi/total_px<.60:
                            skip('outside_roi')
                            continue
                        if exclude_mask is not None:
                            in_ex=cv.countNonZero(cv.bitwise_and(cm,exclude_mask[by0:by1,bx0:bx1]))
                            if in_ex/total_px>.05:
                                skip('tag_excluded')
                                continue
            if roi_edge_dist is not None and roi_edge_dist<=max(2.5,.04*size):
                reason='У границы поля'
            poly = cv.approxPolyDP(contour, max(1, size*.012), True).astype('float32')
            center = np.float32([[box]])
            fx, fy = float(box[0]), float(box[1])
            if inverse is not None:
                center = cv.perspectiveTransform(center, inverse)
                poly = cv.perspectiveTransform(poly, inverse)
            item = dict(x=round(float(center[0,0,0])), y=round(float(center[0,0,1])),
                d=round(size,2), side=side, shape=reason, value=None,
                points=poly[:,0,:].round().astype(int).tolist(), _fx=fx, _fy=fy)
            if need_faces and not reason:
                item['_geom'] = (fx, fy, size, contour)
            result.append(item)
    # Both edges of a laser-etched rim may form full contours. Keep the
    # outer one, including its "cut off" state when it meets the frame.
    unique = []
    for c in sorted(result, key=lambda z: (z['shape']=='Форма или наложение', -z['d'])):
        if any(abs(c['_fx']-k['_fx'])+abs(c['_fy']-k['_fy']) < k['d']*.19
               and c['d'] > k['d']*.58 for k in unique):
            if trace is not None:trace['filtered'].append([c['x'],c['y'],'duplicate'])
            continue
        unique.append(c)
    if need_faces and any('_geom' in c for c in unique):
        gray_field = cv.cvtColor(raw_field, cv.COLOR_BGR2GRAY)
        for c in unique:
            geom = c.pop('_geom', None)
            if geom is not None:
                c['_face'] = _extract_face(gray_field, *geom)
    else:
        for c in unique:
            c.pop('_geom', None)
    if not keep_rect_xy:
        for c in unique:
            c.pop('_fx', None)
            c.pop('_fy', None)
    return sorted(unique, key=lambda c: c['x'])


def calibrate(coins, marked, expected_scale=None, scale_error=None, scale_tol=.085, free_order=False):
    row = [c for c in coins if not c['shape']]
    message = 'Положите в ряд по одной монете каждого номинала с промежутками.'
    if len(row)!=5:
        raise ValueError(f'Целых монет в ряду — {len(row)}. '+message)
    if free_order:
        row.sort(key=lambda c: c['d'])
    elif row[0]['d'] > row[-1]['d']:
        row.reverse()
    sizes = np.array([c['d'] for c in row])
    scales = sizes/FLATS
    scale = np.median(scales)
    if np.max(abs(scales/scale-1))>.095 or np.min(np.diff(sizes)/sizes[:-1]) < .12:
        raise ValueError('Проверьте порядок 1, 2, 5, 10, 20 и наклон камеры.')
    if not free_order:
        pts = np.array([[c['x'], c['y']] for c in row], float)
        origin = pts.mean(axis=0)
        _, _, vt = np.linalg.svd(pts - origin)
        if np.ptp((pts - origin) @ vt[1]) > sizes[-1]*.84:
            raise ValueError('Выровняйте ряд по линии.')
    if sizes[0] < 36:
        raise ValueError('Приблизьте камеру. Мелкая монета должна быть шире 36 пикселей.')
    target_scale = expected_scale if expected_scale is not None else (5.0 if marked else None)
    if target_scale is not None and abs(scale/target_scale-1) > scale_tol:
        raise ValueError(scale_error or 'Проверьте расстояние между метками — 260 × 170 мм по центрам.')
    for c, v in zip(row, VALUES):
        c['value'] = v
    return sizes.tolist()


def prepare_rows(coins, inverse, marked, profile, layout, resolution, expected_scale=None, scale_error=None, scale_tol=.085, free_order=False):
    """Order on the rectified plane. Labels are tentative until all rows pass."""
    from itertools import combinations
    if layout not in (None,'light','dark','single','double'):
        raise ValueError('Выберите светлую или чёрную сторону.')
    double=layout=='double'
    points=np.float32([[[c['x'],c['y']]] for c in coins])
    if inverse is not None and coins:
        points=cv.perspectiveTransform(points,np.linalg.inv(inverse))
    groups={'A':[],'B':[]}
    for c,point in zip(coins,points):
        groups[c['side']].append(dict(c,x=float(point[0,0]),y=float(point[0,1]),original=c))
    if layout=='light':
        sides='A'
    elif layout=='dark':
        sides='B'
    else:
        sides='AB' if double else ('B' if groups['B'] and not groups['A'] else 'A')
    errors=[]
    samples={}
    if layout=='light' and groups['B']:
        errors.append('Для калибровки светлой стороны положите монеты лицевой (светлой) стороной вверх.')
    elif layout=='dark' and groups['A']:
        errors.append('Для калибровки чёрной стороны положите монеты тёмной стороной вверх.')
    elif layout in (None,'single') and groups['A'] and groups['B']:
        errors.append('В одном ряду нужны одинаковые стороны. Выберите «Светлая сторона» или «Чёрная сторона».')
    if layout in (None,'single') and sides=='B' and not profile:
        errors.append('Сначала сохраните светлый ряд.')
    if double and groups['A'] and groups['B']:
        if max(c['y'] for c in groups['A'])>=min(c['y'] for c in groups['B']):
            errors.append('Разделите ряды. Светлые сверху, тёмные снизу.')
    for side in sides:
        name=('Верхний' if side=='A' else 'Нижний') if double else ('Светлая сторона' if side=='A' else 'Чёрная сторона')
        prefix=name+'. '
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
                    ref=(reference or np.median(scales)) if free_order else (expected_scale if expected_scale is not None else (5 if marked else (reference or np.median(scales))))
                    if max(abs(scales/ref-1))<=.095 and (len(good)<3 or reference or marked or expected_scale is not None or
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
            if not free_order and good[0]['d']>good[-1]['d'] and layout:
                raise ValueError('Начните с 1 слева, завершите 20 справа.')
            samples[side]=calibrate(good,bool(marked),expected_scale=expected_scale,scale_error=scale_error,scale_tol=scale_tol,free_order=free_order)
            for c in good:
                c['original']['value']=c['value']
        except ValueError as exc:
            errors.append(prefix+str(exc))
    if errors:
        raise ValueError(' '.join(errors))
    sizes=samples['A'] if 'A' in samples else (profile['sizes'] if profile else samples['B'])
    learned='B' in samples
    if 'B' in samples:
        if 'A' in samples or profile:
            ratios=np.asarray(samples['B'])/sizes
            if max(abs(ratios-1))>(.085 if double else .17):
                raise ValueError('У рядов разный масштаб. Выровняйте камеру или включите четыре метки.')
        back=samples['B']
    elif profile and profile.get('learned') and profile.get('back') and max(abs(np.asarray(profile['back'])/sizes-1))<=.17:
        back=profile['back']
        learned=True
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
    return dict(resolution=resolution,sizes=sizes,marks=marked,back=back,learned=learned)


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


def _encode_rectified(field):
    ok, buf = cv.imencode('.jpg', field, [int(cv.IMWRITE_JPEG_QUALITY), 84])
    if not ok:
        raise ValueError('Не удалось подготовить выровненный кадр.')
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode('ascii')


def detect(frame, mode='scan', profile=None, markers=False, zone=None, layout=None, trace=None, handheld=False, handheld_mat=False, april_tag=False):
    h,w = frame.shape[:2]
    mat_info = None
    roi_mask = None
    exclude_mask = None
    wide_mat_id = None
    cached_region = None
    expected_scale = None
    scale_error = None
    scale_tol = .085
    free_order = False
    use_april = bool(april_tag or handheld_mat)
    if use_april:
        if markers:
            raise ValueError('Выключите выравнивание по синим меткам при использовании AprilTag.')
        from handheld_mat import rectify_apriltag_plane, mat_region, PROFILE_VERSION, SPEC_VERSION, PX_PER_MM
        field, h_inv, mat_info, roi_mask, exclude_mask = rectify_apriltag_plane(frame, strict_wide=bool(handheld_mat and not april_tag))
        wide_mat_id = mat_info['id']
        cached_region = mat_region(wide_mat_id)
        inv = h_inv if april_tag else None
        marks = None
        expected_scale = PX_PER_MM
        scale_tol = .70 if april_tag else .085
        free_order = bool(april_tag)
        scale_error = 'Проверьте масштаб печати 100 % (контрольная риска должна быть 50 мм).'
        if profile:
            if (profile.get('kind') not in ('apriltag', 'handheld-mat') or profile.get('v') != PROFILE_VERSION or
                    profile.get('spec') != SPEC_VERSION or
                    abs(float(profile.get('pxPerMm', 0)) - PX_PER_MM) > 1e-6 or
                    len(profile.get('sizes') or []) != 5 or len(profile.get('back') or []) != 5):
                raise ValueError('Профиль калибровки AprilTag устарел. Снимите калибровочный ряд заново.')
    else:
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
    if use_april:
        pass
    elif isinstance(zone,dict):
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
    if use_april:
        minimum = profile['sizes'][0]*.47 if profile else max(16.0, 20.0*expected_scale*.38)
    else:
        minimum = profile['sizes'][0]*.47 if profile else min(field.shape[:2])*.036
    if trace is not None:
        trace.update(marks=marks,inverse=inv.tolist() if inv is not None else None,mat=mat_info)
    need_faces = mode == 'calibrate' or bool(profile and profile.get('glyphs'))
    coins = measure(field, inv, max(16, minimum), profile, trace, polygon, need_faces=need_faces,
                    roi_mask=roi_mask, suppress_seam=(use_april or wide_mat_id in ('a3_wide', 'a3_std')),
                    exclude_mask=exclude_mask, keep_rect_xy=True, mat_region=cached_region)
    if mode=='empty':
        for c in coins:
            c.pop('_face', None)
            c.pop('_fx', None)
            c.pop('_fy', None)
        zone_g=field[::7,::7,1]
        if roi_mask is not None:
            zone_g=zone_g[roi_mask[::7,::7]>0]
        elif polygon is not None:
            roi=cv.fillConvexPoly(np.zeros(field.shape[:2],np.uint8),polygon,255)
            zone_g=zone_g[roi[::7,::7]>0]
        lo,hi=np.percentile(zone_g,[10,90])
        reason='Уберите предметы и проверьте границы зоны.' if coins else (
            'Низкая яркость. Добавьте свет для тёмных сторон.' if lo<60 else (
            'Блики или резкие тени. Выровняйте свет.' if hi-lo>76 or hi>249 else
            'Зона свободна. Освещение ровное.'))
        out = dict(note=reason, objects=len(coins), range=[round(lo),round(hi)])
        if april_tag:
            out.update(mat=mat_info)
        elif handheld_mat:
            out.update(rectified=_encode_rectified(field), rectifiedSize=[field.shape[1], field.shape[0]], mat=mat_info)
        return out
    if mode=='calibrate':
        orig_profile = profile
        try:
            cal_profile=prepare_rows(coins,inv,marks,profile,layout,[w,h],expected_scale=expected_scale,
                                     scale_error=scale_error,scale_tol=scale_tol,free_order=free_order)
        except ValueError as exc:
            for c in coins:
                c.pop('_face', None)
                c.pop('_fx', None)
                c.pop('_fy', None)
            if not layout:
                raise
            out = dict(coins=coins,marks=marks,profile=None,calibrationError=str(exc))
            if april_tag:
                out.update(mat=mat_info)
            elif handheld_mat:
                out.update(rectified=_encode_rectified(field), rectifiedSize=[field.shape[1], field.shape[0]], mat=mat_info)
            return out
        if use_april:
            from handheld_mat import PROFILE_VERSION, SPEC_VERSION, PX_PER_MM
            profile = dict(
                v=PROFILE_VERSION,
                kind='apriltag' if april_tag else 'handheld-mat',
                spec=SPEC_VERSION,
                pxPerMm=PX_PER_MM,
                sizes=cal_profile['sizes'],
                back=cal_profile['back'],
                learned=cal_profile['learned'],
                mat=mat_info['id'],
            )
        else:
            profile = cal_profile
        glyphs = {}
        # Preserve prior side-A templates when adding a separate side-B calibration row.
        if orig_profile and orig_profile.get('glyphs') and profile.get('learned') and not any(c['side'] == 'A' for c in coins if not c['shape']):
            glyphs = dict(orig_profile['glyphs'])
        for c in sorted(coins, key=lambda z: (z['side'] != 'A', z['d'])):
            face = c.pop('_face', None)
            c.pop('_fx', None)
            c.pop('_fy', None)
            if face is not None and not c['shape'] and c['value'] in VALUES and str(c['value']) not in glyphs:
                glyphs[str(c['value'])] = _encode_glyph(face)
        if len(glyphs) >= 2:
            profile['glyphs'] = glyphs
    elif profile:
        classify(coins, profile)
        # Never combine a severely truncated region with a confident neighbour.
        if not markers:
            for i,a in enumerate(coins):
                for b in coins[:i]:
                    ax = a['_fx'] if use_april else a['x']
                    ay = a['_fy'] if use_april else a['y']
                    bx = b['_fx'] if use_april else b['x']
                    by = b['_fy'] if use_april else b['y']
                    if np.hypot(ax-bx, ay-by) < .385*(a['d']+b['d']):
                        for c in (a,b):
                            c.update(shape='Сильное перекрытие. Раздвиньте монеты.',value=None)
            if not use_april:
                local_twenty(coins, profile)
        if profile.get('glyphs'):
            _match_glyphs(coins, profile['glyphs'])
        for c in coins:
            c.pop('_face', None)
            c.pop('_fx', None)
            c.pop('_fy', None)
    else:
        for c in coins:
            c.pop('_face', None)
            c.pop('_fx', None)
            c.pop('_fy', None)
    if roi_mask is not None:
        level = float(np.median(field[::8, ::8, 1][roi_mask[::8, ::8] > 0]))
    else:
        level = float(np.median(field[::8, ::8, 1]))
    note = 'Очень тёмный фон. Проверьте обороты или подложите белый лист.' if level <= 75 else ''
    if any(c.get('localCheck') for c in coins):
        note = (note + ' Сверьте 20 с оранжевой меткой. Размер уточнён по соседним монетам.').strip()
    if any(c.get('digitCheck') == 'mismatch' for c in coins):
        note = (note + ' Сверьте монеты с оранжевой меткой: размер и цифра на монете расходятся.').strip()
    if trace is not None:trace['coins']=coins
    out = dict(coins=coins, profile=profile, marks=marks, note=note, level=level)
    if april_tag:
        out.update(mat=mat_info)
    elif handheld_mat:
        out.update(rectified=_encode_rectified(field), rectifiedSize=[field.shape[1], field.shape[0]], mat=mat_info)
    return out
