from test_vision import synthetic, row, cv, np
from vision import detect, plane
from phone import phone
from demo import images


def test():
    # Each scene has a whole ten, a twenty outside, and a five at the selected edge.
    plate = phone(synthetic(row), 'row')
    frame = synthetic([(195, 240, 20, False), (390, 500, 5, False), (800, 500, 10, False)], shift=45)
    area = [30, 0, 0, 0]
    result = phone(frame, 'count', plate['sizes'], area)
    assert sorted(c['value'] or 0 for c in result['coins']) == [0, 10], result
    assert any(c['shape']=='Край кадра' for c in result['coins'])
    assert sum(c['value'] or 0 for c in phone(frame,'count',plate['sizes'])['coins'])==35
    inv = plane(frame)[1]
    ten = next(c for c in result['coins'] if c['value']==10)
    xy = cv.perspectiveTransform(np.float32([[[800,500]]]), inv)[0,0]
    assert np.linalg.norm(xy-[ten['x'],ten['y']])<4
    for i, zone in enumerate(([30,0,0,0],[0,30,0,0],[0,0,30,0],[0,0,0,30])):
        # The same positions on opposite sides of a sensor without markers.
        base = np.full((1080,1920,3),232,np.uint8)
        for pos,width in zip([.145,.30,.58],[240,144,192]):
            x,y = (int(1920*pos),530) if not i%2 else (900,int(1080*pos))
            if i==2:x=1920-x
            if i==3:y=1080-y
            if i%2 and width==240:x+=410
            a=np.arange(8)*np.pi/4+np.pi/8
            pts=np.c_[np.cos(a),np.sin(a)]*width/(2*np.cos(np.pi/8))
            cv.fillConvexPoly(base,np.int32(pts+[x,y]),(129,190,219))
        ref=detect(cv.imdecode(np.frombuffer(images()[8],np.uint8),1),'calibrate')['profile']
        coins=detect(base,profile=ref,zone=zone)['coins']
        assert sorted(c['value'] or 0 for c in coins)==[0,10],coins
        assert any(c['shape']=='Край кадра' for c in coins)
    # Sloping left edge. At y=240 the twenty is inside the bounding box
    # but entirely outside the trapezoid. At y=500 the edge cuts the five.
    quad=dict(v=2,points=[[52,0],[100,0],[100,100],[14,100]])
    result=phone(frame,'count',plate['sizes'],quad)
    assert sorted(c['value'] or 0 for c in result['coins'])==[0,10],result
    assert any(c['shape']=='У границы поля' for c in result['coins'])
    ten=next(c for c in result['coins'] if c['value']==10)
    assert np.linalg.norm(xy-[ten['x'],ten['y']])<4
    for pts in [[[0,0],[100,100],[0,100],[100,0]],[[0,0],[3,0],[3,3],[0,3]],
                [[0,0],[20,20],[100,0],[100,100]],[[0,0],[100,0],[100,100],[0,101]]]:
        try:detect(base,profile=ref,zone=dict(v=2,points=pts))
        except ValueError:pass
        else:raise AssertionError(pts)
    print('Area checks OK: A4 and four sensor edges, outside excluded, clipped flagged, inside 10')


if __name__=='__main__':
    test()
