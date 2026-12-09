import numpy as np
from PIL import Image
W,H=2400,2100
OW,OH=1600,1100
def noise(scale, seed):
    r=np.random.default_rng(seed)
    gw,gh=max(2,int(W/(scale*2.4))+3),max(2,int(H/scale)+3)
    g=r.random((gh,gw)).astype(np.float32)
    return np.asarray(Image.fromarray(g,mode='F').resize((W,H),Image.BICUBIC),dtype=np.float32)
def fbm(base, octaves, seed, gain=0.5):
    tot=np.zeros((H,W),np.float32); amp=1; s=0
    for o in range(octaves):
        tot+=noise(base/(2**o), seed+o)*amp; s+=amp; amp*=gain
    return tot/s
def warp_sample(field_fn, seed, strength):
    pass
y,x=np.mgrid[0:H,0:W].astype(np.float32)
def ridged(scale, oct, seed, k, stretch=(1.0,0.45)):
    # anisotropic: stretch along a diagonal so veins flow in one main direction
    n=fbm(scale,oct,seed)
    n=(n-n.mean())/ (n.std()*3)+0.5
    return np.clip(1-np.abs(n*2-1),0,1)**k
# warp coordinates by resampling: approximate by blending shifted noise fields
big   = ridged(650,5,10,38)
mid   = ridged(380,5,30,55)
small = ridged(200,4,50,70)
m1=np.clip((fbm(800,3,70)-0.42)*3.0,0,1)
m2=np.clip((fbm(600,3,80)-0.40)*2.5,0,1)
glow  = ridged(650,5,10,6)*0.10*m1
veins = big*0.75*m1 + glow + mid*0.35*m2 + small*0.15
clouds=fbm(400,6,100)
base=0.03+(clouds-0.5)*0.045
lum=np.clip(base+veins,0,1)
rgb=np.stack([lum,lum,lum*1.04],-1)
img=Image.fromarray((np.clip(rgb,0,1)*255).astype(np.uint8))
# slight diagonal stretch for flowing look
img=img.rotate(-24,resample=Image.BICUBIC,expand=False)
l=(W-OW)//2; t=(H-OH)//2
img=img.crop((l,t,l+OW,t+OH))
img.save("/mnt/project-files/Aura/marbre_noir.jpg",quality=93)
img.resize((800,550)).save("/tmp/marbre/apercu.png")
