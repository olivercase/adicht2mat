import sys,numpy as np; import os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import parse_v4_mat as p
gt_path,out_path=sys.argv[1:3]
g,go=p.read(gt_path); o,oo=p.read(out_path); res=[]
def chk(name,ok,extra=''): res.append(ok); print(f"  [{'PASS' if ok else 'FAIL'}] {name} {extra}")
chk("array names/order",[x[0] for x in go]==[x[0] for x in oo])
chk("shapes + type codes (excluding none)",all(a[1:5]==b[1:5] for a,b in zip(go,oo)), str([(a[0],a[1:5],b[1:5]) for a,b in zip(go,oo) if a[1:5]!=b[1:5]]))
for k in ['datastart','dataend','samplerate','tickrate','firstsampleoffset','unittextmap']: chk(k+" exact",np.array_equal(g[k],o[k]))
chk("titles",list(g['titles'])==list(o['titles'])); chk("comtext",list(g['comtext'])==list(o['comtext'])); chk("com",np.array_equal(g['com'],o['com']))
chk("blocktimes",abs(g['blocktimes']-o['blocktimes']).max()<1e-8,f"(diff {abs(g['blocktimes']-o['blocktimes']).max():.2g})")
chk("unittext",list(g['unittext'])==list(o['unittext']),f"gt {list(g['unittext'])} ours {list(o['unittext'])}")
chk("rangemin/max",np.allclose(g['rangemin'],o['rangemin'])&np.allclose(g['rangemax'],o['rangemax']))
ds=np.atleast_2d(g['datastart']).astype(int); de=np.atleast_2d(g['dataend']).astype(int); T=list(g['titles']); gd=g['data'][0]; od=o['data'][0]
agg={}
for r in range(ds.shape[1]):
    for j in range(ds.shape[0]):
        if ds[j,r]<0: continue
        a=gd[ds[j,r]-1:de[j,r]].astype(float); b=od[ds[j,r]-1:de[j,r]].astype(float); agg.setdefault(j,[]).append((a,b))
for j,L in sorted(agg.items()):
    a=np.concatenate([x for x,_ in L]); b=np.concatenate([y for _,y in L]); ok=~np.isnan(a)&~np.isnan(b)
    if np.isnan(b).all(): print(f"  [NaN ] ch{j+1} {T[j]}: written as NaN (gt has {np.isnan(a).sum()} NaN of {len(a)})"); continue
    ac_=np.allclose(a,b,rtol=1e-6,atol=1e-6,equal_nan=True); rel=np.sqrt(np.mean((a[ok]-b[ok])**2))/a[ok].std()
    print(f"  [{'PASS' if ac_ else 'info'}] ch{j+1} {T[j]} ({len(L)} blocks): allclose {ac_}, maxabs {np.abs(a[ok]-b[ok]).max():.3g}, rms/std {rel:.4f}")
