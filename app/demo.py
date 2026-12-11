"""Synthetic calibration and checkout frames. Does not access the user's photos."""
import numpy as np
import cv2
from vision import VALUES, FLATS

def images():
    out={}
    for n in (8,2):
        img=np.full((1080,1920,3),232,np.uint8)
        for j,v in enumerate(VALUES):
            x=230+350*j
            for y in ([500] if n==8 else [340,740]):
                angles=np.arange(8)*np.pi/4+np.pi/8
                corners=np.int32(np.array([x,y])+np.c_[np.cos(angles),np.sin(angles)]*FLATS[j]*2.4/np.cos(np.pi/8))
                cv2.fillConvexPoly(img,corners,(46,45,41) if y==740 else (129,190,219))
                if y!=740:
                    cv2.polylines(img,[corners],True,(45,70,99),2)
                    cv2.putText(img,str(v),(x-18,y+13),0,.98,(75,95,125),3)
        out[n]=cv2.imencode('.jpg',img)[1].tobytes()
    return out