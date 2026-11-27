"""Promotion and round-transition recognition from calibrated board captures."""
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
import chess

ASSETS=Path(__file__).with_name('vision_assets')


def find_board_geometry(image,hint=None):
    """Fit seven internal checker boundaries on both axes, near a user ROI.

    Median color derivatives reject piece edges occupying only part of a row.
    The true border may lie just outside an old, slightly clipped screenshot.
    """
    if hint is None:hint=(0,0,min(image.size))
    x,y,size=hint
    pixels=np.asarray(image.convert('RGB'),dtype=np.int16)
    y0,y1=max(0,round(y)),min(image.height,round(y+size))
    x0,x1=max(0,round(x)),min(image.width,round(x+size))
    vertical=np.median(np.max(abs(np.diff(pixels[y0:y1],axis=1)),axis=2),axis=0)
    horizontal=np.median(np.max(abs(np.diff(pixels[:,x0:x1],axis=0)),axis=2),axis=1)
    spacings=np.linspace(size/8*.92,size/8*1.08,65)
    fits=[]
    for profile,origin in [(vertical,x),(horizontal,y)]:
        smooth=cv2.GaussianBlur(profile.astype(np.float32).reshape(1,-1),(3,1),.45).ravel()
        origins=np.arange(origin-size*.1,origin+size*.1+.25,.5)
        positions=origins[None,:,None]+spacings[:,None,None]*np.arange(1,8)[None,None,:]-.5
        values=np.interp(positions,np.arange(len(smooth)),smooth,left=0,right=0)
        quality=values.mean(axis=2)+values.min(axis=2)*.6
        best=quality.argmax(axis=1)
        indexes=np.arange(len(spacings))
        fits.append((origins[best],quality[indexes,best],values[indexes,best]))
    combined=fits[0][1]/max(1,np.max(fits[0][1]))+fits[1][1]/max(1,np.max(fits[1][1]))
    index=int(combined.argmax())
    if any(np.min(fit[2][index])<3.5 for fit in fits):return None
    return float(fits[0][0][index]),float(fits[1][0][index]),float(spacings[index]*8)


def normalize_board(image,geometry):
    left,top,size=geometry
    return image.transform((512,512),Image.Transform.EXTENT,(left,top,left+size,top+size),resample=Image.Resampling.BICUBIC)


@lru_cache(maxsize=8)
def template(name):
    return np.array(Image.open(ASSETS/(name+'.png')).convert('L'))


def locate(image,name,threshold=.9):
    gray=np.array(image.convert('L'))
    best=None
    for scale in (.7,.85,1.,1.15,1.3):
        pattern=cv2.resize(template(name),None,fx=scale,fy=scale)
        result=cv2.matchTemplate(gray,pattern,cv2.TM_CCOEFF_NORMED)
        _,score,_,point=cv2.minMaxLoc(result)
        if score>=threshold and (best is None or score>best[0]):
            best=(score,point[0],point[1],scale)
    return best


def promotion_panel(image):
    match=locate(image,'promotion-title',.88)
    if match is None:return None
    score,x,y,scale=match
    points={piece:(round(x+(-49+60*index)*scale),round(y+69*scale))
            for index,piece in enumerate([chess.QUEEN,chess.ROOK,chess.BISHOP,chess.KNIGHT])}
    if all(0<=x<512 and 0<=y<512 for x,y in points.values()):
        return points
    return None


def oscar_home(image):
    return locate(image,'oscar-button',.92) is not None


def mate_animation(image):
    return locate(image,'king-burst',.92) is not None


def board_translation(before,after):
    a=np.asarray(before.convert('L'),dtype=np.float32)
    b=np.asarray(after.convert('L'),dtype=np.float32)
    (dx,dy),confidence=cv2.phaseCorrelate(a,b)
    return confidence>.5 and .8<max(abs(dx),abs(dy))<12


def glyph(tile):
    gray=np.array(tile.convert('L'))
    edges=cv2.Canny(gray,40,100)
    return cv2.dilate(edges,np.ones((2,2),np.uint8))


def glyph_distance(first,second):
    # Small within-cell sprite offsets change after a board flip.
    first=glyph(first);second=glyph(second)
    scores=[]
    for dx in (-2,0,2):
        for dy in (-2,0,2):
            shifted=np.roll(second,(dy,dx),(0,1))
            union=np.count_nonzero((first>0)|(shifted>0))
            scores.append(np.count_nonzero((first>0)^(shifted>0))/max(1,union))
    return min(scores)


def learn_pieces(image,flipped,tile_for,board=None):
    templates={}
    board=board or chess.Board()
    for square,piece in board.piece_map().items():
        templates.setdefault((piece.color,piece.piece_type),[]).append(tile_for(image,square,flipped))
    return templates


def classify(tile,templates,color,kinds):
    scores=[]
    for kind in kinds:
        samples=templates.get((color,kind),[])
        if samples:scores.append((min(glyph_distance(tile,sample) for sample in samples),kind))
    scores.sort()
    if scores and scores[0][0]<.58 and (len(scores)==1 or scores[1][0]-scores[0][0]>.035):
        return scores[0][1]
    return None
