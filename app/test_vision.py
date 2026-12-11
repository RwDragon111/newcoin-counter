from vision import *
from collections import Counter
def synthetic(layout, shift=0, gain=1):
    img=np.full((960,1420,3),127,np.uint8)
    anchors=np.float32([[60,55],[1360,55],[1360,905],[60,905]])
    for x,y in anchors:
        cv.circle(img,(int(x),int(y)),23,(230,78,10),-1)
    for x,y,v,back in layout:
        d=FLATS[VALUES.index(v)]*5 if v in VALUES else v
        angles=np.arange(8)*np.pi/4+(x+y)/73
        p=np.column_stack([np.cos(angles),np.sin(angles)])*d/(2*np.cos(np.pi/8))
        center=(x+60,y+55)
        cv.fillConvexPoly(img,np.int32(p+center),(23,21,20) if back else (165,210,235))
        if not back:
            cv.putText(img,str(v),(x+37,y+66),0,.85,(50,85,110),3)
    target=np.float32([[220,100],[1540,160],[1710,966],[120,935]])+[shift,0]
    mat=cv.getPerspectiveTransform(anchors,target.astype('float32'))
    out=cv.warpPerspective(img,mat,(1920,1080),borderValue=(85,85,85))
    return cv.convertScaleAbs(out,alpha=gain)

row=[(x,410,v,False) for x,v in zip([160,360,550,790,1080],VALUES)]
pay=[(x,y,v,back) for x,v in zip([170,370,590,830,1110],VALUES) for y,back in [(205,False),(615,True)]]

def test():
    profile=detect(synthetic(row),'calibrate',markers=True)['profile']
    for gain in (.8,1,1.13):
        r=detect(synthetic(pay,gain=gain),profile=profile,markers=True)
        assert Counter(c['value'] for c in r['coins'])==Counter(VALUES*2),r
    for bad in [[(300,440,10,False),(435,440,10,False)],[(40,430,20,False)],[(300,440,137,False)]]:
        result=detect(synthetic(bad),profile=profile,markers=True)
        assert result['coins'] and not any(c['value'] for c in result['coins']),result
    try:detect(synthetic(row,shift=84),profile=profile,markers=True)
    except ValueError:pass
    else:raise AssertionError('shift')
    print('synthetic ok')

if __name__=='__main__':
    test()
