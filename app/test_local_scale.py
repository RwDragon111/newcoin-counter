"""Independent unmarked tabletop views, in arbitrary camera coordinates."""
from vision import *
P=np.array([100,125,150,200,250],float)
def profile_for(scale=1.03):
    ref=(P*scale).tolist()
    return dict(resolution=[1920,1080],marks=None,sizes=ref,back=ref,learned=True)

# Repeated small denominations at two depths, a separate large reference,
# and a neighbour below the far coin. No input photos or rendered annotations.
layout=[(350,540,20),(650,530,10),(590,830,10),(860,550,5),(900,270,5),
        (1020,580,2),(1190,530,1),(1084,352,1),(1360,430,1),(1250,770,1),
        (900,760,1),(1200,225,20)]
def scene(slope=1, color='white', angle=0, target=20, dark=False, near=True, shift=0, extra=1, tilt=0):
    im=np.full((1080,1920,3),{'white':(217,221,225),'wood':(85,120,147)}[color],np.uint8)
    if color=='wood':
        im=(im+(7*np.sin(np.arange(1080)/5)).astype(np.int16)[:,None,None]).astype('uint8')
    truth=[]
    for i,(x,y,v) in enumerate(layout):
        if i==7 and not near:continue
        if i==11:v=target
        if i==7:x+=shift
        back=i==10 or (dark and i==11)
        factor=1+slope*((y-550)*.00034-(x-850)*.000065)
        if i==11:factor*=extra
        width=P[VALUES.index(v)]*factor
        a=np.arange(8)*np.pi/4+angle+i*.19
        pts=np.c_[np.cos(a)*(1+tilt),np.sin(a)/(1+tilt)]*width/(2*np.cos(pi/8))
        contour=np.int32(np.rint(pts+[x,y]))
        cv.fillConvexPoly(im,contour,(46,44,42) if back else (134,199,223))
        if not back:cv.putText(im,str(v),(x-18,y+13),0,1,(70,93,121),3)
        truth.append((x,y,v))
    im=cv.GaussianBlur(im,(5,5),1.1)
    return cv.imdecode(cv.imencode('.jpg',im,[cv.IMWRITE_JPEG_QUALITY,93])[1],1),truth

def test():
    # The same scene with no perspective must keep the original labels.
    for slope in [0, .8]:
        image, truth = scene(slope)
        result = detect(image, profile=profile_for())
        target = next(c for c in result['coins'] if c['y'] < 250)
        assert target['value'] == 20
        assert bool(target.get('localCheck')) == bool(slope)
        if slope:
            assert target['error'] > 9.3 and target['localError20'] < 4
            assert 'Сверьте' in result['note']
            assert all(c['value'] for c in result['coins'])
            # Neither an isolated object nor collinear references suffice.
            refs = [c for c in result['coins'] if c is not target]
            for anchors in ([], refs[:4], [dict(c, y=400) for c in refs],
                            [c for c in refs if c['value'] != 20]):
                probe = dict(target, value=None, uncertain='size')
                local_twenty(anchors+[probe],profile_for())
                assert probe['value'] is None
    for color in ['white', 'wood']:
        for kwargs in [dict(target=10), dict(dark=True), dict(shift=40)]:
            image, _ = scene(.8, color, **kwargs)
            result = detect(image, profile=profile_for())
            assert not any(c.get('localCheck') for c in result['coins'])
    print('local scale and abstention OK')

if __name__ == '__main__':
    test()
