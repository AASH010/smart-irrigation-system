"""Stage 06b: calibrate the probabilities on validation experiments and compare with a direct classifier (writes work/t1_bundle.joblib)."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
import sys, time, joblib, json, numpy as np, pandas as pd
from irrigation_ai.features import T1_FEATURES
from irrigation_ai import modeling as M, HORIZONS_MIN
O=str(ROOT / 'data/datasets/v2') + '/'
df=pd.concat([pd.read_pickle(O+'main.pkl.gz'),pd.read_pickle(O+'noirr.pkl.gz')],ignore_index=True)
df=df[(df.t1_eligible==1)&df.tt_min.notna()]
fit=df[df.role=='fit'].iloc[::3]; val=df[df.role=='validation'].iloc[::2]
q=joblib.load(str(WORK / 't1_quantiles.joblib'))
qt=M.predict_quantile_times(q,val[T1_FEATURES]); tt=val.tt_min.to_numpy()
def ece(p,y,bins=10):
    b=np.minimum((p*bins).astype(int),bins-1); e=0
    for k in range(bins):
        m=b==k
        if m.sum(): e+=m.mean()*abs(p[m].mean()-y[m].mean())
    return e
t=time.time(); clf=M.fit_direct_classifiers(fit[T1_FEATURES],fit.tt_min.to_numpy()); print('clf',round(time.time()-t),'s')
raw,reach,rep={},{},{}
for h in HORIZONS_MIN:
    raw[h]=M.cdf_probability(qt,h); reach[h]=(tt<=h).astype(int)
cal=M.fit_calibrators(raw,reach)
for h in HORIZONS_MIN:
    y=reach[h]; trend=(val.trend_eta_min.to_numpy()<=h).astype(float)
    pc=cal[h].predict(raw[h]); pd_=clf[h].predict_proba(val[T1_FEATURES])[:,1]
    # NOTE: calibrators are fitted on these same validation rows, so their val numbers are optimistic; the holdout decides.
    rep[h]={'base_rate':round(float(y.mean()),4),'brier_raw':round(float(((raw[h]-y)**2).mean()),4),'ece_raw':round(float(ece(raw[h],y)),4),
            'brier_cal':round(float(((pc-y)**2).mean()),4),'ece_cal':round(float(ece(pc,y)),4),
            'brier_direct':round(float(((pd_-y)**2).mean()),4),'ece_direct':round(float(ece(pd_,y)),4),'brier_trend':round(float(((trend-y)**2).mean()),4)}
    print(h,rep[h])
mid=qt[:,5]; err=np.abs(mid-tt); tr=np.abs(np.minimum(val.trend_eta_min.to_numpy(),240)-tt)
for lo,hi in ((0,60),(0,120),(0,240)):
    m=(tt>=lo)&(tt<hi+ (1 if hi==240 else 0))
    print('P50 MAE',lo,hi,round(err[m].mean(),2),'trend',round(tr[m].mean(),2),'n',int(m.sum()))
cov=((tt>=qt[:,1])&(tt<=qt[:,9])).mean(); print('P10-P90 coverage',round(float(cov),3))
joblib.dump({'quantiles':q,'calibrators':cal,'direct':clf,'val_report':rep},str(WORK / 't1_bundle.joblib'))
