"""Stage 06b: fit the time-to-start quantile models (writes work/t1_quantiles.joblib)."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
import sys, time, joblib, numpy as np, pandas as pd
from irrigation_ai.features import T1_FEATURES
from irrigation_ai import modeling as M
O=str(ROOT / 'data/datasets/v2') + '/'
df=pd.concat([pd.read_pickle(O+'main.pkl.gz'),pd.read_pickle(O+'noirr.pkl.gz')],ignore_index=True)
df=df[(df.t1_eligible==1)&df.tt_min.notna()]
fit=df[df.role=='fit']; fit=fit.iloc[::3]
print('fit rows',len(fit),'experiments',fit.experiment_id.nunique(),flush=True)
t=time.time(); X=fit[T1_FEATURES]
m=M.fit_quantile_models(X,fit.tt_min.to_numpy()); print('quantile models',round(time.time()-t),'s',flush=True)
joblib.dump(m,str(WORK / str(WORK / 't1_quantiles.joblib')))
