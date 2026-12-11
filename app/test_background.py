from vision import *
from collections import Counter
from pathlib import Path
import time
sizes=FLATS*4.8
profile=dict(sizes=sizes.tolist(),back=sizes.tolist(),marks=None,resolution=[1920,1080])

def mint(im,x,y,v,back,rotation=0):
 d=sizes[VALUES.index(v)]
 a=np.arange(8)*np.pi/4+rotation+np.pi/8
 corners=np.int32(np.array([x,y])+np.c_[np.cos(a),np.sin(a)]*d/(2*np.cos(np.pi/8)))
 cv.fillConvexPoly(im,corners,(46,45,41) if back else (129,190,219))
 if not back:
  cv.polylines(im,[corners],True,(45,70,99),2)
  cv.putText(im,str(v),(x-18,y+13),0,.98,(75,95,125),3)

def process(im):
 return detect(cv.GaussianBlur(im,(5,5),1.2),profile=profile)['coins']

def stress():
 for background,color in [('white',(240,241,240)),('wood',(83,115,143)),('gray',(140,140,140))]:
  total=Counter();miss=Counter();wrong=Counter();extra=0
  for i in range(5):
   im=np.full((1080,1920,3),color,np.uint8)
   if background=='wood':
    waves=(8*np.cos(np.arange(1080)*.14)+4*np.cos(np.arange(1080)*.4)).astype('int16')
    im=(im+waves[:,None,None]).astype(np.uint8)
   objects=[]
   for j,v in enumerate(VALUES):
    for back in (True,False):
     x=245+j*350;y=310+int(back)*400
     mint(im,x,y,v,back,i*.15)
     objects.append((x,y,v,'B' if back else 'A'))
   cs=process(im)
   for x,y,v,side in objects:
    total[side,v]+=1
    near=[c for c in cs if np.hypot(c['x']-x,c['y']-y)<20]
    if near:
     c=near[0];cs.remove(c)
     if c['value'] is None:miss[side,v]+=1
     elif c['side']!=side or c['value']!=v:wrong[side,v]+=1
    else:miss[side,v]+=1
   extra+=len(cs)
  print(background,sum(total.values()),'miss',miss,'wrong',wrong,'extra',extra)
 for dx in (193,175,108):
  for mixed in (False,True):
   im=np.full((1080,1920,3),235,np.uint8)
   mint(im,700,490,10,False)
   mint(im,700+dx,490,10,mixed)
   print('pair',dx,mixed,[(c['side'],c['value'],c['shape'],c['d']) for c in process(im)])
if __name__=='__main__':stress()