"""Synthetic fixtures only. Run --bench [--baseline /path/to/vision.py] for matching metrics."""
import argparse
import importlib.util
import json
from pathlib import Path
from time import perf_counter

import cv2 as cv
import numpy as np
import vision
from test_vision import synthetic, pay

V = vision.VALUES
D = dict(zip(V, vision.FLATS.astype(int) * 4))
profile = dict(resolution=[1280, 720], marks=None, sizes=list(map(int,D.values())),
               back=list(map(int,D.values())), learned=True)
row = [(x, 190, v, False) for x,v in zip([170,365,575,820,1090], V)]
rows = row + [(x,490,v,True) for x,_,v,_ in row]


def scene(objects, bg=240, pale=False, ramp=False, vertex=False):
    im = np.full((720,1280,3), bg, np.uint8)
    for x,y,v,b in objects:
        angle = np.arange(8)*np.pi/4 + (0 if vertex else np.pi/8)
        points = np.c_[np.cos(angle),np.sin(angle)] * D.get(v,v)/(2*np.cos(np.pi/8))
        color = (18,20,21) if b else (203,215,223) if pale else (133,184,216)
        cv.fillConvexPoly(im,np.int32(np.rint(points+[x,y])),color)
        cv.putText(im,str(v),(x-12,y+9),0,.6,(42,44,45) if b else (100,130,161),2)
    if ramp:
        im = np.clip(im.astype(float)*np.linspace(.78,1,1280)[None,:,None],0,255).astype('uint8')
    return cv.GaussianBlur(im,(5,5),1)


def dense(back=False,k=0):
    return [(185,350,1,back),(500,300,20,False),(700+k,300,20,False),
            (480,480+k,10,False),(720+k,480+k,10,False),
            (600,440+k,1,False),(600,520+k,1,False),
            (340,300,5,False),(860+k,300,5,False),(460,130,2,False),
            (760,140,1,False),(930,480,1,False)]


def marked_scene(objects):
    frame=scene([(x+55,y,v,b) for x,y,v,b in objects],bg=145,ramp=True)
    board=cv.resize(frame,(1600,900),interpolation=cv.INTER_LINEAR)
    src=np.float32([[150,25],[1450,25],[1450,875],[150,875]])
    for x,y in src.astype(int):
        cv.circle(board,(int(x),int(y)),16,(230,78,10),-1)
    dst=np.float32([[175,120],[1660,88],[1740,1000],[115,945]])
    return cv.warpPerspective(board,cv.getPerspectiveTransform(src,dst),(1920,1080))


def cases():
    for dark in [False,True]:
        objects=dense(dark)
        yield 'flip'+str(int(dark)),objects,scene(objects)
        yield 'flipMarked'+str(int(dark)),[(x+55,y,v,b) for x,y,v,b in objects],marked_scene(objects)
    for name,bg,pale in [('white',240,True),('dark',52,False),('gray',142,False)]:
        yield name,rows,scene(rows,bg,pale,True)
    for i,a in enumerate(V):
        for b in V[i:]:
            for gap in [0,1,2,3,-5]:
                for vertex in (True,False):
                    dx=round((D[a]+D[b])*.5/(np.cos(np.pi/8) if vertex else 1))+gap
                    objects=[(420,350,a,False),(420+dx,350,b,False)]
                    yield 'vertex' if vertex else 'flat',objects,scene(objects,vertex=vertex)


def benchmark(module, trace_dir=None):
    stats={}
    times=[]
    for name,objects,frame in cases():
        trace={} if trace_dir and name.startswith('flip') else None
        marked=name.startswith('flipMarked')
        if marked:
            values=(vision.FLATS*5).tolist()
            ref=dict(resolution=[1920,1080],sizes=values,back=values,marks=vision.plane(frame)[2])
            transform=cv.getPerspectiveTransform(np.float32([[120,20],[1160,20],[1160,700],[120,700]]),np.float32(ref['marks']))
            centers=cv.perspectiveTransform(np.float32([[[x,y]] for x,y,_,_ in objects]),transform)
            objects=[(xy[0,0],xy[0,1],v,b) for xy,(_,_,v,b) in zip(centers,objects)]
        else:
            ref=profile
        start=perf_counter()
        out=module.detect(frame,markers=marked,profile=ref,**({'trace':trace} if trace is not None else {}))
        times.append((perf_counter()-start)*1000)
        coins=out['coins'][:]
        if trace is not None:
            Path(trace_dir,name+'.json').write_text(json.dumps(trace,ensure_ascii=False,indent=2),encoding='utf8')
        s=stats.setdefault(name,[0]*7)
        s[0]+=len(objects)
        s[1]+=sum(c['value'] or 0 for c in coins)
        for c in coins:
            poly=np.int32(c['points'])
            s[3]+=sum(cv.pointPolygonTest(poly,(int(x),int(y)),False)>=0 for x,y,_,_ in objects)>1
        for x,y,v,b in objects:
            match=next((c for c in coins if np.hypot(c['x']-x,c['y']-y)<D[v]*.32),None)
            if not match:
                s[2]+=1
            else:
                coins.remove(match)
                if not match['value']:s[4]+=1
                elif match['value']!=v or match['side']!=('B' if b else 'A'):s[5]+=1
        s[6]+=len(coins)
    print('n, sum, unmatched, merged, matched-?, wrong, unmatched contours',stats)
    print('p50/p95 ms',np.round(np.percentile(times,[50,95]),2))


def test():
    for objects in [dense(),dense(True)]:
        cs=vision.detect(scene(objects),profile=profile)['coins']
        assert len(cs)==12 and sum(c['value'] or 0 for c in cs)==77,cs
        frame=marked_scene(objects)
        sizes=(vision.FLATS*5).tolist()
        ref=dict(resolution=[1920,1080],sizes=sizes,back=sizes,marks=vision.plane(frame)[2])
        cs=vision.detect(frame,profile=ref,markers=True)['coins']
        assert len(cs)==12 and sum(c['value'] or 0 for c in cs)==77,cs
    for v in V:
        for flip in [True,False]:
            for gap in [0,1,2,3,-4]:
                a=[(410,330,v,True),(410+D[v]+gap,330,v,flip)]
                cs=vision.detect(scene(a,145,ramp=True),profile=profile)['coins']
                assert len(cs)==2 and all(c['value']==v for c in cs),cs
    for bg,pale in [(240,True),(52,False),(145,False)]:
        image=scene(rows,bg,pale,True)
        both=vision.detect(image,'calibrate',layout='double')['profile']
        assert both and both['learned']
        quick=vision.detect(scene(row,bg,pale,True),'calibrate',layout='single')['profile']
        assert not quick['learned']
        later=vision.detect(scene(rows[5:],bg,pale,True),'calibrate',quick,layout='single')['profile']
        assert later==both
        for ref in [both,profile]:
            cs=vision.detect(image,profile=ref)['coins']
            assert sorted(c['value'] for c in cs)==sorted(V*2)
    from demo import images
    samples=images()
    for w in [1080,1280,1920]:
        def jpeg(i):
            im=cv.imdecode(np.frombuffer(samples[i],np.uint8),1)
            frame=cv.resize(im,(w,round(w*9/16)))
            return cv.imdecode(cv.imencode('.jpg',frame)[1],1)
        quick=vision.detect(jpeg(8),'calibrate')['profile']
        assert sorted(c['value'] for c in vision.detect(jpeg(2),profile=quick)['coins'])==sorted(V*2)
    for idx in range(10):
        result=vision.detect(scene(rows[:idx]+rows[idx+1:]),'calibrate',layout='double')
        assert not result['profile'] and f'({V[idx%5]} НК)' in result['calibrationError'],result
    for objects in [rows+[ (95,355,1,False) ],
                    [(x,720-y,v,b) for x,y,v,b in rows],
                    [(x,y,v,not b if v==5 else b) for x,y,v,b in rows]]:
        assert not vision.detect(scene(objects),'calibrate',layout='double')['profile']
    marked=vision.detect(synthetic(pay),'calibrate',markers=True,layout='double')
    assert marked['profile']['learned']
    uncertain=vision.detect(scene([(600,350,176,False)]),profile=profile)['coins']
    assert len(uncertain)==1 and uncertain[0]['reject']=='size' and not uncertain[0]['value']
    for obj in [[(17,300,10,False)],[(400,350,10,False),(485,350,10,False)]]:
        cs=vision.detect(scene(obj),profile=profile)['coins']
        assert cs and not any(c['value'] for c in cs)
    empty=scene([])
    cv.rectangle(empty,(200,200),(800,220),(94,155,190),-1)
    cv.ellipse(empty,(340,470),(180,42),0,0,360,(160,160,160),-1)
    assert not any(c['value'] for c in vision.detect(empty,profile=profile)['coins'])
    # Handheld rotation & tilt: 22 deg tilted calibration row + 24 deg perspective coins, plus portrait 4-marker plate.
    rot_m = cv.getRotationMatrix2D((640, 360), 22, 1.0)
    centered_row = [(x, 360, v, b) for x, _, v, b in row]
    tilted_row = cv.warpAffine(scene(centered_row, 240, True), rot_m, (1280, 720), borderValue=(240, 240, 240))
    tilted_prof = vision.detect(tilted_row, 'calibrate')['profile']
    assert tilted_prof and len(tilted_prof['sizes']) == 5
    tilted_pay = cv.warpAffine(scene(dense(), 240, True), cv.getRotationMatrix2D((640, 360), -18, 1.0), (1280, 720), borderValue=(240, 240, 240))
    tilted_coins = vision.detect(tilted_pay, profile=tilted_prof)['coins']
    assert sum(c['value'] or 0 for c in tilted_coins) == 77, tilted_coins
    # Mild perspective pitch (~18 deg around horizontal center axis, preserving median width).
    src_pts = np.float32([[0, 0], [1280, 0], [1280, 720], [0, 720]])
    dst_pts = np.float32([[30, 15], [1250, 15], [1310, 705], [-30, 705]])
    pitch_pay = cv.warpPerspective(scene(dense(), 240, True), cv.getPerspectiveTransform(src_pts, dst_pts), (1280, 720), borderValue=(240, 240, 240))
    pitch_coins = vision.detect(pitch_pay, profile=tilted_prof)['coins']
    assert sum(c['value'] or 0 for c in pitch_coins) == 77, pitch_coins
    # Portrait phone over horizontal 4-marker plate, plus moved handheld markers.
    m_base = vision.detect(synthetic(row, shift=0), 'calibrate', markers=True)['profile']
    m_port = cv.rotate(synthetic(pay, shift=120), cv.ROTATE_90_CLOCKWISE)
    m_res = vision.detect(m_port, profile=m_base, markers=True, handheld=True)['coins']
    assert sorted(c['value'] for c in m_res) == sorted(V * 2), m_res
    print('Rows, missing slots, sides, perspective, old profiles, contacts and ambiguous sizes OK')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--bench',action='store_true')
    parser.add_argument('--baseline')
    parser.add_argument('--trace-dir')
    args=parser.parse_args()
    if args.baseline:
        spec=importlib.util.spec_from_file_location('before',args.baseline)
        old=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        benchmark(old)
    if args.bench:benchmark(vision,args.trace_dir)
    test()
